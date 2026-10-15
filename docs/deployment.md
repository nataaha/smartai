# Deployment

## The Docker image

The `Dockerfile` builds the web app in a Node stage (pnpm via corepack), then a Python 3.13 image with the
code, the web app build at `/app/ui/dist` (served at `/ui/`), and the sample config at
`/opt/smartai/config.ini`. Dependencies are synced by `bootstrap.sh` when the container
starts, so the image stays small and a mounted cache makes restarts fast.

```bash
docker build -t smartai .
docker run -d --name smartai -p 5000:5000 \
  -v /srv/smartai/config.ini:/opt/smartai/config.ini:ro \
  -v /srv/smartai/cert_public.pem:/opt/smartai/cert_public.pem:ro \
  -v smartai-uv-cache:/pip-cache \
  -e SMARTAI_EXTRAS=server \
  smartai
```

| Mount / variable | Purpose |
|---|---|
| `/opt/smartai/config.ini` | **Your** configuration — replaces the sample. |
| `/opt/smartai/cert_public.pem` | Casdoor application certificate (`auth.certificate`). |
| `/pip-cache` | Optional volume; `bootstrap.sh` points the uv cache at it. |
| `SMARTAI_EXTRAS` | Extras to install (default `server`). |

Probes: `GET /health` and `GET /ready`. Neither fails on MongoDB, which is optional; both report it as `mongodb: up | down | off`.

CI publishes the image to Docker Hub on every push to `master` and `dev` — see
[CI/CD](ci-cd.md).

## Infrastructure

`docker/` has compose files for local or single-host setups:

| File | Starts |
|---|---|
| `docker-compose.yml` | Valkey/Redis stack on 6379 |
| `docker-compose-kafka.yaml` | Kafka: 3 controllers, 3 brokers (29092, 39092, 49092) |
| `docker-compose-temporal.yaml` | Temporal server (7233) with PostgreSQL, and its UI (8233) |
| `docker-compose-gravitino.yaml` | Gravitino Iceberg REST catalog |
| `kafka-deployment.yaml` | Kafka on Kubernetes |

Provide PostgreSQL, S3 and ClickHouse (and MongoDB if you use its modules) as managed services or containers, and point
the [config file](configuration.md) at them.

## Behind a reverse proxy

Terminate TLS at the proxy and forward to port 5000. If the proxy sets `X-Forwarded-For`,
set `auth.mobile.trust_forwarded_for: true` so sign-in throttling sees real client addresses.
Allow request bodies large enough for photo uploads (`max_image_bytes`).

## Hosting the web app

The web app is static and uses hash routing, so it can live anywhere:

| Option | How | Notes |
|---|---|---|
| **Served by the API** | Nothing to do: `https://api.example.org/ui/` (the API root `/` redirects there) | Same origin; no CORS or `VITE_API_URL` needed. |
| **GitHub Pages** | The [Pages workflow](ci-cd.md) publishes it at `https://<owner>.github.io/smartai/app/` | Set the `SMARTAI_API_URL` repository variable. |
| **Any static host / CDN** | `cd ui && pnpm install --frozen-lockfile && VITE_API_URL=https://api.example.org pnpm build`, upload `ui/dist/` | |

For any host other than the API itself:

1. Build with `VITE_API_URL` set to the public API address.
2. Add the host's origin (e.g. `https://<owner>.github.io`) to `origins:` in the config.
3. Add the app's full URL (e.g. `https://<owner>.github.io/smartai/app/`) to the Casdoor
   application's **Redirect URLs**.
