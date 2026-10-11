# Dashboards & Superset

[Apache Superset](https://superset.apache.org/) is the dashboard and BI module. People
see their dashboards inside the app. Those who build dashboards open Superset from the
app. Either way there is **one sign-in**, the app's (Casdoor), and what each person can do
follows their Casdoor roles, groups and permissions.

- **Dashboards** (sidebar). Each dashboard the user may see is a tab, or a drop-down when
  there are more than six. One dashboard is shown at a time, embedded with
  `@superset-ui/embedded-sdk`.
- **Edit in Superset** on a dashboard the user may edit, and **BI setup → Open Superset**,
  open Superset in a new tab, already signed in. Superset's logo (tooltip "SmartAI: back to
  the app") leads back to the app (`SMARTAI_APP_URL`), and signing out of Superset does too.
- **BI setup** syncs Superset's dashboards into the app and chooses which are shown, in what
  order.

The web app never contains Superset's address. The API returns it only to signed-in users
allowed to see a dashboard (with that dashboard's guest token) or to open Superset (with a
one-time sign-in link).

## How it works

```mermaid
sequenceDiagram
    participant B as Browser (app)
    participant A as SmartAI API
    participant S as Superset
    Note over B,S: Viewing a dashboard
    B->>A: POST /bi/dashboards/{slug}/embed (bearer token)
    A->>A: dashboards:{slug}:read?
    A->>S: guest token for that dashboard (service account)
    A-->>B: superset_domain, embedded_id, guest_token
    B->>S: iframe /embedded/{uuid} with the guest token
    Note over B,S: Opening Superset
    B->>A: POST /bi/sso (bearer token)
    A->>A: role from the grants, one-time code into Valkey (60 s)
    A-->>B: https://bi…/smartai/sso?code=…
    B->>S: GET /smartai/sso?code=…
    S->>A: POST /bi/sso/token (code + client secret)
    A-->>S: user, roles, dashboards it may edit
    S-->>B: signed in (Superset session)
```

Superset never shows a login form. Its `/login/` sends the browser to the app's
`#/bi/setup?open=1`. If the user is signed in to the app, that page signs them in to
Superset and returns immediately; otherwise it first shows the app's sign-in page.
Signing out of Superset returns to the app.

The Superset side is the small `smartai_superset` module in `docker/superset/`, a custom
security manager. It creates or updates the Superset user on every sign-in from what the API
sends, so a change in Casdoor takes effect the next time the user opens Superset.

## Who sees what

Dashboards use the `dashboards` resource of the [permission keys](user-management.md#permission-keys):

| Key | In the app | In Superset |
|---|---|---|
| `org:smartai:dashboards:<slug>:read` | The dashboard is listed and embedded | — |
| `org:smartai:dashboards:read` | Every dashboard of the organisation | — |
| `org:smartai:dashboards:<slug>:update` (or `design`) | **Edit in Superset** on it | Signed in with `role_map.dashboard_editor`, as an **owner** of that dashboard, with access to its datasets |
| `org:smartai:dashboards:design` | **BI setup**: sync, every dashboard | `role_map.editor` (`Alpha`, `sql_lab`): build charts and dashboards |
| `org:smartai:dashboards:manage`, or an administrator | Also rename, reorder, hide, remove | `role_map.admin` (`Admin`) |

A deny (`!org:smartai:dashboards:<slug>:read`) hides one dashboard from someone who sees
all the others. Ownership follows the grants: when an editor's `update` grant is withdrawn,
they stop being an owner the next time they open Superset.

Syncing a dashboard gives it default roles and a team group in its organisation, as for
forms and connections:

| Role | Permission |
|---|---|
| `dashboard-<slug>-viewer` | read |
| `dashboard-<slug>-subscriber` | read, notify |
| `dashboard-<slug>-editor` | read, update, design |
| `dashboard-<slug>-manager` | manage |

The `dashboard-<slug>-team` group gets the viewer role. So to share the "Cases" dashboard
with district officers, you add their group to `dashboard-cases-viewer` (or put them in
`dashboard-cases-team`) under **Administration → Users & access**.

Dashboards synced by a user belong to that user's organisation. Those synced by an
administrator of a global organisation are shared with every organisation; each
organisation still decides who sees them through its own grants. Guest tokens can carry
row-level security, so a shared dashboard shows each organisation only its own rows (see
`rls` below).

## Running Superset (podman)

`docker/docker-compose-superset.yaml` runs `nataaha/smartai-superset` from Docker Hub, Superset 6 built
from `docker/superset/Containerfile` by CI ([Superset image](ci-cd.md#superset-image)), so
nothing is built locally. The image adds the ClickHouse driver
(`clickhouse-connect`), the PostgreSQL driver and the sign-on module. The compose file also
runs a PostgreSQL metadata database and a Valkey cache. A one-off `superset-init` container
upgrades the schema, creates the service account and syncs the roles (including
`smartai_dashboard_editor`).

1. Create the environment file and fill in the secrets:

    ```bash
    cp docker/superset.env.example docker/superset.env
    openssl rand -base64 42   # SUPERSET_SECRET_KEY
    openssl rand -base64 42   # GUEST_TOKEN_JWT_SECRET
    openssl rand -hex 32      # SMARTAI_SSO_CLIENT_SECRET (also superset.sso_client_secret)
    ```

    | Variable | Purpose |
    |---|---|
    | `SUPERSET_SECRET_KEY` | Superset's Flask secret. |
    | `GUEST_TOKEN_JWT_SECRET` | Signs the guest tokens of embedded dashboards. |
    | `SUPERSET_SERVICE_USER`, `SUPERSET_SERVICE_PASSWORD` | The account the SmartAI API uses (`superset.username`/`password`). It is an `Admin`, needed to mint guest tokens and turn embedding on. |
    | `SMARTAI_SSO_CLIENT_ID`, `SMARTAI_SSO_CLIENT_SECRET` | The same values as `superset.sso_client_id`/`sso_client_secret`. |
    | `SMARTAI_APP_URL` | The web app; Superset's `/login/` sends users there. |
    | `SMARTAI_APP_ORIGINS` | Comma-separated origins allowed to frame Superset (CSP `frame-ancestors`). |
    | `SMARTAI_INTERNAL_URL` | The SmartAI API as Superset reaches it (`http://host.containers.internal:5000` for an API on the host). |

2. Start it from the published image, with podman:

    ```bash
    docker/superset/podman-up.sh
    ```

    The script pulls the image and starts the services one after the other, the same ones the
    compose file defines:

    | Container | What it does |
    |---|---|
    | `smartai-superset-db` | PostgreSQL 16, Superset's metadata (volume `smartai-superset-db`). The script waits until it accepts connections. |
    | `smartai-superset-cache` | Valkey, Superset's cache. |
    | `smartai-superset-init` | Runs once in the foreground (`/app/docker/smartai-init.sh`): `superset db upgrade`, creates the service account, `superset init` (roles, including `smartai_dashboard_editor`). If it fails, the script stops and Superset is not started. |
    | `smartai-superset` | Superset on port 8088. The script waits until `/health` answers. |

    The containers share the `smartai-superset` network, where they reach each other as
    `superset-db` and `superset-cache`. They restart with the containers' `unless-stopped`
    policy. Run the script again after a new image is published: it pulls the image and
    re-runs `superset-init`, which is safe to repeat. Then it recreates Superset; the database
    and its data are kept. `docker/superset/podman-up.sh down` removes the containers and
    keeps the data volume.

    | Variable | Default | |
    |---|---|---|
    | `SUPERSET_IMAGE` | `docker.io/nataaha/smartai-superset:6.1.0` | Another tag (`:dev` for the `dev` branch's build) or Docker Hub account (`<DOCKERHUB_USERNAME>/smartai-superset`); a `localhost/…` image is not pulled. |
    | `SUPERSET_PORT` | `8088` | Host port. |
    | `SUPERSET_ENV_FILE` | `docker/superset.env` | The secrets from step 1. |

    Or use compose, which starts the same services, `superset-init` included (Superset
    waits for it to finish):

    ```bash
    podman-compose -f docker/docker-compose-superset.yaml up -d
    # or: docker compose -f docker/docker-compose-superset.yaml up -d
    podman logs smartai-superset-init   # check that the one-off init succeeded
    ```

    `podman-compose` only waits for `superset-init` to *stop* and does not check that it
    succeeded. The script does check. When changing `docker/superset/` itself, build locally
    with the override file:
    `podman-compose -f docker/docker-compose-superset.yaml -f docker/docker-compose-superset.build.yaml up -d --build`.

    Superset listens on `http://localhost:8088`. Put it behind your reverse proxy on its own
    subdomain with TLS (e.g. `https://bi.example.org`). That is the `url` the API hands to
    browsers. The app and Superset should be on the same site (`app.example.org` and
    `bi.example.org`), so browsers do not block the embedded dashboard's cookies.

3. Add the `superset:` section to the API config (below) and restart the API.

4. Sign in to the app as an administrator, then go to **Dashboards → BI setup → Open
   Superset**. You arrive in Superset as `Admin`. Go to **Settings → Database Connections → +
   Database → ClickHouse Connect** and connect the warehouse, e.g.
   `clickhousedb://user:password@clickhouse:8123/lakehouse`. Then add the
   [connection views](connections.md#views) (`dhis2_data_enriched`, `fhir_observations`,
   `hl7_observations`, …) as datasets and build dashboards from them.

5. Back in **BI setup**, select **Sync from Superset**. Every dashboard is registered, embedding
   is turned on for it, and its roles are created in Casdoor. Give people access in **Users &
   access**.

To enable the same thing on an existing Superset instead of the compose file, install the
module and the config:

- copy `docker/superset/smartai_superset/` and `superset_config.py` into a directory on
  Superset's `PYTHONPATH` (`/app/pythonpath` in the official image), or merge the settings
  into your own `superset_config.py`: `CUSTOM_SECURITY_MANAGER`, `AUTH_TYPE = AUTH_REMOTE_USER`,
  `FEATURE_FLAGS["EMBEDDED_SUPERSET"]`, `GUEST_TOKEN_JWT_SECRET`, the `SMARTAI_*` keys and
  the `frame-ancestors` CSP;
- run `superset init` once, so that the `smartai_dashboard_editor` role is created.

!!! warning "Existing Superset users"
    With the module, every sign-in goes through the app. Users created in Superset
    before (other than the service account, which signs in through the API) can no longer
    sign in. The app's users get Superset accounts named `<organisation>/<name>`.

## Configuration

The `superset:` section of the API config. Leave it out and dashboards are off: `/bi/me`
reports `configured: false` and the navigation hides them.

```yaml
superset:
  url: "https://bi.example.org"            # as the browser reaches it; only returned to allowed users
  internal_url: "http://localhost:8088"    # as the API reaches it (default: url)
  username: "smartai"                      # service account
  password: "…"
  sso_client_id: "superset"
  sso_client_secret: "…"                   # = SMARTAI_SSO_CLIENT_SECRET; empty: SSO never succeeds
  allowed_domains: ["https://app.example.org"]  # origins allowed to embed (empty: any)
  sso_code_ttl_seconds: 60
  role_map:                                # Superset roles per level, replaced on every sign-in
    admin: [Admin]
    editor: [Alpha, sql_lab]
    dashboard_editor: [Gamma, smartai_dashboard_editor]
  rls:                                     # row-level security of every guest token
    "*": ["organization = '{organization}'"]   # every dashboard
    cases: ["district = '{username}'"]          # one dashboard (by slug)
```

`rls` clauses are SQL filters Superset applies to every dataset of the dashboard, with
`{organization}` and `{username}` filled in from the viewer. Only use a clause on datasets
that have those columns. Every key can also be set from the environment, e.g.
`SMARTAI_SUPERSET__SSO_CLIENT_SECRET`.

`allowed_domains` lists every origin the web app is opened from (scheme, host and port, e.g.
both `http://localhost:5173` for `pnpm dev` and `http://localhost:5000` for the build the API
serves at `/ui/`). Superset checks the embedded dashboard's iframe against it and refuses
any other page with a bare 403. **Sync** writes it to every dashboard, so sync again after
changing it, and add the same origins to `SMARTAI_APP_ORIGINS` on Superset, which is what
may frame Superset at all. The embed call refuses an origin that isn't listed, and names it.

## API

| Route | Who | |
|---|---|---|
| `GET /bi/me` | signed in | `configured` and capabilities `view`, `design`, `manage`, `superset` (navigation) |
| `GET /bi/dashboards` | read | Dashboards the caller may see; `?all=true` adds hidden ones (BI setup) |
| `POST /bi/dashboards/sync` | `dashboards:design` | Register Superset's dashboards (`{"superset_ids": [..]}` for some only); missing ones are hidden |
| `PATCH /bi/dashboards/{id}` | `dashboards:manage` | `title`, `position`, `active` |
| `DELETE /bi/dashboards/{id}` | `dashboards:manage` | Remove from the app (it stays in Superset) |
| `POST /bi/dashboards/{slug}/embed` | `dashboards:<slug>:read` | Superset address, embedded id and a guest token for that dashboard only |
| `POST /bi/sso` | design, manage, or update on a dashboard | `{"next": "/sqllab/"}` or `{"dashboard": "<slug>"}`; returns a one-time sign-in link |
| `POST /bi/sso/token` | the SSO client credentials | Superset redeems a code (once); not for browsers |
