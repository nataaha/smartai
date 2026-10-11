"""Superset's REST API, as the service account of `superset:`.

Signs in with `/api/v1/security/login`, keeps the access token and a CSRF token
(guest tokens and embedding are POSTs Superset protects with both) and signs in
again once when a token is refused. The CSRF token is bound to Superset's session
cookie, which is sent explicitly: a cookie jar drops it whenever its policy says
so (a `Secure` cookie over the plain-HTTP `internal_url`, a domain set for the
browser's host), and Superset then answers "The CSRF session token is missing". One client per configuration, connected on
first use, so the API boots while Superset is down.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

import httpx

from smartai.core.settings import SupersetSettings
from smartai.server.bi.exceptions import SupersetRequestError, SupersetUnavailableError
from smartai.server.bi.schemas import SupersetDashboard

_PAGE_SIZE = 100


class SupersetClient:
    def __init__(self, settings: SupersetSettings, transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.settings = settings
        self._transport = transport
        self._http: Optional[httpx.AsyncClient] = None
        self._token: Optional[str] = None
        self._csrf: Optional[str] = None
        self._cookies: dict[str, str] = {}
        self._lock = asyncio.Lock()

    @property
    def http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                base_url=self.settings.api_url,
                timeout=self.settings.timeout,
                transport=self._transport,
                headers={"Referer": self.settings.api_url},
            )
        return self._http

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise SupersetUnavailableError(f"Superset did not answer: {exc}") from exc

    def _keep_cookies(self, response: httpx.Response) -> None:
        self._cookies.update({name: value for name, value in response.cookies.items()})

    async def _login(self) -> None:
        self._cookies = {}
        self.http.cookies.clear()
        response = await self._send(
            "POST",
            "/api/v1/security/login",
            json={
                "username": self.settings.username,
                "password": self.settings.password,
                "provider": self.settings.provider,
                "refresh": False,
            },
        )
        if response.status_code >= 500:
            raise SupersetUnavailableError(f"Superset answered {response.status_code} to the sign-in.")
        if response.status_code != 200:
            raise SupersetRequestError("Superset refused the service account (superset.username / password).")
        self._token = response.json()["access_token"]
        self._keep_cookies(response)
        csrf = await self._send("GET", "/api/v1/security/csrf_token/", headers=self._auth())
        self._keep_cookies(csrf)
        self._csrf = csrf.json().get("result") if csrf.status_code == 200 else None

    def _auth(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}"}
        if self._csrf:
            headers["X-CSRFToken"] = self._csrf
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in self._cookies.items())
        return headers

    async def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        for attempt in range(2):
            async with self._lock:
                if self._token is None:
                    await self._login()
                headers = self._auth()
            response = await self._send(method, path, headers=headers, **kwargs)
            self._keep_cookies(response)
            if response.status_code in (401, 422) and attempt == 0:
                # Expired access token (401) or CSRF token (400/422 on POSTs): sign in again.
                self._token = None
                continue
            if response.status_code == 400 and "csrf" in response.text.lower() and attempt == 0:
                self._token = None
                continue
            if response.status_code >= 500:
                raise SupersetUnavailableError(f"Superset answered {response.status_code} to {method} {path}.")
            if response.status_code >= 400:
                raise SupersetRequestError(
                    f"Superset refused {method} {path} ({response.status_code}): {response.text[:300]}"
                )
            return response.json()
        raise SupersetRequestError(f"Superset refused {method} {path} after signing in again.")

    async def list_dashboards(self) -> list[SupersetDashboard]:
        dashboards: list[SupersetDashboard] = []
        page = 0
        while True:
            body = await self._call(
                "GET", "/api/v1/dashboard/", params={"q": f"(page:{page},page_size:{_PAGE_SIZE})"}
            )
            rows = body.get("result") or []
            dashboards.extend(SupersetDashboard.model_validate(row) for row in rows)
            if len(rows) < _PAGE_SIZE:
                return dashboards
            page += 1

    async def enable_embedding(self, dashboard_id: int, allowed_domains: list[str]) -> str:
        """Turns embedding on for a dashboard (or keeps it on); returns its embedded UUID."""
        body = await self._call(
            "POST", f"/api/v1/dashboard/{dashboard_id}/embedded", json={"allowed_domains": allowed_domains}
        )
        return str(body["result"]["uuid"])

    async def guest_token(
        self, user: dict[str, str], embedded_ids: list[str], rls: list[dict[str, str]]
    ) -> str:
        body = await self._call(
            "POST",
            "/api/v1/security/guest_token/",
            json={
                "user": user,
                "resources": [{"type": "dashboard", "id": embedded_id} for embedded_id in embedded_ids],
                "rls": rls,
            },
        )
        return str(body["token"])


_clients: dict[tuple[str, str], SupersetClient] = {}


def get_superset_client(settings: SupersetSettings) -> SupersetClient:
    key = (settings.api_url, settings.username)
    client = _clients.get(key)
    if client is None or client.settings != settings:
        client = _clients[key] = SupersetClient(settings)
    return client
