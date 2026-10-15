# Getting started

This guide runs the API and the web app on your machine, signs you in through Casdoor and
gets you to your first published form.

## 1. Prerequisites

| Tool | Version | Used for |
|---|---|---|
| Python | 3.13+ | The API (`smartai`) |
| [uv](https://docs.astral.sh/uv/) | recent | Python dependencies and running commands |
| Node.js | 22+ | The web app (`ui/`) |
| [pnpm](https://pnpm.io) | 11+ | Web app dependencies (`npm` and `yarn` are refused) |
| Docker | recent | Local infrastructure (databases, Kafka, Temporal) |
| A Casdoor server | 1.x | Users, organisations, roles — see [Authentication](authentication.md) |

The services the API talks to, and what needs them:

| Service | Needed for | Required? |
|---|---|---|
| **Casdoor** | Signing in, organisations, roles, groups | Yes |
| **PostgreSQL** | Forms: definitions, submissions, workflow events | Yes, for forms |
| **MongoDB** | Legacy schema/uischema/metadata modules, uploads, request audit log | Optional — omit `database:` to run without it |
| **Valkey / Redis** | Cache, mobile sessions | Yes |
| **S3 / MinIO** | Photos uploaded in forms and by the mobile app | For image fields |
| **Kafka** | Form events and DHIS2 pipelines | For streaming to ClickHouse |
| **ClickHouse**, **Gravitino/Iceberg** | Lakehouse and analytics | Optional |
| **Temporal** | Scheduled DHIS2 and HTTP connections | Optional |

## 2. Get the code and dependencies

```bash
git clone git@github.com:nataaha/smartai.git
cd smartai

uv sync --frozen                    # API core + dev tools
uv sync --frozen --extra server     # + NLP, vector search and PDF (what every route uses)

cd ui && pnpm install --frozen-lockfile && cd ..   # web app
```

!!! tip "Optional extras"
    Feature libraries are optional extras in `pyproject.toml`: `nlp`, `nlp-local`, `vector`,
    `pdf`, `server` (= nlp + vector + pdf), `ml`, `sinks`, `geoip`, `keycloak`. A route whose
    extra is missing answers **503** naming the extra, instead of failing at startup.

## 3. Start local infrastructure

```bash
# Valkey (Redis protocol) on :6379
docker compose -f docker/docker-compose.yml up -d

# PostgreSQL for forms, on :55432 as in the sample config
docker run -d --name smartai-postgres -p 55432:5432 \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=smartai postgres:16

# MongoDB on :27017
docker run -d --name smartai-mongo -p 27017:27017 mongo:7

# Optional
docker compose -f docker/docker-compose-kafka.yaml up -d      # Kafka (3 brokers)
docker compose -f docker/docker-compose-temporal.yaml up -d   # Temporal + UI on :8233
docker run -d --name smartai-minio -p 9000:9000 -p 9001:9001 \
  minio/minio server /data --console-address ":9001"          # S3-compatible storage
```

## 4. Configure

The API reads one YAML file at startup (despite the `.ini` extension):
**`/opt/smartai/config.ini`**. Start from the sample:

```bash
sudo mkdir -p /opt/smartai
sudo cp docker/config.conf /opt/smartai/config.ini
sudo chown "$USER" /opt/smartai/config.ini
```

Then edit at least these sections — every key is described in [Configuration](configuration.md):

```yaml
auth:                       # your Casdoor server and application
  server: "https://casdoor.example.org"
  client_id: "…"
  client_secret: "…"
  org_name: "my-org"
  application_name: "smartai"
  certificate: "/opt/smartai/cert_public.pem"   # the application's cert (public part)
database:                   # MongoDB (optional)
  url: "localhost"
postgres:                   # forms
  host: localhost
  port: 55432
  username: postgres
  password: postgres
  db_name: smartai
cache:
  host: localhost
origins:                    # CORS: where the web app is served from
  - "http://localhost:5173"
```

!!! warning
    The API refuses to start without the config file. Never commit a real config: keep
    secrets in the deployed file or your secret store.

## 5. Run

=== "Everything, like the container"

    ```bash
    ./bootstrap.sh
    ```

    Syncs dependencies, starts the Temporal worker and the two stream pipelines, then the API
    on **http://localhost:5000**.

=== "Just the API"

    ```bash
    uv run granian --interface asgi --host 0.0.0.0 --port 5000 --workers 1 smartai.app:app
    ```

Then the web app, in a second terminal:

```bash
cd ui
pnpm dev           # http://localhost:5173 — proxies /forms, /connections, /bi, /auth and /site to :5000
```

Check the API with `curl localhost:5000/health` and browse the interactive API docs at
**http://localhost:5000/docs**.

## 6. Sign in and publish your first form

1. In Casdoor, add `http://localhost:5173/` to the application's **Redirect URLs**, and give
   your user the **`form-designer`** role (or `admin`). See [Authentication](authentication.md).
2. Open **http://localhost:5173**, choose **Sign in → Continue with single sign-on**.
3. In the sidebar, under **Design**, choose **New form → Infrastructure site assessment**.
4. Adjust fields, the workflow and access, check the **Preview** tab, then **Publish**.
5. The form now appears under **Forms** for everyone in your organisation it is meant for.
   Fill it in; reviewers find the submission in their **Inbox**.

Next: [Using the app](user-guide.md) · [Designing forms](form-builder.md)
