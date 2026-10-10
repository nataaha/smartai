"""FHIR connections: the spec, the REST client (auth, Bundle paging, lookups), the
rows of the shared tables, the views, the source's pull and the workflow — no
FHIR server, Kafka, ClickHouse or Temporal server."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Optional

import httpx
import pytest
from pydantic import ValidationError
from temporalio import activity
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from smartai.connectors.fhir.client import FhirClient, bundle_resources, flatten_expansion
from smartai.connectors.fhir.models import FhirConnectionSpec, FhirResourceSpec, FhirRuntime
from smartai.connectors.fhir.pipeline import is_new_version
from smartai.connectors.fhir.schema import envelope, message_key, normalise, ref_id, view_statements
from smartai.connectors.fhir.source import pull, since_for
from smartai.connectors.http.models import HttpPullRequest, HttpPullState, HttpPullUpdate, HttpSourceJob, HttpSourceResult
from smartai.orchestration.schedules import ScheduledConnection, connection_schedules
from smartai.orchestration.workflows import FhirPullWorkflow

BASE = "https://fhir.example.test/fhir"
DATE = "Wed, 08 Oct 2026 10:00:00 GMT"


def run(coro):
    return asyncio.run(coro)


def runtime(secret: Optional[str] = None, **spec: Any) -> FhirRuntime:
    return FhirRuntime(id="c1", organization="moh", spec=FhirConnectionSpec(url=BASE, **spec), secret=secret)


def bundle(resources: list[dict[str, Any]], next_url: Optional[str] = None) -> dict[str, Any]:
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "link": [{"relation": "next", "url": next_url}] if next_url else [],
        "entry": [{"resource": r, "search": {"mode": "match"}} for r in resources],
    }


# ── the spec ──────────────────────────────────────────────────────────────────


def test_spec_defaults_and_validation():
    spec = FhirConnectionSpec(url=f"{BASE}/")
    assert spec.url == BASE
    tables = {r.type: r.target for r in spec.resources}
    assert tables["Organization"] == "metadata" and tables["Observation"] == "data"
    assert spec.lookup_resources() == ["Organization", "Location", "Practitioner", "Patient"]
    with_vs = FhirConnectionSpec(url=BASE, value_sets=["http://loinc.org/vs/x"])
    assert with_vs.lookup_resources()[-1] == "ValueSet:http://loinc.org/vs/x"

    with pytest.raises(ValidationError):
        FhirConnectionSpec(url="ftp://x")
    with pytest.raises(ValidationError):
        FhirResourceSpec(type="observation")
    with pytest.raises(ValidationError):
        FhirResourceSpec(type="Observation", params={"_count": "5"})
    with pytest.raises(ValidationError):
        FhirConnectionSpec(url=BASE, resources=[{"type": "Patient"}, {"type": "Patient"}])
    with pytest.raises(ValidationError):
        FhirConnectionSpec(url=BASE, auth={"type": "client_credentials", "client_id": "x"})


# ── the client ────────────────────────────────────────────────────────────────


def test_searches_page_through_bundles_from_the_watermark():
    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=bundle([{"resourceType": "Patient", "id": "p2"}]))
        included = {"resourceType": "Organization", "id": "o1"}
        page = bundle([{"resourceType": "Patient", "id": "p1"}], f"{BASE}/Patient?page=2")
        page["entry"].append({"resource": included, "search": {"mode": "include"}})
        return httpx.Response(200, json=page, headers={"Date": DATE})

    client = FhirClient(runtime(), transport=httpx.MockTransport(server))
    resource = FhirResourceSpec(type="Patient", params={"active": "true"})

    async def read():
        return [page async for page in client.iter_pages(resource, "2026-10-01T00:00:00.000Z")]

    pages = run(read())
    assert [[r["id"] for r in p.resources] for p in pages] == [["p1"], ["p2"]]
    assert pages[0].server_time == "2026-10-08T10:00:00.000Z"
    first = seen[0]
    assert first.headers["Accept"] == "application/fhir+json"
    assert first.url.params["_lastUpdated"] == "gt2026-10-01T00:00:00.000Z"
    assert (first.url.params["active"], first.url.params["_count"]) == ("true", "200")
    assert seen[1].url.params == httpx.QueryParams({"page": "2"})  # the next link as given


def test_client_credentials_fetch_a_token_once():
    calls: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/token":
            assert b"grant_type=client_credentials" in request.content
            assert request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "t0k"})
        assert request.headers["Authorization"] == "Bearer t0k"
        return httpx.Response(200, json=bundle([{"resourceType": "Location", "id": "l1", "name": "Ward 1"}]))

    rt = runtime(
        "client-secret",
        auth={"type": "client_credentials", "client_id": "smartai", "token_url": "https://auth.example.test/token"},
    )
    client = FhirClient(rt, transport=httpx.MockTransport(server))

    async def two_searches():
        first = await client.search("Location", [("name:contains", "ward")])
        await client.search("Location", [("_id", "l1")])
        return first

    assert [r["name"] for r in run(two_searches())] == ["Ward 1"]
    assert calls == ["/token", "/fhir/Location", "/fhir/Location"]


def test_an_operation_outcome_fails_the_search():
    def server(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"resourceType": "OperationOutcome", "issue": [{"diagnostics": "bad param"}]})

    client = FhirClient(runtime(), transport=httpx.MockTransport(server))

    async def read():
        return [p async for p in client.iter_pages(FhirResourceSpec(type="Patient"))]

    with pytest.raises(ValueError, match="bad param"):
        run(read())


def test_bundles_and_expansions():
    assert bundle_resources({"resourceType": "Patient"}) == []
    assert [r["id"] for r in bundle_resources(bundle([{"resourceType": "Patient", "id": "a"}]), "Patient")] == ["a"]
    expansion = {
        "expansion": {
            "contains": [
                {"code": "grp", "abstract": True, "contains": [{"system": "s", "code": "a", "display": "A"}]},
                {"system": "s", "code": "b"},
            ]
        }
    }
    assert flatten_expansion(expansion) == [{"system": "s", "code": "a", "display": "A"}, {"system": "s", "code": "b"}]


# ── rows of the shared tables ─────────────────────────────────────────────────


OBSERVATION = {
    "resourceType": "Observation",
    "id": "obs1",
    "meta": {"versionId": "3", "lastUpdated": "2026-10-08T12:00:00.000+02:00"},
    "status": "final",
    "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4", "display": "Heart rate"}]},
    "subject": {"reference": "Patient/p1"},
    "performer": [{"reference": "Organization/o1"}],
    "effectiveDateTime": "2026-10-07T23:30:00+03:00",
    "valueQuantity": {"value": 72, "unit": "beats/minute"},
}


def message(resource: dict[str, Any], table: str = "data") -> dict[str, Any]:
    return envelope(connection_id="c1", organization="moh", run_id="r1", resource=resource, table=table, index=True)


def test_an_observation_becomes_a_data_row():
    row = normalise(message(OBSERVATION))
    assert message_key(message(OBSERVATION)) == "c1:Observation/obs1"
    assert (row["connection_type"], row["data_type"], row["record_key"], row["version"]) == ("fhir", "Observation", "obs1", "3")
    assert (row["item_id"], row["location_id"], row["value"]) == ("8867-4", "o1", "72")
    assert row["occurred_at"] == "2026-10-07T20:30:00.000" and row["period"] == "20261007"  # in UTC
    assert row["last_updated"] == "2026-10-08T10:00:00.000"
    assert row["payload"] is OBSERVATION and "resource" not in row


def test_other_clinical_resources():
    patient = normalise(message({"resourceType": "Patient", "id": "p1", "gender": "female", "birthDate": "1990-05-01",
                                 "managingOrganization": {"reference": "Organization/o1"}}))
    assert (patient["value"], patient["location_id"], patient["occurred_at"]) == ("female", "o1", "1990-05-01T00:00:00.000")
    encounter = normalise(message({
        "resourceType": "Encounter", "id": "e1", "status": "finished",
        "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"},
        "location": [{"location": {"reference": "Location/l1"}}], "period": {"start": "2026-10-01T08:00:00Z"},
    }))
    assert (encounter["item_id"], encounter["location_id"], encounter["value"]) == ("AMB", "l1", "finished")
    condition = normalise(message({
        "resourceType": "Condition", "id": "c1", "code": {"text": "Malaria"},
        "clinicalStatus": {"coding": [{"code": "active"}]},
    }))
    assert (condition["item_id"], condition["value"]) == ("Malaria", "active")


def test_administrative_resources_become_metadata_rows():
    location = {
        "resourceType": "Location", "id": "l1", "name": "Ward 1",
        "identifier": [{"value": "W-1"}], "partOf": {"reference": "Location/l0"},
        "physicalType": {"coding": [{"code": "wa"}]}, "meta": {"lastUpdated": "2026-10-01T00:00:00Z"},
    }
    row = normalise(message(location, "metadata"))
    assert (row["resource"], row["id"], row["name"], row["code"], row["parent_id"], row["type"]) == (
        "Location", "l1", "Ward 1", "W-1", "l0", "wa")
    assert row["index"] is True
    practitioner = normalise(message({"resourceType": "Practitioner", "id": "pr1",
                                      "name": [{"given": ["Ada"], "family": "Okello"}]}, "metadata"))
    assert practitioner["name"] == "Ada Okello"


def test_bad_envelopes_are_rejected():
    assert normalise("x")["reject_reason"]
    assert normalise(message({"resourceType": "Patient"}))["reject_reason"] == "resource has no resourceType or id"
    assert normalise({**message(OBSERVATION), "connection_id": ""})["reject_reason"] == "missing connection_id"
    assert ref_id("https://x/fhir/Patient/9/_history/2") == "9" and ref_id({"reference": "Patient/9"}) == "9"


def test_dedup_and_views():
    class State(dict):
        def set(self, key, value):
            self[key] = value

    state = State()
    assert is_new_version({"last_updated": "2026-10-08T10:00:00.000"}, state)
    assert not is_new_version({"last_updated": "2026-10-08T10:00:00.000"}, state)
    assert is_new_version({"last_updated": "2026-10-08T11:00:00.000"}, state)

    text = "\n".join(view_statements("lake", "connection_data", "connection_metadata"))
    for name in ("fhir_patients", "fhir_encounters", "fhir_observations", "fhir_conditions",
                 "fhir_organizations", "fhir_locations", "fhir_practitioners"):
        assert f"CREATE OR REPLACE VIEW `lake`.`{name}`" in text
    assert "data_type = 'Observation'" in text and "connection_type = 'fhir'" in text
    assert "replaceRegexpOne(ifNull(CAST(`payload`.`subject`.`reference` AS Nullable(String)), ''), '^.*/', '')" in text


# ── the source and the schedule ───────────────────────────────────────────────


def test_pull_reads_every_resource_and_takes_the_servers_clock():
    def server(request: httpx.Request) -> httpx.Response:
        kind = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=bundle([{"resourceType": kind, "id": f"{kind}-1"}]), headers={"Date": DATE})

    rt = runtime(resources=[{"type": "Organization"}, {"type": "Observation"}], overlap_seconds=60)
    client = FhirClient(rt, transport=httpx.MockTransport(server))
    sent: list[dict[str, Any]] = []
    job = HttpSourceJob(connection_id="c1", run_id="run-1", watermark="2026-10-07T10:00:00.000Z")
    result = run(pull(rt, job, client, sent.append))
    assert [(m["resource"]["id"], m["table"]) for m in sent] == [("Organization-1", "metadata"), ("Observation-1", "data")]
    assert (result.records, result.pages, result.watermark) == (2, 2, "2026-10-08T10:00:00.000Z")
    assert since_for(rt, job.watermark) == "2026-10-07T09:59:00.000Z"
    assert since_for(runtime(initial_since="2026-01-01"), None) == "2026-01-01T00:00:00.000Z"
    assert since_for(runtime(), None) is None


def test_a_fhir_connection_has_one_schedule():
    schedules = connection_schedules("q", ScheduledConnection(id="f1", type="fhir", interval_minutes=30, active=True))
    assert list(schedules) == ["fhir-f1"]


# ── the workflow ──────────────────────────────────────────────────────────────


def test_the_workflow_pulls_from_the_watermark_and_advances_it():
    jobs: list[HttpSourceJob] = []
    updates: list[HttpPullUpdate] = []

    @activity.defn(name="begin_fhir_pull")
    async def begin(request: HttpPullRequest) -> HttpPullState:
        return HttpPullState(watermark="w1", run_record_id="r1", max_run_attempts=1)

    @activity.defn(name="run_fhir_source")
    async def source(job: HttpSourceJob) -> HttpSourceResult:
        jobs.append(job)
        return HttpSourceResult(watermark="w2", records=7, pages=3)

    @activity.defn(name="finish_fhir_pull")
    async def finish(update: HttpPullUpdate) -> None:
        updates.append(update)

    async def execute():
        async with await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env:
            async with Worker(env.client, task_queue="t", workflows=[FhirPullWorkflow], activities=[begin, source, finish]):
                return await env.client.execute_workflow(
                    FhirPullWorkflow.run, HttpPullRequest(connection_id="f1"), id=f"fhir-{uuid.uuid4()}", task_queue="t"
                )

    result = run(execute())
    assert jobs[0].watermark == "w1"
    assert (updates[0].status, updates[0].watermark, updates[0].records) == ("succeeded", "w2", 7)
    assert result.status == "succeeded" and result.pages == 3
