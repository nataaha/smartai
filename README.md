# SmartAI — Bombeke Beyond Data Platform

[![Docs & Pages](https://github.com/nataaha/smartai/actions/workflows/pages.yaml/badge.svg)](https://github.com/nataaha/smartai/actions/workflows/pages.yaml)
[![Docker image](https://github.com/nataaha/smartai/actions/workflows/docker.yaml/badge.svg)](https://github.com/nataaha/smartai/actions/workflows/docker.yaml)

Map your infrastructure, capture field data, and plan what comes next. SmartAI brings
facility registries, field assessments and service data onto one platform:

- **Forms & workflows** — design data-capture forms in the browser, fill them in on the web
  or mobile, review and approve them through configurable workflows.
- **Organisations & permissions** — users, organisations, roles and groups managed in
  [Casdoor](https://casdoor.org) decide who fills in, reviews or designs each form.
- **Data integration** — streaming ingestion from REST, SQL, NoSQL and Kafka into an
  Iceberg/ClickHouse lakehouse; scheduled DHIS2 ingestion with Temporal.
- **Search & AI** — vector search and natural-language queries over your data.
- **Dashboards & alerts** — Apache Superset dashboards embedded in the app with single
  sign-on into Superset (access from Casdoor), Drupal integration, notifications.

📖 **Documentation: <https://nataaha.github.io/smartai/>** (source in [`docs/`](docs/))

## Quick start

```bash
uv sync --frozen --extra server                 # API (Python 3.13, uv)
(cd ui && pnpm install --frozen-lockfile)       # web app (Node 22, pnpm 11+)

sudo mkdir -p /opt/smartai && sudo cp docker/config.conf /opt/smartai/config.ini
# edit /opt/smartai/config.ini: Casdoor (auth), MongoDB, PostgreSQL, Valkey, origins

./bootstrap.sh                                  # API + workers on http://localhost:5000
(cd ui && pnpm dev)                             # web app on http://localhost:5173
```

Python is managed with **uv** and the web app with **pnpm 11+** — no `pip install`, no
`npm`. Documentation preview: `uv run --group docs mkdocs serve`.

The full walkthrough — infrastructure, Casdoor setup and your first form — is in
[Getting started](docs/getting-started.md).

## Repository layout

| Path | Contents |
|---|---|
| `smartai/` | The API (FastAPI): auth, forms, integration, lakehouse, NLP, orchestration. |
| `ui/` | The web app (React): landing page, workspace, form renderer and builder. |
| `docker/` | Sample config and docker-compose files for local infrastructure. |
| `docs/`, `mkdocs.yml` | Documentation site. |
| `tests/` | API tests (`uv run pytest`). |
| `.github/workflows/` | CI: tests, documentation and web app to GitHub Pages; Docker image. |

## License

See [LICENSE.txt](LICENSE.txt).
