# SmartAI

**SmartAI** (the *Bombeke Beyond Data Platform*) brings facility registries, field
assessments and service data onto one platform, so teams can map their infrastructure,
see the gaps, and move plans from proposal to approval.

<div class="grid cards" markdown>

-   :material-rocket-launch: **[Getting started](getting-started.md)**

    Run the API and the web app locally in about fifteen minutes.

-   :material-form-select: **[Designing forms](form-builder.md)**

    Build data-capture forms with sections, rules, review workflows and access by role.

-   :material-shield-account: **[Authentication & Casdoor](authentication.md)**

    Organisations, roles, groups and permissions — all managed in Casdoor.

-   :material-cloud-upload: **[Deployment](deployment.md)**

    The Docker image, configuration, and publishing the web app on GitHub Pages.

</div>

## What it does

| Capability | What you get |
|---|---|
| **Forms & workflows** | Versioned forms designed in the browser, filled in on the web or mobile, reviewed and approved through a workflow; every event audited and streamed to the lakehouse. |
| **Organisations & permissions** | Users belong to Casdoor organisations; their roles, groups and permissions decide which forms they can fill in, review or design. |
| **Data integration** | Streaming ingestion from REST, SQL, NoSQL and Kafka into an Iceberg/ClickHouse lakehouse; scheduled DHIS2 ingestion with Temporal. |
| **Search & AI** | Vector search (Milvus/Typesense) and natural-language queries over the data (LangChain with Ollama, OpenAI, Anthropic and others). |
| **Mobile capture** | Offline-first observation sync with photo uploads, for the companion mobile app. |

## How the pieces fit

```mermaid
flowchart LR
  subgraph Clients
    W["Web app<br/>React · ui/"]
    M[Mobile app]
  end
  subgraph API["SmartAI API · FastAPI"]
    A["/auth"]
    F["/forms"]
    O["/observations · /tasks · …"]
  end
  C[("Casdoor<br/>users · orgs · roles")]
  P[("PostgreSQL<br/>forms")]
  K{{Kafka}}
  CH[(ClickHouse)]
  I[("Iceberg on S3")]
  T[Temporal worker]
  D[DHIS2]

  W & M --> API
  A <--> C
  F --> P
  P -- form events --> K
  T -- fetch --> D
  T --> K
  K --> CH
  O --> I --> CH
```

The **web app** (`ui/`) is a static site: the API can serve it at `/ui/`, or it can be
hosted anywhere — including [GitHub Pages](ci-cd.md) — and pointed at the API.

## Where things are

| Path | What lives there |
|---|---|
| `smartai/app.py` | The FastAPI application: routers, middleware, startup. |
| `smartai/auth/` | Sign-in (`/auth`): Casdoor SSO, password sign-in, tokens, the role directory. |
| `smartai/server/forms/` | The form engine (`/forms`): definitions, instances, workflow, files. |
| `smartai/orchestration/`, `smartai/connectors/` | DHIS2 and HTTP connections (Temporal) and stream pipelines (QuixStreams). |
| `ui/` | The web app: landing page, workspace, form renderer and form builder. |
| `docker/` | Sample configuration and docker-compose files for local infrastructure. |
| `docs/` | This documentation. |
