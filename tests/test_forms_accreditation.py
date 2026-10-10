"""The accreditation sample and the one-time migration of legacy accreditation records."""

from __future__ import annotations

import asyncio
import copy
import json
import uuid
from pathlib import Path
from typing import Any, Optional

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import select

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.server.forms.migrate_accreditation import (
    AccreditationMigrator,
    LegacyAccreditation,
    LegacyFile,
    MigrationOptions,
    accreditation_data,
    install,
    legacy_date,
    legacy_workflow,
    migrated_id,
    review_data,
)
from smartai.server.forms.models import FormEvent, FormFile, FormInstance
from smartai.server.forms.samples import load_sample
from smartai.server.forms.schemas import UserContext
from smartai.server.forms.service import FormService
from smartai.server.forms.utils import apply_rules, validate_data
from test_forms_router import FakeFiles, api  # noqa: F401  (fixture)

LEGACY: dict[str, Any] = json.loads((Path(__file__).parent / "data" / "legacy_accreditation.json").read_text())
PDF = b"%PDF-1.4\n%fake\n"


def specs() -> dict[str, Any]:
    _bundle, loaded = load_sample("accreditation")
    return {spec.id: spec for spec in loaded}


# ── the sample ────────────────────────────────────────────────────────────────


def test_the_accreditation_sample_installs_its_three_forms(api):  # noqa: F811
    response = api.post("/forms/samples/accreditation", "moh-designer")
    assert response.status_code == 201, response.text
    assert response.json()["installed"] == ["accreditation-review", "accreditation-annual-report", "accreditation"]
    runtime = api.get("/forms/accreditation/runtime", "moh-nurse").json()
    assert [step["id"] for step in runtime["ui"]["steps"]][-3:] == ["technical-reviews", "annual-reports", "preview"]
    assert {link["form"] for link in runtime["subforms"]} == {"accreditation-review", "accreditation-annual-report"}


def test_pdf_documents_can_be_uploaded_for_file_fields(api):  # noqa: F811
    response = api.post("/forms/files", files=[("files", ("plan.pdf", PDF, "application/pdf"))])
    assert response.status_code == 201, response.text
    assert response.json()[0]["contentType"] == "application/pdf"
    assert api.get(f"/forms/files/{response.json()[0]['id']}/content").content == PDF
    refused = api.post("/forms/files", files=[("files", ("notes.txt", b"plain text", "text/plain"))])
    assert refused.status_code == 415


def test_the_annual_report_keeps_every_legacy_intervention_table():
    report = specs()["accreditation-annual-report"]
    tables = [field for field in report.ui.fields if field.component == "table"]
    reporting = [field for field in tables if "actual" in {column.name for column in field.columns or []}]
    planning = [field for field in tables if field.name.endswith("Plan")]
    assert len(reporting) == len(planning) == 69
    assert report.field("implementAFHS") and report.field("implementAFHSPlan")


def test_the_review_scores_pass_only_when_every_criterion_passes():
    review = specs()["accreditation-review"]
    user = UserContext(id="reviewer")
    passed = review_data(LegacyAccreditation.model_validate(LEGACY).approvals()[0])
    data, _hidden = apply_rules(review, passed, user=user)
    assert data["overallScore"] == "PASS"
    data, _hidden = apply_rules(review, {**passed, "keyStaffResult": "FAIL"}, user=user)
    assert data["overallScore"] == "FAIL"
    data, _hidden = apply_rules(review, {"objectivesResult": "PASS"}, user=user)
    assert "overallScore" not in data


# ── mapping legacy records (pure) ─────────────────────────────────────────────


def test_dates_picked_in_kampala_keep_their_calendar_day():
    assert legacy_date("2007-02-07T21:00:00.000Z") == "2007-02-08"
    assert legacy_date("2025-03-04") == "2025-03-04"
    assert legacy_date("not a date") is None


