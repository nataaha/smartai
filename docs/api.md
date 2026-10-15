# API

The running API documents itself: **`/docs`** (Swagger UI), **`/redoc`** and
**`/openapi.json`**. This page summarises the routes the web app uses. Every route except
the public `/auth` ones needs `Authorization: Bearer <token>` (see
[Authentication](authentication.md)).

## Forms — `/forms`

| Method & path | Purpose | Who |
|---|---|---|
| `GET /forms` | Forms of the caller's organisation (and shared ones), with `canCreate`, `canReview`, `canDesign`. Designers also get drafts. | Everyone |
| `GET /forms/me` | The caller (organisation, roles, groups, permissions) and capabilities. | Everyone |
| `GET /forms/inbox` | Instances on any form where the caller can take a workflow step now. | Everyone |
| `GET /forms/mine?state=` | The caller's own instances across forms. | Everyone |
| `GET /forms/spec` | JSON Schema of the Form Definition Language. | Everyone |
| `GET /forms/samples` | Ready-made sets of linked forms. | Everyone |
| `POST /forms/samples/{name}` | Create and publish a sample's forms for the caller's organisation (existing ids are skipped). | Designers |
| `POST /forms` | Create a definition (draft v1). | Designers |
| `GET /forms/{id}?version=` | A definition: the latest published one, or a given version. | Everyone (drafts: designers) |
| `PUT /forms/{id}` | Change the draft, or start the next version. | Designers |
| `POST /forms/{id}/versions/{v}/publish` | Publish a version. | Designers |
| `GET /forms/{id}/runtime?mode=&instance_id=&parent_id=` | The form resolved for the caller (`parent_id`: a new sub-form record of that instance). | Everyone |
| `GET /forms/{id}/instances?state=&mine=&parent_id=` | Instances; reviewers see their organisation's, others their own. With `parent_id`: the sub-form records of that instance, for everyone who sees it. | Everyone |
| `POST /forms/{id}/instances` | Start a submission (saved as a draft); `{"data", "parentId"}` for a sub-form record. | Who may fill it in |
| `GET`, `PATCH /forms/{id}/instances/{iid}` | Read / save a submission. | Owner, reviewers, whoever sees its parent |
| `DELETE /forms/{id}/instances/{iid}` | Delete it while editable; `409` while records belong to it or link to it. | Who may edit it |
| `POST /forms/{id}/instances/{iid}/submit` | Validate fully and run `submit`. | Per workflow |
| `POST /forms/{id}/instances/{iid}/transitions/{action}` | Run a workflow step (`{comment, data}`). | Per workflow |
| `GET /forms/{id}/instances/{iid}/workflow` | State, open steps, history. | Owner, reviewers |
| `POST /forms/files`, `GET /forms/files/{fid}/content` | Upload / fetch images and PDF documents. | Everyone |

Errors: `403` not allowed, `404` not found *or not visible to you*, `409` version or workflow
conflict, `422` invalid data with `{"detail": {"message", "errors": {field: [messages]}}}`.

## Form Definition Language

A minimal definition with a review workflow:

```json
{
  "id": "water-point-check",
  "formEngine": "1.0",
  "metadata": {"name": "Water point check", "category": "wash", "tags": []},
  "data": {"schema": {
    "type": "object",
    "properties": {
      "site": {"type": "string", "title": "Water point"},
      "functional": {"type": "string", "enum": ["yes", "no"], "title": "Functional?"},
      "problem": {"type": "string", "title": "What is wrong?"}
    },
    "required": ["site", "functional"]
  }},
  "ui": {"layout": {"type": "grid"}, "fields": [
    {"name": "site"},
    {"name": "functional", "component": "radio",
     "options": [{"value": "yes", "label": "Yes"}, {"value": "no", "label": "No"}]},
    {"name": "problem", "component": "textarea", "visibleWhen": {"field": "functional", "eq": "no"}}
  ]},
  "workflow": {
    "states": ["draft", "submitted", "approved", "rejected"],
    "initial": "draft",
    "transitions": [
      {"from": "draft", "to": "submitted", "action": "submit"},
      {"from": "submitted", "to": "approved", "action": "approve",
       "authorization": {"any": [{"roles": ["supervisor"]}, {"groups": ["district-managers"]}]}},
      {"from": "submitted", "to": "rejected", "action": "reject", "requireComment": true,
       "authorization": {"roles": ["supervisor"]}}
    ]
  },
  "permissions": {"create": {"roles": ["enumerator", "supervisor"]}}
}
```

