# CI/CD & GitHub Pages

Three GitHub Actions workflows live in `.github/workflows/`.

| Workflow | Runs on | Does |
|---|---|---|
| **Docs & Pages** (`pages.yaml`) | Push to `master`, pull requests to `master`/`dev`, manual | Tests the API and the web app, builds this documentation and the web app, and publishes both to GitHub Pages (on `master` only). |
| **Create Docker Image** (`docker.yaml`) | Push to `master`, `dev` | Builds the image and pushes it to Docker Hub, tagged `latest` and the `pyproject.toml` version (default branch), the branch name and the short SHA. |
| **Superset Image** (`superset.yaml`) | Push to `master`/`dev` or pull requests touching `docker/superset/`, manual | Builds the Superset image (`docker/superset/`), smoke-tests it and pushes it to Docker Hub as `<DOCKERHUB_USERNAME>/smartai-superset` (not on pull requests). |

## Docs & Pages

```mermaid
flowchart LR
  A["test-api<br/>uv · pytest"] --> C["build<br/>uv · mkdocs + pnpm · vite"]
  B["test-ui<br/>pnpm · tsc + vitest"] --> C
  C -- "master only" --> D["deploy<br/>GitHub Pages"]
```

What gets published:

| URL | Content |
|---|---|
| `https://<owner>.github.io/<repo>/` | This documentation. |
| `https://<owner>.github.io/<repo>/app/` | The web app: landing page, sign-in, workspace and form builder. |

Pull requests run the same tests and build, so a broken page or a failing test shows up
before merging; nothing is deployed from a pull request.

### One-time setup

1. **Enable Pages**: repository **Settings → Pages → Build and deployment → Source:
   GitHub Actions**.
2. **Point the hosted app at your API**: **Settings → Secrets and variables → Actions →
   Variables → New repository variable** `SMARTAI_API_URL` = `https://api.example.org`.
   Without it the landing page works but signing in cannot.
3. **Allow the Pages origin on the API**: add `https://<owner>.github.io` to `origins:` in
   the API's [config file](configuration.md).
4. **Allow the redirect in Casdoor**: add `https://<owner>.github.io/<repo>/app/` to the
   application's **Redirect URLs**.
5. Push to `master` (or run the workflow from the **Actions** tab). The deploy job prints
   the site URL.

!!! note
    GitHub Pages on a **private** repository needs a paid GitHub plan. The same artifact can
    be published elsewhere instead: replace the `deploy` job with your host's action
    (Netlify, Cloudflare Pages, an S3 bucket…) and upload `_site/`.

### Running the same steps locally

```bash
# Documentation, with live reload on http://127.0.0.1:8000
uv run --group docs mkdocs serve

# The site exactly as CI builds it
uv run --frozen --only-group docs mkdocs build --strict --site-dir _site
(cd ui && pnpm install --frozen-lockfile && VITE_API_URL=https://api.example.org pnpm build)
cp -r ui/dist _site/app
uv run python -m http.server -d _site 8080
```

## Docker image

`docker.yaml` needs two repository **secrets**: `DOCKERHUB_USERNAME` and
`DOCKERHUB_TOKEN`. The image is pushed as `<DOCKERHUB_USERNAME>/<repo>`. To release a new
version, bump `version` in `pyproject.toml` and merge to `master`.

## Superset image

`superset.yaml` builds `docker/superset/Containerfile` (Apache Superset with the
`smartai_superset` sign-on module and the ClickHouse/PostgreSQL drivers, see
[Dashboards & Superset](superset.md)) so that `docker/docker-compose-superset.yaml` can pull it.

1. It builds an amd64 image and smoke-tests it: `superset db upgrade` and `superset init` on
   SQLite, then checks that `/login/` and `/smartai/sso` belong to the SmartAI view and that
   the `smartai_dashboard_editor` role exists.
2. Except on pull requests, it builds for `linux/amd64` and `linux/arm64` and pushes to
   Docker Hub as `<DOCKERHUB_USERNAME>/smartai-superset`, with the same `DOCKERHUB_USERNAME` /
   `DOCKERHUB_TOKEN` secrets as `docker.yaml`. Tags:
   the Superset version from the Containerfile's `FROM` line (e.g. `6.1.0`) and `latest` on
   the default branch, plus the branch name and the short SHA.

To move to a new Superset release, change the `FROM` tag in the Containerfile and the
default `SUPERSET_IMAGE` tag in the compose file (whose default account, `nataaha`, must be
the `DOCKERHUB_USERNAME`). The first push creates the Docker Hub repository; if your account
makes new repositories private, run `podman login docker.io` before `podman-compose up`.

## Tests outside CI

The CI test job runs every suite that works without a config file or running services —
databases, Kafka, S3 and Casdoor are replaced by SQLite and fakes. Four files are left out:
`tests/test_app.py` and `tests/test_pop.py` load the whole application (they need
`/opt/smartai/config.ini`), `tests/test_auth_live.py` signs in to a real Casdoor, and
`tests/test_api.py` does not parse yet. Run them with `uv run pytest` on a configured
machine.
