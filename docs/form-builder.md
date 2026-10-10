# Designing forms

Form designers and administrators build forms in the browser: **Design → New form** in the
sidebar. A form is one document — the *form definition* — with four parts the builder edits
on separate tabs:

| Tab | Part of the definition | What it decides |
|---|---|---|
| **Fields** | `data.schema` + `ui` | The questions, their types and validation, layout and sections. |
| **Workflow** | `workflow` | The states a submission goes through and the steps that move it. |
| **Access** | `permissions` | Who can fill it in, who sees every submission, who can change answers. |
| **Preview** | — | The form exactly as people will fill it in; nothing is saved. |
| **JSON** | everything | The raw definition, for what the visual editor does not cover. |

!!! info "Who can design"
    Users with the **`form-designer`** role or the **`forms:design`** permission in Casdoor,
    and administrators (`isAdmin`, or the `admin` role). Designers change **their own
    organisation's** forms. Administrators of a *global* organisation (Casdoor's `built-in`)
    create forms **shared with every organisation**.

## Starting a form

Choose a template — **Blank form**, **Infrastructure site assessment** (site, condition and
photo sections, with review and approval) or **Profile with sub-forms** (a person's profile,
then a step per linked record type) — and give it a **name**. The **form id** follows
the name until the form is first saved; after that it is fixed, because links and exports
use it. **Category** groups forms in everyone's sidebar.

## Fields

Pick a field type from the palette; select a field to change it in the settings panel.

