"""What a FHIR connection is.

A FHIR connection reads a FHIR R4 server (R4B and R5 servers answer the same
searches) through its REST API: one search per configured resource type, paged
through the Bundle's `next` links, incrementally with `_lastUpdated=gt<watermark>`.
Clinical resources (Patient, Encounter, Observation, ...) land in
`connection_data`; administrative ones (Organization, Location, Practitioner,
...) in `connection_metadata`, where form fields look them up. ValueSets can be
expanded live (`$expand`) for coded form fields.

Its runs reuse the generic pull I/O of HTTP connections (`HttpPullRequest`,
`HttpPullState`, `HttpSourceJob`, `HttpSourceResult`, `HttpPullUpdate`): a run
begins, pulls from the watermark on, and finishes, advancing it.

Pydantic and stdlib only: this module is imported inside the Temporal workflow
sandbox, so it must stay free of I/O and heavy imports.
"""

from __future__ import annotations

import re
from typing import Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FhirAuthType = Literal["none", "basic", "bearer", "client_credentials"]
FhirTable = Literal["data", "metadata"]

#: A FHIR resource type name (`Observation`, `MedicationRequest`).
RESOURCE_TYPE = re.compile(r"^[A-Z][A-Za-z]{1,63}$")

#: Administrative resources: reference lists form fields look values up in.
METADATA_RESOURCE_TYPES: frozenset[str] = frozenset(
    {
        "Organization",
        "Location",
        "Practitioner",
        "PractitionerRole",
        "HealthcareService",
        "Endpoint",
        "Device",
        "Medication",
        "Substance",
        "ActivityDefinition",
        "PlanDefinition",
        "Questionnaire",
        "Group",
    }
)

#: Searched by name (`name:contains`) in live lookups; anything else by `_content`.
NAME_SEARCHABLE: frozenset[str] = frozenset(
    {"Organization", "Location", "Practitioner", "HealthcareService", "Patient", "Endpoint", "Group"}
)

#: Resources whose parent (`partOf`) narrows a lookup.
PARENT_SEARCH: dict[str, str] = {"Organization": "partof", "Location": "partof"}

DEFAULT_RESOURCE_TYPES: tuple[str, ...] = (
    "Organization",
    "Location",
    "Practitioner",
    "Patient",
    "Encounter",
    "Observation",
    "Condition",
)


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def default_table(resource_type: str) -> FhirTable:
    return "metadata" if resource_type in METADATA_RESOURCE_TYPES else "data"


class FhirAuth(SpecModel):
    """How to authenticate. The password, token or client secret is stored encrypted, apart.

    `client_credentials` is SMART Backend Services / OAuth2 client credentials with
    a client secret: a token is fetched from `token_url` before each run.
    """

    type: FhirAuthType = "none"
    #: `basic`: the username.
    username: Optional[str] = None
    #: `client_credentials`: the token endpoint, the client id and the scope asked for.
    token_url: Optional[str] = None
    client_id: Optional[str] = None
    scope: Optional[str] = "system/*.read"

    @model_validator(mode="after")
    def _complete(self) -> "FhirAuth":
        if self.type == "basic" and not self.username:
            raise ValueError("basic authentication needs a username")
        if self.type == "client_credentials":
            if not self.client_id:
                raise ValueError("client credentials need a client id")
            if not self.token_url or urlsplit(self.token_url).scheme not in ("http", "https"):
                raise ValueError("client credentials need an http(s) token URL")
        return self


class FhirResourceSpec(SpecModel):
    """One resource type to read, and which shared table it lands in."""

    type: str
    #: Extra search parameters (`category=vital-signs`, `status=active`).
    params: dict[str, str] = Field(default_factory=dict)
    #: Default: metadata for administrative resources, data for clinical ones.
    table: Optional[FhirTable] = None

    @field_validator("type")
    @classmethod
    def _resource_type(cls, value: str) -> str:
        value = value.strip()
        if not RESOURCE_TYPE.match(value):
            raise ValueError(f"{value!r} is not a FHIR resource type")
        return value

    @field_validator("params")
    @classmethod
    def _no_paging_params(cls, value: dict[str, str]) -> dict[str, str]:
        reserved = {"_count", "_lastUpdated", "_getpages", "_getpagesoffset"} & set(value)
        if reserved:
            raise ValueError(f"{', '.join(sorted(reserved))} is set by the connection")
        return value

    @property
    def target(self) -> FhirTable:
        return self.table or default_table(self.type)


class FhirRetry(SpecModel):
    #: Attempts per HTTP request (429, 5xx and network errors are retried).
    attempts: int = Field(default=3, ge=1, le=10)
    #: Attempts of the whole pull (Temporal activity) before the run fails.
    max_run_attempts: int = Field(default=3, ge=1, le=20)


class FhirConnectionSpec(SpecModel):
    """Everything about a FHIR connection except identity, schedule state and secret."""

    #: The FHIR base URL (`https://hapi.example.org/fhir`), without a trailing slash.
    url: str
    auth: FhirAuth = Field(default_factory=FhirAuth)
    resources: list[FhirResourceSpec] = Field(
        default_factory=lambda: [FhirResourceSpec(type=t) for t in DEFAULT_RESOURCE_TYPES], min_length=1
    )
    #: Canonical ValueSet URLs coded form fields can pick from (expanded live).
    value_sets: list[str] = Field(default_factory=list)
    #: Bundle page size (`_count`).
    page_size: int = Field(default=200, ge=1, le=5000)
    max_pages: int = Field(default=1000, ge=1)
    #: Re-read this many seconds behind the watermark.
    overlap_seconds: int = Field(default=300, ge=0)
    #: Used when nothing was synced yet (`2020-01-01`); empty: everything.
    initial_since: Optional[str] = None
    timeout: float = Field(default=60.0, gt=0, le=600)
    verify_tls: bool = True
    #: Extra headers on every request (`Prefer`, tenant headers).
    headers: dict[str, str] = Field(default_factory=dict)
    retry: FhirRetry = Field(default_factory=FhirRetry)

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("url must be an absolute http:// or https:// URL")
        return value

    @field_validator("value_sets")
    @classmethod
    def _canonicals(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item and item.strip()]

    @model_validator(mode="after")
    def _unique_types(self) -> "FhirConnectionSpec":
        types = [resource.type for resource in self.resources]
        if len(set(types)) != len(types):
            raise ValueError("each resource type may be listed once")
        return self

    def resource(self, resource_type: str) -> Optional[FhirResourceSpec]:
        return next((r for r in self.resources if r.type == resource_type), None)

    def lookup_resources(self) -> list[str]:
        """What form fields can look up: the metadata resources, Patient, and each ValueSet."""
        found = [r.type for r in self.resources if r.target == "metadata" or r.type == "Patient"]
        return [*found, *(value_set_resource(url) for url in self.value_sets)]


VALUE_SET_PREFIX = "ValueSet:"


def value_set_resource(url: str) -> str:
    """How a ValueSet is named among a connection's lookup resources."""
    return f"{VALUE_SET_PREFIX}{url}"


class FhirRuntime(BaseModel):
    """A FHIR connection as the source process needs it — secret included.

    Handed to the source process directly (pickled), never through Temporal.
    """

    id: str
    organization: Optional[str] = None
    spec: FhirConnectionSpec
    secret: Optional[str] = None
    #: Also index metadata resources in Typesense.
    search_index: bool = False