def test_a_legacy_application_becomes_valid_accreditation_data():
    spec = specs()["accreditation"]
    files = {"annualWorkPlan": {"id": "00000000-0000-0000-0000-000000000009", "filename": "plan.pdf", "contentType": "application/pdf", "size": 10}}
    warnings: list[str] = []
    issues = spec.data.properties["sbccIssues"]["items"]["enum"]
    data = accreditation_data(LEGACY, files=files, sbcc_issues=issues, warnings=warnings)

    assert warnings == []
    assert data["legalName"] == "Example Community Health Initiative"
    assert data["registrationDate"] == "2007-02-08" and data["operationalPermitExpiryDate"] == "2025-03-05"
    assert (data["region"], data["district"], data["subcounty"]) == ("Bunyoro", "Hoima City", "Central Ward")
    assert data["areasOfOperation"] == "Hoima City, Hoima District"
    assert len(data["objectives"]) == 2 and set(data["objectives"][0]) == {"objective"}
    assert data["keyPersonnel"][0] == {"fullName": "Frank Kato", "highestQualification": "Master's Degree", "yearsOfExperience": "> 10 Years"}
    first = data["preventionServices"][0]
    assert first["service"] == "Social Behaviour change communication (SBCC)"
    assert first["areas"] == "Uganda, Hoima District" and len(first["targetGroups"]) == 18
    assert "areas" not in data["careAndTreatmentServices"][0]  # the legacy "" location
    assert "casualSex" not in data["sbccIssues"] and "hts" in data["sbccIssues"]
    assert data["externalFunding"] == 439384524 and data["annualWorkPlan"] == files["annualWorkPlan"]

    user = UserContext(id="applicant")
    data, hidden = apply_rules(spec, data, user=user)
    assert data["totalEmployees"] == 13 and data["totalFunding"] == 449384524
    assert validate_data(spec, data, hidden, user=user, strict=True) == {}


def test_unknown_sbcc_issues_are_reported_not_kept():
    document = copy.deepcopy(LEGACY)
    document["sbccIssues"]["somethingNew"] = True
    warnings: list[str] = []
    data = accreditation_data(document, sbcc_issues=["hts"], warnings=warnings)
    assert data["sbccIssues"] == ["hts"]
    assert any("somethingNew" in message for message in warnings)


def test_the_approvals_replay_into_the_new_workflow():
    record = LegacyAccreditation.model_validate(LEGACY)
    state, events = legacy_workflow(record)
    assert state == "approved"
    assert [(e.action, e.to_state) for e in events] == [
        (None, "draft"), ("submit", "submitted"), ("accept", "reviewed"), ("endorse", "endorsed"), ("approve", "approved"),
    ]
    assert events[2].actor == LEGACY["approval1"]["approved_by"]
    assert events[4].comment == "Approved for Accreditation"
    assert [e.occurred_at for e in events] == sorted(e.occurred_at for e in events)


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"approval1": {"status": "REJECTED", "comments": "No"}, "approval2": None, "approval4": None}, "rejected"),
        ({"approval2": {"status": "RETURNED", "comments": "Fix it"}, "approval4": None}, "returned"),
        ({"approval1": None, "approval2": None, "approval4": None}, "submitted"),
        ({"approval1": None, "approval2": None, "approval4": None, "deferred": True}, "returned"),
        ({"approval1": None, "approval2": None, "approval4": None, "completed": False, "submitted_at": None}, "draft"),
    ],
)
def test_where_each_legacy_outcome_lands(changes, expected):
    document = {key: value for key, value in {**LEGACY, **changes}.items() if value is not None}
    state, _events = legacy_workflow(LegacyAccreditation.model_validate(document))
    assert state == expected


# ── migrating into the database ───────────────────────────────────────────────


class FakeLegacyFiles:
    def __init__(self, missing: tuple[str, ...] = ()) -> None:
        self.missing = set(missing)
        self.fetched: list[str] = []

    async def fetch(self, file_id: str) -> Optional[LegacyFile]:
        self.fetched.append(file_id)
        if file_id in self.missing:
            return None
        return LegacyFile(filename=f"{file_id}.pdf", content_type="application/pdf", data=PDF + file_id.encode())


@pytest.fixture
def pg(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'forms.db'}", poolclass=NullPool)
    manager = PostgreSQLManager(engine=engine)
    asyncio.run(manager.init_db())
    yield manager
    asyncio.run(manager.close())