**Authorization** nodes combine `role`/`roles`, `group`/`groups`, `user`/`users`,
`owner: true` and `expression` (a condition on the data); every condition on one node must
hold, and `any` / `all` combine nodes. Expressions are JSON, never code — e.g.
`{"field": "amount", "lt": 1000000}`, `{"all": [...]}`, `{"add": [{"field": "a"}, 1]}`.

### Sub-forms and linked records

A parent definition lists the forms whose records belong to its instances; a child is an
instance of its own form with `parentId` set (stored as `parent_id` on `form_instances`, and
on every `forms.events` message and ClickHouse `form_events` row):

```json
{
  "id": "patient-profile",
  "subforms": [
    {"id": "labRequests", "form": "lab-request", "label": "Lab requests",
     "columns": ["test", "requestedDate"], "minItems": 0, "maxItems": 20}
  ],
  "ui": {"layout": {"type": "stepper"}, "steps": [
    {"id": "profile", "title": "Profile", "fields": ["firstName", "lastName"]},
    {"id": "lab-requests", "title": "Lab requests", "component": "subform", "subform": "labRequests", "fields": []}
  ]}
}
```

- `standalone: false` on the child: it can only be created with a `parentId`, and is not
  offered in the catalog.
- The parent's pinned version must list the child's form (`409` otherwise); `maxItems` is
  checked on create, `minItems` when the parent leaves an editable state (`422`, key `_form`).
- A `reference` field (or table column) stores another record's id:
  `{"name": "labRequest", "component": "reference", "props": {"form": "lab-request", "labelFields": ["test"]}}`
  with schema `{"type": "string", "format": "uuid"}`. The server accepts only a record of
  that form with the same parent (`422` "The linked record could not be found.").
- Tables: `props.editMode: "dialog"` edits one row at a time in a pop-up (`itemLabel` names a
  row); `addable` / `editable` / `deletable` switch actions off.

## Connections — `/connections`

[Connections](connections.md) — HTTP connections (`type: http`) and DHIS2 connections
(`type: dhis2`). Every route needs a signed-in user; the permission each needs is in the last
column. Secrets are write-only (responses carry `has_secret`).

| Route | | Permission |
|---|---|---|
| `GET /connections/me` | What the caller may do (drives the navigation). | — |
| `GET /connections` | Connections of the caller's organisation. | `workflow:view` |
| `POST /connections` | Create, and schedule unless `active` is false; `type` picks the spec. | `workflow:create` |
| `POST /connections/test` | Fetch the first page of an unsaved connection (DHIS2: sign in). | `workflow:create` or `update` |
| `GET /connections/{id}` | One connection. | `workflow:view` |
| `PATCH /connections/{id}` | Change; an omitted `secret` is kept, `clear_secret` drops it. | `workflow:update` |
| `DELETE /connections/{id}` | Delete with its schedule and run history. | `workflow:delete` |
| `POST /connections/{id}/test` | Test, with the stored secret unless one is given. | `workflow:create` or `update` |
| `POST /connections/{id}/start` · `/stop` | Resume / pause the schedule (stop also cancels a running pull). | `workflow:run` |
| `POST /connections/{id}/run` | Pull now (503 when Temporal is unreachable); DHIS2: `?stream=data\|tracker\|metadata`. | `workflow:run` |
| `POST /connections/{id}/backfill` | DHIS2: reload a period range of one stream (`stream`, `start`, `end`). | `workflow:run` |
| `GET /connections/{id}/runs` | Run history, newest first. | `workflow:view` |

## Auth — `/auth`

See [Authentication](authentication.md#other-auth-endpoints) for the full list. The web app
uses `GET /auth/login`, `POST /auth/callback`, `POST /auth/login/password`,
`POST /auth/register`, `POST /auth/refresh`, `POST /auth/logout`,
`POST /auth/sessions/revoke`, `GET /auth/forgot` and `GET /auth/directory`.

## Site settings — `/site`

| Route | What it does | Who |
|---|---|---|
| `GET /site/settings` | Start page (`landing` / `login`), platform name and the public pages' texts. | anyone (no token) |
| `GET /site/me` | `can_edit`, and who changed the settings last (only to those who may edit). | signed in |
| `PUT /site/settings` | Replace them; plain text, bounded lengths, unknown fields refused. | administrators of a global organisation |

Stored in the PostgreSQL table `site_settings`.

## Other routers

`/tasks/{workflow_id}` (status of a connection run or backfill; signed-in users), `/observations` (mobile sync and lakehouse), `/integration`,
`/analytics`, `/gateways` (NLP), `/schemas`, `/uischemas`, `/metadata`, `/upload`, `/email`,
`/pipelines`, `/inference`, plus `/health` and `/ready` for probes.
