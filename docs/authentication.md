# Authentication & Casdoor

[Casdoor](https://casdoor.org) is the single source of truth for **who someone is** and
**what they may do**: users, organisations, roles, groups and permissions are all managed
there. SmartAI never stores them; it reads them from the signed-in user's token on every
request.

## Concepts

| Casdoor | In SmartAI |
|---|---|
| **Organisation** (a user's `owner`) | Scopes forms and submissions: users see their organisation's forms (and shared ones), reviewers see their organisation's submissions. |
| **Roles** | Grant access in forms (fill in, review, approve) and the app roles below. |
| **Groups** | Grant access in forms, like roles (e.g. `district-managers`). Written `org/name` by Casdoor; forms can use either spelling. |
| **Permissions** | Actions on resources, keyed `org:app:resource[:sub]:action` (e.g. `moh:smartai:lab-request:approve`), managed in [Users & access](user-management.md); older grants by name (`forms:design`, `admin:sessions:revoke`) still work. |
| **isAdmin** | Administrator of the user's organisation. |
| Organisation **`built-in`** | Its administrators manage **every** organisation's forms. |

### Roles SmartAI knows

| Role | Meaning |
|---|---|
| `enumerator` | Field data capture (mobile). |
| `supervisor` | Reviews the team's records; the review step in the built-in workflow patterns. |
| `admin` | Administrator; designs forms and is allowed every workflow step. |
| `form-designer` | Designs and publishes forms for their organisation (also `form_designer`, `designer`). |
| `workflow-admin` | Every `workflow:` permission: manages and runs [connections](connections.md) (HTTP and DHIS2) (also `workflow_admin`). |

[Connections](connections.md#who-can-do-what) are gated by the permissions
`workflow:view`, `workflow:create`, `workflow:update`, `workflow:delete`, `workflow:run`
(or `workflow:*`).

Any other role or group you create can be used in a form's access settings. Manage
users, groups, roles and permissions in the web app under
[Users & access](user-management.md).

## Setting up Casdoor

1. **Organisation** — create one per organisation using SmartAI (e.g. `moh`, `ngo-x`).
2. **Application** — create one application for SmartAI and note its **Client ID** and
   **Client secret**.
    - **Redirect URLs**: every address the web app is served from, e.g.
      `http://localhost:5173/`, `https://api.example.org/ui/`,
      `https://<owner>.github.io/smartai/app/`.
    - **Grant types**: `authorization_code` (single sign-on), `password` (username and
      password sign-in, mobile), `refresh_token`.
    - **Cert**: the application's signing cert. Save its public certificate as
      `/opt/smartai/cert_public.pem` (`auth.certificate`).
3. **Roles** — in each organisation create `enumerator`, `supervisor`, `admin` and
   `form-designer` as needed, plus any roles your forms will refer to.
4. **Groups** — create the groups your forms will refer to.
5. **Permissions** — optionally create `forms:design` (designing forms) and
   `admin:sessions:revoke` (signing other users out remotely).
6. **Users** — assign each user to an organisation, roles and groups. Users who sign in with
   a password also need a verified email and an **area** (`properties.area`, configurable as
   `auth.mobile.area_field`) unless they are administrators.

Then configure the API (`auth:` in the [config file](configuration.md#auth)):

```yaml
auth:
  server: "https://casdoor.example.org"
  client_id: "…"
  client_secret: "…"
  org_name: "moh"                 # default organisation
  application_name: "smartai"
  certificate: "/opt/smartai/cert_public.pem"
  mobile:
    role_map: {}                  # Casdoor role name -> enumerator / supervisor / admin
    redirect_uris: ["mobile://auth"]
    verify_email_url: "https://api.example.org/auth/verify-email"
```

…and allow the web app's origin in CORS (`origins:`).

## How sign-in works

=== "Single sign-on (web)"

    ```mermaid
    sequenceDiagram
      participant B as Browser (web app)
      participant A as SmartAI API
      participant C as Casdoor
      B->>A: GET /auth/login?redirect_uri=<app>&state=<random>
      A-->>B: 302 to Casdoor
      B->>C: sign in
      C-->>B: back to <app>?code=…&state=…
      B->>A: POST /auth/callback {code, state}
      A->>C: exchange code
      A-->>B: Casdoor token + claims
      B->>A: API calls with Authorization: Bearer <token>
    ```

    The web app checks the returned `state` against the one it generated, keeps the token in
    the browser, and refreshes it before it expires (`POST /auth/refresh`).

=== "Username and password (web and mobile)"

    `POST /auth/login/password {username, password}`: Casdoor checks the credentials and the
    API issues its own short-lived token (refreshed with `POST /auth/refresh`, revoked with
    `POST /auth/sessions/revoke`). Accounts without a verified email, an app role or an area
    get **403 `account_pending`**.

=== "PKCE (mobile SSO)"

    The mobile app runs Casdoor's authorize request with PKCE and sends
    `POST /auth/callback {code, code_verifier, redirect_uri}`; it receives the API's own
    token, like the password sign-in.

Both kinds of token are accepted everywhere (`Authorization: Bearer …`).

!!! warning "Roles in password tokens"
    Tokens from the password sign-in carry only the **app roles** (`enumerator`,
    `supervisor`, `admin`, mapped with `auth.mobile.role_map`) plus the user's groups,
    organisation and permissions matching `area:action` names. A `form-designer` *role*
    therefore only takes effect with single sign-on — to let a password user design forms,
    grant the **`forms:design` permission** instead.

## The directory endpoint

`GET /auth/directory` (designers and administrators) returns the roles and groups of the
caller's organisation, which the form builder offers in its pickers:

```json
{
  "organization": "moh",
  "roles": [{"name": "supervisor", "displayName": "Supervisor"}],
  "groups": [{"name": "district-managers", "displayName": "District managers"}],
  "appRoles": ["enumerator", "supervisor", "admin"],
  "available": true
}
```

`available: false` means Casdoor could not be reached; the builder then accepts typed names.

## Other `/auth` endpoints

| Endpoint | Purpose |
|---|---|
| `POST /auth/register` | Create a pending account; a verification email is sent. |
| `GET /auth/verify-email?token=` | Confirm an email address. |
| `GET /auth/forgot` | URL of Casdoor's password-reset page. |
| `POST /auth/logout` | End the Casdoor web session. |
| `POST /auth/sessions/revoke` | Sign this device out (password/mobile tokens). |
| `POST /auth/admin/users/{sub}/sessions/revoke` | Sign a user out everywhere (`admin:sessions:revoke`). |
| `GET /auth/.well-known/jwks.json` | Public keys that verify the API's own tokens. |
| `/auth/admin/…`, `GET /auth/me/access` | User management: see [Users & access](user-management.md#api). |