async def _migrate(pg, document, *, legacy_files=None, files=None, **options) -> Any:
    async with pg.session() as session:
        migrator = AccreditationMigrator(
            session,
            files=files or FakeFiles(),
            legacy_files=legacy_files or FakeLegacyFiles(),
            options=MigrationOptions(organization="moh", **options),
        )
        await migrator.migrate(document)
        return migrator.report


def test_a_legacy_record_is_migrated_with_its_files_review_and_history(pg):
    async def scenario():
        async with pg.session() as session:
            assert await install(session, "moh") == ["accreditation-review", "accreditation-annual-report", "accreditation"]
        files = FakeFiles()
        report = await _migrate(pg, LEGACY, files=files, user_map={LEGACY["created_by"]: "casdoor-applicant"})
        assert report.migrated == [LEGACY["_id"]] and report.invalid == {} and report.files_copied == 6
        assert LEGACY["created_by"] not in report.unmapped_users

        async with pg.session() as session:
            instance = await session.get(FormInstance, migrated_id("alkuistore", LEGACY["_id"]))
            assert (instance.form_key, instance.state, instance.organization) == ("accreditation", "approved", "moh")
            assert instance.created_by == "casdoor-applicant"
            certificate = instance.data["registrationCertificate"]
            stored = await session.get(FormFile, uuid.UUID(certificate["id"]))
            assert stored.content_type == "application/pdf" and files.objects[stored.s3_key].startswith(PDF)

            review = (await session.exec(select(FormInstance).where(FormInstance.parent_id == instance.id))).one()
            assert (review.form_key, review.state) == ("accreditation-review", "completed")
            assert review.data["overallScore"] == "PASS" and review.data["recommendation"] == "ACCEPTED"

            events = (
                await session.exec(select(FormEvent).where(FormEvent.instance_id == instance.id).order_by(FormEvent.occurred_at))
            ).all()
            assert [event.action for event in events] == [None, "submit", "accept", "endorse", "approve"]
            assert events[0].payload["legacy"]["_id"] == LEGACY["_id"]
            assert all(event.published_at is None for event in events)  # the relay ships them to Kafka

            # Approvers of the organisation see it, and its review, through the service.
            approver = UserContext(id="approver", organization="moh", roles=["accreditation-approver"])
            service = FormService(session)
            assert (await service.get_instance("accreditation", instance.id, approver)).state == "approved"
            assert (await service.get_instance("accreditation-review", review.id, approver)).id == review.id

        again = await _migrate(pg, LEGACY)
        assert again.skipped == [LEGACY["_id"]] and again.migrated == []

    asyncio.run(scenario())


def test_a_dry_run_writes_nothing_and_missing_uploads_are_reported(pg):
    async def scenario():
        async with pg.session() as session:
            await install(session, "moh")
        missing = LEGACY["summaryAnnualWorkPlan"]["id"]
        files = FakeFiles()
        report = await _migrate(pg, LEGACY, files=files, legacy_files=FakeLegacyFiles(missing=(missing,)), dry_run=True)
        assert report.migrated == [LEGACY["_id"]] and files.objects == {}
        assert any(missing in message for message in report.warnings[LEGACY["_id"]])
        async with pg.session() as session:
            assert (await session.exec(select(FormInstance))).all() == []

    asyncio.run(scenario())


def test_an_incomplete_submitted_record_is_reported_and_skipped(pg):
    async def scenario():
        async with pg.session() as session:
            await install(session, "moh")
        document = copy.deepcopy(LEGACY)
        del document["profile"]["legalName"]
        report = await _migrate(pg, document)
        assert report.migrated == [] and "legalName" in report.invalid[LEGACY["_id"]]
        forced = await _migrate(pg, document, allow_invalid=True)
        assert forced.migrated == [LEGACY["_id"]]

    asyncio.run(scenario())


def test_migrating_without_the_sample_installed_says_what_to_do(pg):
    with pytest.raises(LookupError, match="--install"):
        asyncio.run(_migrate(pg, LEGACY))
