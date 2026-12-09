# Connections

A **connection** is a data source the platform knows about. It can be used two ways, and
its **Used for** setting says which:

- **Pulling data** — on a schedule, its records stream into ClickHouse.
- **Form lookups** — form fields query it: a search field picks a value from it, a text
  field checks a value against it (see [Form fields backed by a connection](#form-fields-backed-by-a-connection)).
- **Both**.

**Integrations** in the web app manages two types side by side, with the same permissions,
schedules, run history and start/stop/run-now controls:

- an **HTTP connection** reads any HTTP(S) JSON API. It needs no code: you describe the
  request, where the records are in the response, how the API pages, how to ask only for what
  changed, and how to search it. Every HTTP connection runs through the same workflow, source
  and pipeline; nothing is specific to one API.
- a **DHIS2 connection** reads a DHIS2 server: aggregate data values, tracker events and
  enrollments, and metadata (see [DHIS2 connections](#dhis2-connections)).
- a **FHIR connection** reads a FHIR R4 server — patients, encounters, observations and any
  other resource type, plus organisations, locations and practitioners as lookup lists — and
  lets coded form fields pick from its ValueSets (see [FHIR connections](#fhir-connections)).
- an **HL7 v2 connection** receives the messages a system pushes to the MLLP listener —
  ADT, ORU results and more (see [HL7 v2 connections](#hl7-v2-connections)).

Whatever the type, everything lands in three shared ClickHouse tables (see
[In ClickHouse](#in-clickhouse)): `connections`, `connection_metadata` and `connection_data`.

## HTTP connections

```mermaid
flowchart LR
  UI["Web app<br/>Connections"] -- "/connections" --> API[ConnectionService]
  API --> PG[("PostgreSQL<br/>connections<br/>connection_runs")]
  API -- "mirror · views" --> CHC[("ClickHouse connections")]
  API -- "schedule http-&lt;id&gt;" --> T[Temporal]
  T --> WF[HttpPullWorkflow]
  WF -- "pages, retries" --> SRC[(HTTP API)]
  WF --> RAW{{http.raw.records}}
  RAW --> P["pipeline: normalise · dedup"]
  P --> CHD[("ClickHouse connection_data")]
  P --> CHM[("ClickHouse connection_metadata")]
  P --> TS[(Typesense)]
  P --> REJ{{http.rejected.records}}
```

## Who can do what

Connections belong to the Casdoor organisation of the person who created them; only that
organisation sees and runs them (administrators of the `built-in` organisation see every
organisation's). What each person may do comes from Casdoor permissions:

| Permission | Allows |
|---|---|
| `workflow:view` | See connections, their status and run history. |
| `workflow:create` | Create connections and test unsaved ones. |
| `workflow:update` | Edit connections (and test them). |
| `workflow:delete` | Delete connections with their schedule and history. |
| `workflow:run` | Start and stop the schedule, run now, rebuild the search index. |
| `workflow:*` | All of the above. |

The `workflow-admin` role and organisation administrators get all of them. People without
`workflow:view` do not see **Integrations** in the sidebar. They apply to both connection
types. Looking values up from a form needs none of them: anyone signed in to the
connection's organisation can (a connection of the global administrators serves every
organisation).

## Creating an HTTP connection

**Integrations → New HTTP connection** opens the editor:

| Section | What to fill in |
|---|---|
| **Connection** | A name; what it is **used for** (pulling data, form lookups only, or both); whether to **index its metadata** in Typesense for fast search; how often to pull (60 = hourly) and whether to start the schedule now. Runs never overlap: a run still going when the next is due is left to finish. A *forms only* connection is never pulled. |
| **Source** | `GET` or `POST`, the URL, query parameters, headers and a JSON body (POST). |
| **Authentication** | None, a bearer token, a username and password, or an API key sent in a header or the query string. The secret is encrypted before it is stored and is never shown again; leave the field empty when editing to keep it. |
| **Records** | The dotted path to the record list (`data`, `results.items`; empty means the whole response), the record's id (empty: a hash of the record), and a version field such as `updated_at` (unchanged re-reads are skipped). |
| **Pagination** | Single request, page number (`?page=2`), offset/limit, a cursor taken from the response, or a next-page link (from the body or the `Link` header). Page and offset styles stop at the first short page. *Max pages* caps one run; the rest is read next run. |
| **Incremental pulls** | *Since the last run started*, or *since the newest value of a field* seen so far. The position (the watermark) is sent in a query parameter, or wherever you put `{{watermark}}` in a parameter, header or the body, formatted as `iso`, `date`, `epoch`, `epoch_ms`, `raw` or a `strftime` pattern. An overlap re-reads a little behind it. |
| **ClickHouse** | Whether the records are **data** (facts: `connection_data`) or **a lookup list** (facilities, products, codes: `connection_metadata`), the resource name that tags them, and which record fields to promote to columns — label, code and parent for a lookup list; item, location, period, value and date for data. *Also define a typed view* maps fields onto columns of a view of your own; after a test, *Use the sample's fields* proposes the columns. |
| **Form lookups** | *Answer live lookups*: the search request form fields send as the user types — the URL (default: the source URL), the parameter carrying the search text (or `{{q}}` anywhere in a parameter), an optional parameter fetching one id (`{{id}}`), a limit parameter, the path to the results and which fields hold an option's value and label. The connection's authentication applies. Required for a *forms only* connection. |
| **Retries** | Attempts per request (429, 5xx and network errors are retried with exponential backoff, honouring `Retry-After`) and per run (Temporal re-runs a failed pull). |

**Test** fetches the first page with what is on screen — nothing is saved or written — and
shows the HTTP status, how many records it found, a sample, and the typed rows your view
would produce.

## Running

- The schedule starts when the connection is saved (unless you untick it) and runs on the
  Temporal worker.
- **Stop** pauses the schedule and cancels a pull in progress; **Start** resumes it.
- **Run now** starts a pull straight away, also for a stopped connection.
- The connection page shows what the connection is used for and offers, the last error and
  the run history: when each run started, how it was triggered, how many records and pages
  it read, and where it left the watermark.
- The watermark only moves after a run that published everything. A failed or cancelled run
  leaves it, so the next run reads the same window again. Changing the incremental settings
  resets it.

This holds for both connection types; a DHIS2 connection has a schedule, a **Run now** and a
watermark per stream. A *forms only* connection has no schedule and cannot be run.

## In ClickHouse

Every connection — HTTP, DHIS2, FHIR or HL7 v2 — writes to the same three tables (in `connections.database`, default
`clickhouse.database`):

| Table | One row per | Key |
|---|---|---|
| `connections` | connection — a mirror of the Postgres registry | `id` |
| `connection_metadata` | reference object: a DHIS2 data element, org unit, program …; an HTTP connection's lookup-list record | `(connection_id, resource, id)` |
| `connection_data` | fact: a DHIS2 data value, event data value or enrollment; an HTTP connection's record | `(connection_id, data_type, record_key)` |

**`connections`** — `id`, `organization`, `name`, `type` (`http`/`dhis2`), `usage`
(`pull`/`forms`/`both`), `source` (the URL it reads, no query string), `source_id` (the tag
in its rows: a DHIS2 connection's source id, an HTTP connection's id), `description`,
`capabilities` (`pull`, `forms`, `data`, `metadata`, `live_query`, `search_index`),
`status`, `spec` (JSON, no secrets), `deleted`, `updated_at`. The API writes it on every
change; the worker brings it in line with Postgres when it starts.

**`connection_metadata`** — `connection_id`, `source_id`, `connection_type`, `resource`,
`id`, `name`, `code`, `parent_id`, `path`, `level`, `value_type`, `type`, `payload`,
`created_at`, `last_updated`, `deleted`, `run_id`, `ingested_at`.

**`connection_data`** — `connection_id`, `source_id`, `connection_type`, `data_type`,
`record_key`, `version`, `item_id` (DHIS2: data element), `location_id` (DHIS2: org unit),
`period`, `value`, `occurred_at`, `created_at`, `last_updated`, `deleted`, `payload`,
`run_id`, `ingested_at`.

`payload` is the record exactly as the source sent it, in a native `JSON` column (ClickHouse
25.3 or later): any path can be read without parsing, e.g.
`payload.categoryOptionCombo` or `payload.address.town`. The promoted columns are the ones
queries filter, join and sort on. Both data tables are
`ReplacingMergeTree(last_updated, deleted)`: re-reads collapse to the newest version of a
row, and a row whose newest version is deleted disappears under `FINAL`. Join to the mirror
on `connection_id = connections.id` for names and organisations.

### Views

Nothing else is stored; everything else is a view over these tables:

- **DHIS2** — `dhis2_data_elements`, `dhis2_category_option_combos`, `dhis2_org_units`,
  `dhis2_data_sets`, `dhis2_data_set_elements`, `dhis2_programs`, `dhis2_program_stages`,
  `dhis2_tracked_entity_attributes`, and `dhis2_data_enriched` — the current, non-deleted
  facts with data element, org unit, category option combo, program and stage names attached
  and `value_numeric`. Superset and the natural-language query agent read these.
- **FHIR** — `fhir_patients`, `fhir_encounters`, `fhir_observations` (with
  `value_numeric` and `unit`), `fhir_conditions`, `fhir_organizations`, `fhir_locations`,
  `fhir_practitioners`, with patient and encounter ids taken from the references.
- **HL7 v2** — `hl7_messages`, `hl7_observations` (with `value_numeric`), `hl7_patients`.
- **An HTTP connection's typed view** — named in its *ClickHouse* section: `_connection_id`,
  `_record_key`, `_fetched_at` and your columns, read from the payload and cast. Column
  types: `String`, `LowCardinality(String)`, `Int32`, `Int64`, `UInt64`, `Float64`, `Bool`,
  `Date`, `DateTime64(3, 'UTC')`, `UUID`, each also `Nullable(...)`; a value that does not
  fit is `NULL` (or the type's zero when the column is not `Nullable`). A view name belongs
  to one connection.

### Moving from the per-type tables

Earlier versions wrote `dhis2_data`, `dhis2_metadata`, `http_records`, a typed table per
mapping, and — the older `/sync-data` ingestion — `dhis2.dhis2_data_values` /
`dhis2.dhis2_metadata`. `bootstrap.sh` runs

```bash
uv run python -m smartai.connectors.migrate   # --dry-run, --keep, --force, --legacy-database dhis2, --legacy-source default
```

before the pipelines start. It copies every row into the shared tables — rebuilt as the
source record it came from and run through today's normalisers, so it is exactly what a fresh
pull would write — turns mapped tables into views, recreates the `dhis2_*` views over the new
tables, and drops the old tables. Rows are matched to connections through Postgres (DHIS2 by
source id; the `/sync-data` tables to the DHIS2 connection with source id `default`). A
table with rows no connection claims is kept and reported, unless `--force`. Running it
again does nothing once the old tables are gone. The Postgres tables `http_connections` /
`http_connection_runs` are renamed to `connections` / `connection_runs` when the API or the
worker starts.

## Form fields backed by a connection

A connection used for *forms* or *both* appears in the form builder. Two kinds of field use
it (see [Form builder](form-builder.md#fields-backed-by-a-connection)):

- a **Search** field — a typeahead that stores the chosen option's value (an org unit id, a
  facility code). It can be narrowed to the children of another field's value (facilities
  of the chosen district).
- a **Short text** field with **Check against a connection** — the value is typed freely and
  must be one the connection knows (a national id, a registration number).

Each looks values up one of three ways:

| Mode | Asks | Needs |
|---|---|---|
| **Live, from the source** | the API itself: DHIS2's metadata API (`identifiable:token` search), a FHIR server's search (or `ValueSet/$expand`), or an HTTP connection's lookup request. Answers are cached in Valkey for `connections.lookup_cache_seconds`. | DHIS2, FHIR, or an HTTP connection with a lookup request |
| **Stored copy (ClickHouse)** | `connection_metadata` — what the scheduled pulls brought in. Works while the source is offline. | the connection pulls metadata |
| **Search index (Typesense)** | the same rows in Typesense: typo-tolerant, fast on large lists. | *Index its metadata* on, and a `search:` section |

The server checks every submitted value again — values the connection does not know are
rejected with the field's message. If the source cannot be asked, a draft still saves but a
submission is refused until it can.

## FHIR connections

A FHIR connection reads a FHIR R4 server's REST API (R4B and R5 servers answer the same
searches). Each run searches every configured resource type with
`_lastUpdated=gt<watermark>`, pages through the Bundles' `next` links and publishes the
resources to Kafka; the always-on FHIR pipeline lands them in the shared tables.

```mermaid
flowchart LR
  UI["Web app<br/>Connections"] -- "/connections" --> API[ConnectionService]
  API --> PG[("PostgreSQL<br/>connections (type fhir)")]
  API -- "schedule fhir-&lt;id&gt;" --> T[Temporal]
  T --> WF[FhirPullWorkflow]
  WF -- "_lastUpdated=gt…, Bundle paging" --> F[(FHIR server)]
  WF --> RAW{{fhir.raw.resources}}
  RAW --> P["pipeline: normalise · dedup"]
  P --> CHD[("ClickHouse connection_data")]
  P --> CHM[("ClickHouse connection_metadata")]
  P --> TS[(Typesense)]
  P --> REJ{{fhir.rejected.resources}}
```

**Integrations → New FHIR connection**:

| Section | What to fill in |
|---|---|
| **Connection** | A name, what it is used for, whether to index its lookup lists in Typesense, how often to pull and whether to start the schedule now. |
| **FHIR server** | The base URL (where `/metadata` and `/Patient` live) and how to sign in: none, username and password, a bearer token, or **OAuth2 client credentials** — SMART Backend Services with a client secret: the token URL, client id and scope (default `system/*.read`); a token is fetched at the start of each run. Secrets are stored encrypted. |
| **What to read** | One FHIR search per line — `Patient`, `Observation?category=vital-signs`, `Encounter?status=finished`. Administrative resources (Organization, Location, Practitioner, PractitionerRole, HealthcareService, Device, Medication, …) become **lookup lists** in `connection_metadata`; everything else is **data** in `connection_data`. Prefix a line with `metadata:` or `data:` to choose. **ValueSets** — canonical URLs coded form fields can pick from. The first run reads from *First run from* (empty: everything); later runs re-read *Overlap* seconds behind the last. |
| **Advanced** | Page size (`_count`), max pages per resource and run, timeout, attempts per request and per run. |

**Test** reads the server's CapabilityStatement — FHIR version, software, the server's
clock, and any resource type it does not list — and the first page of the first resource type.

How a resource becomes a row:

| Column | Data resources | Lookup lists |
|---|---|---|
| `data_type` / `resource` | the resource type | the resource type |
| `record_key` / `id` | the resource id | the resource id |
| `item_id` | the coded concept: `code`, `vaccineCode`, the medication, the encounter `class` | — |
| `location_id` / `parent_id` | location, service provider, performer or managing organisation | `partOf` / `organization` |
| `value` | `value[x]` (a quantity's number, a concept's code), else the clinical or plain status (a patient: gender) | — |
| `occurred_at` | the clinical time: `effective[x]`, `period.start`, `onset[x]`, `authoredOn`, … (a patient: birth date) | — |
| `name`, `code` | — | the name (or title, HumanName), the first identifier |
| `last_updated` | `meta.lastUpdated`, in UTC | the same |

The watermark is the server's clock (`Date` header) when the run's first search was
answered, so changes made during a run are read next time. Changing the server or the resource
list reads everything again. Deletions are not detected (FHIR searches do not return deleted
resources). For form fields, a FHIR connection looks up its lookup-list resources and
`Patient` by name (`name:contains`) or id, narrowed by `partof` for organisations and
locations, and expands its ValueSets (a field's *Look up* shows `ValueSet:<url>`); the
ClickHouse and Typesense modes cover the lookup lists only.

HL7 v2 messages (pipe-delimited, sent over MLLP) are not read: they are pushed by the sender
rather than pulled, and need a listener of their own.

## HL7 v2 connections

HL7 v2 is pushed, not pulled: a lab system, an ADT feed or an EMR opens a TCP connection to
the **MLLP listener** and sends messages over it. An HL7 v2 connection is that sender as the
listener recognises it. It has no schedule, no run history and no secret.

```mermaid
flowchart LR
  S[(Sending system)] -- "MLLP :2575" --> L[MLLP listener]
  L -- "AA / AE / AR" --> S
  L --> RAW{{hl7.raw.messages}}
  L -. "every 30 s: senders, last message" .- PG[("PostgreSQL<br/>connections (type hl7v2)")]
  RAW --> P["pipeline: parse"]
  P --> CHD[("ClickHouse connection_data")]
  P --> CHM[("ClickHouse connection_metadata")]
  P --> TS[(Typesense)]
  P --> REJ{{hl7.rejected.messages}}
```

**Integrations → New HL7 v2 connection**:

| Section | What to fill in |
|---|---|
| **Connection** | A name, whether to index its patients in Typesense, and whether to accept messages now. An HL7 v2 connection receives data, so it cannot be *forms only*. |
| **Sender** | The **sending application** (MSH-3) and/or **sending facility** (MSH-4) its messages carry — leave both empty to receive from any application, site or device (a catch-all); the allowed **addresses** (`10.1.2.3`, `10.1.0.0/16`; empty: any); the accepted **message types** (`ADT`, `ORU^R01`; empty: every type); whether to keep each message as received. Two connections cannot claim the same sender from the same addresses. |
| **Test with a message** | Paste a message the sender would send: the test says whether the listener would accept it and shows the rows it would give. Nothing is stored. |

For each framed message the listener:

1. parses it — an unparsable message gets `AR`;
2. finds its connection by MSH-3 / MSH-4 (a connection naming both wins over one naming
   either, which wins over a catch-all; at the same level one restricted to addresses wins)
   and the sender's address — an unknown sender, an address not allowed, a stopped
   connection or a message type not accepted gets `AR`;
3. puts it on Kafka as received and only then answers `AA`. If Kafka does not take it, the
   sender gets `AE` and sends it again.

The connection page's **Device setup** lists what to enter in the sending device or
interface engine: host / domain and the IP addresses it resolves to (from
`hl7.public_address`; without it the web app's own host name is shown), port, TLS, MLLP
framing, the MSH-3 / MSH-4 values to send, message types, allowed addresses, ACK mode,
character set and limits.

ACKs are original-mode: sender and receiver swapped, MSA-2 the message's control id, an ERR
segment with the reason. **Stop** on the connection page refuses the sender's messages (`AR`);
**Start** accepts them again. The page shows when the last message came and the last
rejection. The listener re-reads the connections every `hl7.refresh_seconds`, so changes need
no restart.

How a message becomes rows:

| Rows | Table | Columns |
|---|---|---|
| one per message | `connection_data`, `data_type` `message` | `record_key` the control id (MSH-10), `item_id` the type (`ADT^A01`), `value` the patient id (PID-3), `location_id` the point of care (PV1-3) or the sending facility, `occurred_at` EVN-2 (else MSH-7); the parsed segments — and the raw text, if kept — in `payload` |
| one per OBX | `connection_data`, `data_type` `observation` | `item_id` OBX-3, `value` OBX-5 (a coded value's code, a structured numeric's number), `occurred_at` OBX-14 (else OBR-7); unit, reference range, abnormal flags, status and the order (OBR) in `payload` |
| one per patient | `connection_metadata`, `resource` `Patient` | `id` PID-3, `name` PID-5, `type` the gender, `code` the assigning authority — what form fields look up (stored copy or search index) |

The views `hl7_messages`, `hl7_observations` (with `value_numeric`) and `hl7_patients` read
them. A message sent again with the same control id replaces the first copy. Timestamps
without a zone are taken as UTC. Not handled: enhanced acknowledgement mode (MSH-15/16), the
message's declared character set (MSH-18 — `hl7.charset` applies, Latin-1 as the fallback),
and patient deletes or merges (`ADT^A23`, `A40`).

!!! warning "Securing the listener"
    MLLP has no authentication. Set `hl7.tls_cert` / `hl7.tls_key` for TLS, or keep the port on
    a private network — and restrict each sender to its addresses.

## DHIS2 connections

A DHIS2 connection is polled, not streamed: Temporal owns the finite part (work out the
window, fetch it into Kafka, remember how far it got), the always-on DHIS2 pipeline the rest.

```mermaid
flowchart LR
  UI["Web app<br/>Connections"] -- "/connections" --> API[ConnectionService]
  API --> PG[("PostgreSQL<br/>connections (type dhis2)")]
  API -- "schedules dhis2-&lt;id&gt;-&lt;stream&gt;" --> T[Temporal]
  T --> WF[Dhis2PullWorkflow / Dhis2BackfillWorkflow]
  WF -- "since watermark" --> D[(DHIS2)]
  WF --> RAW{{dhis2.raw.data / dhis2.raw.metadata}}
  RAW --> P["pipeline: normalise · validate · dedup"]
  P --> CH[("ClickHouse connection_data / connection_metadata")]
  P --> TS[(Typesense)]
  P --> REJ{{dhis2.rejected.data}}
```

**Integrations → New DHIS2 connection** opens an editor that comes preconfigured — every stream
on, the usual metadata resources, 30 days of history on the first sync:

| Section | What to fill in |
|---|---|
| **Connection** | A name (default *DHIS2 connection*), what it is used for, whether to index its metadata for search fields, and whether to start the schedules now. |
| **DHIS2 server** | The server root (without `/api`), the user to sign in as and its password (stored encrypted, never shown again), and a **source id** that tags every row in ClickHouse — unique among DHIS2 connections; suggested from the host name. |
| **What to sync** | Data sets, programs and org-unit roots as ids, comma- or line-separated. Empty means whatever the DHIS2 user can see (org units: the user's assigned roots). Metadata resources are synced for joining names onto the facts — and are what form fields can look up. |
| **Schedule** | Minutes between runs of each stream — **aggregate data** (data values of the data sets), **tracker** (events and enrollments of the programs) and **metadata**; 0 turns a stream off. How far back the very first sync looks. |
| **Advanced** | Overlap behind the watermark, page size, timeout, parallel requests, attempts per run, and legacy tracker parameters for DHIS2 older than 2.41. |

**Test** signs in with what is on screen and shows the DHIS2 version, the server time and the
org units that would be synced.

The connection page lists the three streams with their schedule, how far each is synced and a
**Run now** each, plus a **Backfill** form: it reloads a period range of one stream month by
month (metadata: a full reload) without moving the schedule's position — the way to load
history older than the first sync's look-back. With indexing on, **Rebuild search index**
reloads its Typesense documents from ClickHouse.

Watermarks are kept per stream on the connection, in the DHIS2 server's local clock
(`/system/info` `serverDate`), because that is what `lastUpdated` filters compare against.
Changing the server or the user resets them; **Save** with other changes keeps them.

### Imported from the config file

When the worker starts it imports every `dhis2.sources` entry of the
[config file](configuration.md) — or the flat `dhis2.url`/`username`/`password` keys, read as
the source `default` — as a DHIS2 connection named **DHIS2 connection** (*DHIS2 connection
(&lt;id&gt;)* when there are several), owned by the global administrators, with its intervals,
filters and tuning. The watermarks the earlier config-driven ingestion left in MongoDB
(`dhis2.state_collection`) are copied, so syncing resumes where it stopped. A source is only
imported while no DHIS2 connection has its source id, so edits made in the web app are never
overwritten — but a deleted one comes back on the next start; set
`dhis2.seed_connections: false` to stop importing. The old `dhis2-<source>-<stream>`
schedules are removed.

## Configuration

The `connections:` section of the [config file](configuration.md) (defaults shown):

```yaml
connections:
  #database: lakehouse          # default: clickhouse.database
  connections_table: connections
  data_table: connection_data
  metadata_table: connection_metadata
  search_collection: connection_metadata   # Typesense collection (needs the search: section)
  lookup_cache_seconds: 300     # live lookups cached in Valkey; 0: not cached
  lookup_max_limit: 100
  lookup_timeout: 15
```

The `http_connectors:` section:

```yaml
http_connectors:
  topic_raw: http.raw.records
  topic_rejected: http.rejected.records
  consumer_group: http-clickhouse
  dedup: true
  secret_key: ""                # Fernet key encrypting stored secrets — set it in production
  min_interval_minutes: 5
  max_pages: 10000              # upper bound for a connection's max pages
  default_timeout: 60
  block_private_networks: false # true: refuse URLs resolving to private/loopback addresses
  test_sample_size: 5
```

Generate a key with
`uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Without one it is derived from `auth_hmac_secret`, and changing either then makes stored
secrets unreadable. Link-local addresses (`169.254.0.0/16`, e.g. cloud metadata) are always
refused — for pulls and live lookups alike.

The processes involved — all started by `bootstrap.sh`:

```bash
uv run python -m smartai.connectors.migrate         # once per start: per-type tables -> shared tables
uv run python -m smartai.orchestration.worker       # runs the pulls; imports DHIS2 sources, reconciles schedules and the ClickHouse mirror on start
uv run python -m smartai.connectors.http.pipeline   # Kafka -> ClickHouse (HTTP connections)
uv run python -m smartai.connectors.dhis2.pipeline  # Kafka -> ClickHouse (DHIS2 connections)
uv run python -m smartai.connectors.fhir.pipeline   # Kafka -> ClickHouse (FHIR connections)
uv run python -m smartai.connectors.hl7.listener    # MLLP listener HL7 v2 senders push to (port 2575)
uv run python -m smartai.connectors.hl7.pipeline    # Kafka -> ClickHouse (HL7 v2 connections)
```

The DHIS2 topics stay in the `dhis2:` section (`topic_raw_data`, …), the FHIR ones in `fhir:`
(`topic_raw: fhir.raw.resources`, `topic_rejected`, `consumer_group`, `dedup`); the minimum
interval (`http_connectors.min_interval_minutes`), `max_pages`, `block_private_networks` and the
secret key apply to every type that pulls. The `hl7:` section configures the listener:

```yaml
hl7:
  host: 0.0.0.0
  port: 2575
  public_address: mllp://hl7.example.org:2575   # shown to users in the web app (mllps:// = TLS, e.g. at a proxy)
  tls_cert: ""                  # PEM certificate and key; unset: plain TCP
  tls_key: ""
  refresh_seconds: 30           # re-read the senders, write back their last message
  idle_timeout_seconds: 600
  max_message_bytes: 4194304
  charset: utf-8
  topic_raw: hl7.raw.messages
  topic_rejected: hl7.rejected.messages
  consumer_group: hl7-clickhouse
```

If Temporal or ClickHouse is down when a connection is saved, the change is kept and the API
says the schedule (or ClickHouse) could not be updated; the worker brings every `http-*`, `fhir-*` and
`dhis2-*` schedule, the `connections` mirror and the typed views in line with the stored
connections when it starts (and deletes schedules of deleted connections). A deleted
connection's rows stay in the shared tables; the mirror marks it deleted.

## API

| Method | Path | |
|---|---|---|
| `POST` | `/connections` | Create; `type` is `http` (default), `dhis2`, `fhir` or `hl7v2`, `spec` the matching spec, `secret` the token/password, `usage` `pull` (default) / `forms` / `both`, `search_index`. |
| `POST` | `/connections/{id}/run` | Run now; a DHIS2 connection takes `?stream=data\|tracker\|metadata` (default `data`). |
| `POST` | `/connections/{id}/backfill` | DHIS2 only: `{"stream": "data", "start": "2026-01-01", "end": "2026-03-31"}`. |
| `POST` | `/connections/{id}/test` | HL7 v2: `{"sample_message": "<the message>"}` — would the listener accept it, and the rows it gives. |
| `POST` | `/connections/{id}/reindex` | Rebuild its Typesense documents from ClickHouse (`workflow:run`). |
| `GET` | `/connections/lookups` | Connections enabled for forms, with their resources and lookup modes (signed in). |
| `GET` | `/connections/{id}/lookup` | `?resource=organisationUnits&q=gulu&mode=live\|cache\|index&limit=20`, or `&ids=a&ids=b` to look values up; `&parent=` narrows to children. Returns `{"options": [{"value", "label", "code", "parent"}]}` (signed in). |
| `GET` | `/tasks/{workflow_id}` | Status of a run or backfill by the workflow id these return. |

The rest — list, read, edit, delete, start, stop, test, run history — is the same for both
types; see `smartai/server/connections/router.py`.
