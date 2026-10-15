# Users & access

**Administration → Users & access** in the web app manages the people of your
organisation and what they may do. The data lives in [Casdoor](authentication.md):
SmartAI uses Casdoor's model (users, groups, roles, permissions) but you don't
need Casdoor's own admin screens for everyday work.

## The model

```mermaid
flowchart LR
  U[User] -- member of --> G[Group]
  G -- sub-group of --> G2[Parent group]
  U -- holds --> R[Role]
  G -- holds --> R
  R -- includes --> R2[Other role]
  R -- holds --> P[Permission]
  G -. may hold .-> P
  U -. may hold .-> P
  P --> K["actions × resources<br/>moh:smartai:lab-request:lab-result:approve"]
```

- **Users** belong to one or more **groups**. A new user joins the default
  group (`default`, see [`auth.access.default_group`](#configuration)) unless you
  pick others.
- **Groups** are teams: a ward, a lab section, the people who get the weekly
  report. Groups can sit inside other groups; members of a sub-group count as
  members of the groups above it.
- **Roles** are bundles of permissions. A role is held by users directly or by
  whole groups, and can *include* other roles (holders of `senior-nurse` also get
  everything `nurse` grants).
- **Permissions** say what may be done (actions) on what (resources). They are
  usually held by roles, but can be given to a group or a person directly.

So a user's access is the sum of: permissions given to them, to any of their
groups (and parent groups), and to any role they hold — directly, through a
group, or through an including role. A permission with the effect **Deny**
overrides every allow it matches.

## Permission keys

A permission's resources and actions combine into keys of the form

```
organisation : application : resource [ : sub-resource ] : action
moh          : smartai     : lab-request : lab-result      : approve
```

| Segment | Meaning |
|---|---|
| organisation | The Casdoor organisation (`moh`). |
| application | `auth.access.application` (`smartai`). |
| resource | A form (its key, e.g. `lab-request`), `integrations`, `dashboards`, or a platform area: `users`, `roles`, `groups`, `permissions`, `settings`, `forms` (the form builder). |
| sub-resource | Optional: a part of the resource — a sub-form (`lab-result`), a section (`pharmacy`, `diagnosis`), a connection under `integrations`. |
| action | `read`, `write` (create), `update`, `delete`, `review`, `approve`, `run`, `export`, `design`, `notify` (receive reports), `manage` (everything), or your own. |

In Casdoor the resource part is stored in the permission's **resources** and the
verbs in its **actions** (any strings; the permission's resource type is
`Custom`). Matching rules:

- `*` in any segment matches anything (`moh:smartai:*` with `manage` is "everything in moh");
- a grant without a sub-resource covers all of its sub-resources;
- `manage` (or `*`) covers every action, including ones added later.

### What the keys unlock

| Key | Effect |
|---|---|
| `org:app:<form>:write` | Start a submission of the form (on top of the form's own settings). |
| `org:app:<form>:update` | Edit submissions while they are editable. |
| `org:app:<form>:read` / `review` / `approve` | See every submission of the form in the organisation. |
| `org:app:<form>:<action>` | Take the workflow step whose action is `<action>` (`approve`, `reject`, `assign-review`, …). |
| `org:app:forms:design` | Design forms (like the `form-designer` role). |
| `org:app:integrations:read` / `write` / `update` / `delete` / `run` | The `workflow:view` / `create` / `update` / `delete` / `run` permissions on [connections](connections.md#who-can-do-what). |
| `org:app:dashboards:<slug>:read` | See that Superset dashboard in the app ([Dashboards & Superset](superset.md#who-sees-what)); without `<slug>`, every dashboard. |
| `org:app:dashboards:<slug>:update` / `design` | Edit that dashboard in Superset, signed in from the app. |
| `org:app:dashboards:design` / `manage` | BI setup: sync dashboards, use Superset as an editor (`design`) or administrator (`manage`). |
| `org:app:users` / `roles` / `groups` / `permissions` : `read` / `write` / `update` / `delete` | Manage users and access (see below). |

## Default access for new forms and connections

Creating a form or a connection gives it, in its organisation:

| Kind | Roles (one permission each, on the resource's key) | Team group gets |
|---|---|---|
| Form | `form-<key>-viewer` (read), `-editor` (read, write, update), `-reviewer` (read, review), `-approver` (read, review, approve), `-manager` (manage) | editor |
| Connection | `integration-<id>-viewer` (read), `-operator` (read, run), `-manager` (manage) | viewer |
| Dashboard (synced from Superset) | `dashboard-<slug>-viewer` (read), `-subscriber` (read, notify), `-editor` (read, update, design), `-manager` (manage) | viewer |

plus a group `form-<key>-team` / `integration-<id>-team`. So to let the night
lab staff approve results you put them in a group and give the group the
`-approver` role — or build a more specific permission on the sub-resource.

Provisioning is idempotent and never changes what already exists. Forms and
connections created earlier are set up from **Resources → Set up access**.
`auth.access.auto_provision: false` turns the automatic part off.

**Overview → Set up defaults** (`POST /auth/admin/bootstrap`) creates, once per
organisation: the default group, a `report-recipients` group (read and `notify`
on dashboards), and the roles `org-admin` (everything), `user-admin` (users,
roles, groups, permissions), `form-designer`, `workflow-admin` and `settings-admin`
(the platform settings, see the [user guide](user-guide.md#platform-settings)).

## Who can manage users

- Casdoor administrators (`isAdmin`) and holders of a role in
  `auth.access.admin_roles` (`admin`, `user-admin`, `org-admin`) manage their own
  organisation; administrators of the `built-in` organisation manage every
  organisation (`?organization=` on the API).
- Anyone else needs the grant for the area and action: e.g. a help desk with
  `moh:smartai:users:read` and `moh:smartai:users:update` can look people up and
  move them between groups. Changing who holds a role also needs
  `roles:update`; attaching permissions to a role needs `permissions:update`.
- Nobody can disable or delete their own account here.

## The pages

| Tab | What you do there |
|---|---|
| **Overview** | Counts (users, users without a role, roles, groups) and the organisation defaults. |
| **Users** | Search by name, email or phone; filter by group, role (held in any way) or status. Open a user to change profile, password, groups, roles, or suspend the account. **What they can do** lists every group, role and grant with where it comes from. |
| **Roles** | Your roles first; the generated ones folded by form or connection. A role's panel edits who holds it (people and groups), the roles it includes and its permissions — **Grant something new** builds a permission for it on the spot. |
| **Groups** | The group tree. A group's panel edits its parent, members and the roles every member holds. |
| **Permissions** | Grouped by resource. The editor picks resources from the catalogue (or a name you type), an optional part, toggles actions, Allow/Deny, and who holds it, and previews the resulting keys. |
| **Resources** | Every form (with sub-forms as parts), connection and platform area, its key, and whether its default access exists. |

Changes take effect within `auth.access.cache_seconds` (30 s by default): the API
caches each organisation's roles, groups and permissions that long.

## API

All under `/auth` (bearer token); see the interactive docs at `/docs`.

| Endpoint | Purpose |
|---|---|
| `GET /auth/admin/me` | The caller's capabilities per area, the action list and access levels. |
| `GET /auth/me/access` | The caller's own groups, roles and grants. |
| `GET /auth/admin/overview` | Counts. |
| `GET\|POST /auth/admin/users`, `GET\|PATCH\|DELETE /auth/admin/users/{name}` | Users; `PATCH` with `groups` / `roles` replaces the memberships. |
| `GET /auth/admin/users/{name}/access` | Effective access with sources. |
| `GET\|POST /auth/admin/roles`, `GET\|PATCH\|DELETE /auth/admin/roles/{name}` | `users`, `groups`, `roles` (included) and `permissions` lists. |
| `GET\|POST /auth/admin/groups`, `GET\|PATCH\|DELETE /auth/admin/groups/{name}` | `parent` (`clear_parent` for top level), `members`, `roles`. |
| `GET\|POST /auth/admin/permissions`, `GET\|PATCH\|DELETE /auth/admin/permissions/{name}` | `resources`, `actions`, `effect`, `users`, `groups`, `roles`. |
| `GET /auth/admin/resources` | The catalogue. |
| `POST /auth/admin/resources/provision` | Default access for one resource: `{"kind": "form", "resource": "lab-request"}`. |
| `POST /auth/admin/bootstrap` | Organisation defaults. |

Casdoor stores each relation on one side (group membership on the user, role
holders on the role, permission holders on the permission); the API keeps them
in step so every list can be edited from either side, and removes references
when a user, group or role is deleted.

## Configuration

```yaml
auth:
  access:
    application: "smartai"      # the application segment of keys
    default_group: "default"    # group new users join
    auto_provision: true        # default access for new forms and connections
    cache_seconds: 30
    casdoor_model: ""           # Casdoor model for new permissions ("" = built-in)
    admin_roles: ["admin", "user-admin", "org-admin"]
```

The Casdoor application's client ID and secret (`auth.client_id`,
`auth.client_secret`) are used for these calls, so the application must be
allowed to manage its organisation's users, roles, groups and permissions.
