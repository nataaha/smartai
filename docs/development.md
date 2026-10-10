# Development

## Everyday commands

```bash
uv sync --frozen                         # API dependencies (+ --extra server for every route)
uv run pytest                            # all API tests
uv run pytest tests/test_forms_router.py # one file
uv run pytest tests/test_forms_router.py::test_a_form_goes_from_draft_to_approved

cd ui
pnpm install         # dependencies (pnpm 11+; npm and yarn are refused)
pnpm dev             # web app on :5173, API proxied to :5000
pnpm test            # vitest
pnpm typecheck       # tsc
pnpm build           # production build into ui/dist
cd ..

uv run --group docs mkdocs serve   # this documentation, live-reloading on :8000
```

To work on the web app without signing in, start the dev server with a token:
`VITE_API_TOKEN=<a valid access token> pnpm dev`.

## Conventions

- **Pydantic v2 everywhere.** Request/response bodies, config sections, records passed
  between functions and workflow inputs are `BaseModel`s (or `pydantic-settings`); validate
  input with `model_validate`, serialise with `model_dump`. No dataclasses or untyped dicts
  for structured data.
- **Optional extras stay optional.** Code that needs an extra imports it lazily through
  `smartai.utils.optional.require`, and its routes answer 503 naming the extra. Never import
  an optional library at module level in anything reachable from `smartai.app`.
- **One folder per feature** under `smartai/server/`: `router.py`, `schemas.py`,
  `models.py`, `service.py`, `dependencies.py`, `utils.py`.
- **No linter is configured**: match the surrounding code.

## Working on forms

- The form expression language exists twice — `smartai/server/forms/expressions.py` and
  `ui/src/forms/expressions.ts` — and both run `spec/expression_cases.json`. Change both, and
  add a case there. The same pairing holds for the rule pass (`utils.py` ↔ `rules.ts` /
  `validation.ts`).
- The definition models must not produce a recursive JSON Schema: `fastapi-mcp` inlines
  every `$ref` of the OpenAPI document (see `NestedAuthorizations` in `schemas.py`).
- New columns on existing tables go in `_ADDED_COLUMNS` in `smartai/server/forms/models.py`;
  `create_all` never alters a table.
- Router tests (`tests/test_forms_*.py`) run on SQLite with fakes for S3 and Kafka; users are
  picked per request with the `X-User` header from `tests/forms_helpers.py`.
- The builder's pure logic (`ui/src/app/designer/model.ts`) is unit-tested in
  `model.test.ts`; keep new editing operations there, not in components.

## Working on the web app

| Need | Where |
|---|---|
| A new page in the workspace | Add a route in `ui/src/app/router.ts`, render it in `WorkspacePage` (`App.tsx`), link it from `workspace/Shell.tsx`. |
| A new field component | `registerComponent(name, Component)` from `ui/src/forms/registry.tsx`; use it in a definition as `"component": "<name>"`. |
| A new API call | `ui/src/forms/api.ts` (client) and `queries.ts` (TanStack Query hook). |

Note that `.gitignore` ignores `*.ts` and `lib/` globally; `ui/**/*.ts` is re-included —
do not name a folder `lib`.

## Documentation

Pages live in `docs/`, navigation in `mkdocs.yml`. Diagrams are Mermaid code blocks. CI
builds with `--strict`, so broken links fail the build — run
`uv run --group docs mkdocs build --strict` before pushing.

## Tooling

- **Python: uv only.** Dependencies live in `pyproject.toml` and `uv.lock`; add them with
  `uv add <pkg>` (`--optional <extra>` for a feature extra, `--group dev|docs` for tooling)
  and run everything through `uv run`. Don't use `pip install` or a hand-made virtualenv,
  and don't add `requirements*.txt` files.
- **JavaScript: pnpm 11+ only.** `ui/package.json` pins the version (`packageManager`);
  `corepack enable` provides it. `ui/pnpm-lock.yaml` is the lockfile — install with
  `pnpm install --frozen-lockfile` in CI and Docker, and never commit a `package-lock.json`.
  A `preinstall` guard stops `npm install` and `yarn`.