| Type | Stored as | Settings |
|---|---|---|
| Short text, Long text | text | Min/max length, placeholder |
| Number, Whole number | number / integer | Minimum, maximum |
| Date | `YYYY-MM-DD` | — |
| Dropdown, Choice | one of the options | Options |
| Checkboxes | the list of the options ticked | Options |
| Checkbox | true / false | — |
| Photo, Photos | uploaded image reference(s) | Most photos |
| Document, Documents | uploaded PDF or image reference(s) | Most documents |
| Table | a list of rows | Columns, row editing, most rows — see [Tables](#tables) |
| Link to record | the id of another record | The form it links to — see [Sub-forms](#sub-forms-and-linked-records) |
| Search | the value of an option looked up in a connection | The connection, what to look up, how, filter by — see [Fields backed by a connection](#fields-backed-by-a-connection) |

Every field also has a **question** (label), **help text**, **required**, **read-only**,
**width** (full, ½, ⅓, ⅔ of the row on wide screens), its **section**, and
**visibility** — *show only when* another answer is filled in, empty, equal to or different
from a value.

The **data key** is the name the answer is stored and exported under. Renaming it updates
every condition that refers to it, but reports built on the old name will need updating.

**Layout**: *Single page*, *Steps* (one section at a time, with Next/Back) or *Tabs*.
With steps or tabs, add sections and move fields between them. A section marked
**Summary** shows every answer read-only for a final check before submitting.

## Fields backed by a connection

A [connection](connections.md#form-fields-backed-by-a-connection) whose *Used for* is
*Form lookups* or *Both* can feed fields:

- **Search** — a typeahead: the person types a few letters and picks one of the matches
  (an organisation unit, a facility, a product); the field stores the option's value and
  shows its label. Settings: the **connection**, what to **look up** in it (a DHIS2 metadata
  resource such as `organisationUnits`, or an HTTP connection's resource), **from** where
  (*live, from the source*; *stored copy* in ClickHouse; *search index* in Typesense — only
  the ways that connection offers are listed), **search after** how many characters, and
  **filter by** another field — options are then the children of that field's value, and
  the search waits until it is filled in.
- **Short text → Check against a connection** — the value is typed freely but must be one
  the connection knows (a national id, a registration number). As it is typed, the form says
  whether it was found; set the **message when not found**.

Either way the server checks the value again when the record is saved, so an answer the
connection does not know is never stored. When the source cannot be reached a draft still
saves, but submitting waits until it can be checked.

## Tables

A table holds repeating rows: the allergies of a patient, the analytes of a lab result. Each
**column** has a label, a type — text, long text, number, whole number, date, dropdown (with
its options), yes/no, or link to record — and **Req.** when every row needs it.

**Rows** are edited *in the table* (every cell is an input, good for two or three short
columns) or *in a pop-up*: the table lists the rows read-only with **Edit** and **Delete**,
and **Add row** opens one row at a time with full-size controls and its own validation.
Give the pop-up a **name of one row** ("allergy") for its title. **Add rows**, **Edit rows**
and **Delete rows** can each be switched off; **Most rows** caps the table.

## Sub-forms and linked records

Some records belong to another one: a patient has a profile, and then any number of lab
requests, lab results, diagnoses and medications. Each of those is a **sub-form** — a form of
its own, with its own fields, workflow and access — whose records are attached to one
profile.

1. In the parent form (the profile), open **Sub-forms** under the fields and choose
   **Create a new sub-form** (save the parent first), or **Link an existing form**.
2. A new sub-form is marked **Only filled in as part of another form**: it is not offered on
   its own, and saving it the first time adds it to the parent (as the parent's next draft).
3. For each link set its **label**, the **columns** shown in the list of records, and
   optionally **at least** (records needed before the parent can be submitted) and **at
   most**. With steps or tabs, **Its own step** gives the records a step; otherwise they
   follow the other sections.
4. Publish the sub-forms and the parent.

People filling in the profile save it first (**Save and continue**), then add, open and
delete its records from each step. A record keeps its own workflow — a lab result can be
verified by a lab supervisor after the profile was registered — and everyone who can see the
profile sees its records. Give the clinical roles that add records later (lab staff,
pharmacists) **Who sees every submission** on the parent, so they can open it.

**Linking records to each other** — a lab result answers one lab request, a medication may be
for a lab result — is a **Link to record** field in the sub-form: choose the form it links to
and the fields that name a record in the picker. It offers the records of that form that
belong to *the same parent* (this patient's lab requests). Left empty, the record belongs to
the parent alone — a medication for the patient in general. A record that others link to
cannot be deleted until they are deleted or relinked.

!!! example "Sample: patient care record"
    **Design → Samples → Install sample** creates and publishes five linked forms for your
    organisation: *Patient profile* (with an allergies table edited in a pop-up), *Lab
    request*, *Lab result* (linked to its request, with a results table), *Diagnosis* and
    *Medication* (optionally linked to a lab result). Lab steps are for the
    `lab-technician` / `lab-supervisor` roles, dispensing for `pharmacist`.

!!! example "Sample: accreditation"
    *Accreditation* installs the application organisations file to be accredited for their
    HIV & AIDS work — profile, leadership and staff, programmatic interventions,
    coordination, M&E, financial management, with the supporting PDFs — and two sub-forms:
    the reviewers' *technical review* checklist and the organisation's yearly *annual
    report* (each national strategic intervention as a table of key activities with
    planned and actual outputs, next year's plan, and HIV & AIDS financing). The application
    goes *Submit* → *Accept* (`accreditation-reviewer`) → *Endorse*
    (`accreditation-endorser`) → *Approve* (`accreditation-approver`); any of them can
    *Return for corrections* or *Reject* with a comment.

    Applications captured with the legacy accreditation form (`/alkuistore`, type
    `accreditation`) are moved over once with

    ```bash
    uv run python -m smartai.server.forms.migrate_accreditation --organization <org> --install --dry-run
    uv run python -m smartai.server.forms.migrate_accreditation --organization <org> --install --user-map users.json
    ```

    Each becomes an *Accreditation* in the state its approvals reached, its uploads copied
    from GridFS to S3, its `approval1` checklist a *technical review* record, and its
    history — submission and each approval with reviewer, time and comment — as workflow
    events (the first one keeps the whole legacy document). `--user-map` maps legacy user
    ids to Casdoor user ids; the report lists unmapped ones, uploads that were missing and
    records that do not validate (skipped unless `--allow-invalid`). Running it again skips
    what was already migrated. Region, district and subcounty are kept as names; legacy
    annual reports are not migrated.

## Workflow

A submission is always in one **state**. **Steps** move it from state to state; each step is
a button on the submission for the people allowed to take it.

Start from a pattern and adjust:

| Pattern | States and steps |
|---|---|
| **Submit only** | draft —*Submit*→ submitted |
| **Review & approve** | draft —*Submit*→ submitted —*Approve*→ approved, or —*Send back* (comment)→ rejected —*Reopen*→ draft |
| **Two-level approval** | draft → submitted —*Verify*→ verified —*Approve*→ approved; either reviewer can *Send back* |

For each **state**: whether new submissions **start here**, and whether answers **can still
be edited** in it. For each **step**: its button label, the states it is available from, the
state it moves to, **who can do it**, and whether a **comment is required**.

When *who can do it* is left empty, a step out of an editable state is for **the person who
started it** (that is how *Submit* works); any other step is for **administrators only**.

## Access

| Setting | Empty means |
|---|---|
| **Who can fill it in** | Everyone in the organisation. |
| **Who sees every submission** | Whoever can take a review step in the workflow. Everyone else sees only their own submissions. |
| **Who can change answers** | The person who started it — and only while the submission is in an editable state. |

"Who" is any mix of **roles**, **groups** and **people** (Casdoor user ids), and for steps
also **the person who started it**. The pickers list your organisation's roles and groups
from Casdoor (`GET /auth/directory`); if Casdoor cannot be reached you can type names.
Membership is managed in Casdoor: move someone into the `district-managers` group and they
can approve at once, without changing the form.

## Saving, versions and publishing

- **Save draft** stores the definition as a draft, visible only to designers.
- **Publish** makes the version available: it appears in the sidebar of everyone it is
  meant for.
- A **published version never changes**. Editing a published form and saving starts the
  next version as a draft; the published one stays live until you publish the new one.
  Submissions stay pinned to the version they were filled in with.

The builder checks the obvious (a name, a valid id, at least one field, options for choice
fields, a form for every sub-form and link) before saving. Publishing checks that every
sub-form exists; the server validates the whole definition and reports anything else.

## Beyond the visual editor

The **JSON** tab edits the full [Form Definition Language](api.md#form-definition-language):
calculated fields (`behavior`), validation and calculation `rules`, conditions on the data in
permissions, data sources for dropdowns loaded from an API. The visual editor keeps anything
it does not understand intact, and shows "custom" where a setting is beyond it.
