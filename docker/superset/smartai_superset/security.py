"""`CUSTOM_SECURITY_MANAGER = SmartAISecurityManager` (see `superset_config.py`)."""

from __future__ import annotations

import logging
from typing import Any, Optional
from urllib.parse import quote

import requests
from flask import current_app, g, redirect, request
from flask_appbuilder import expose
from flask_appbuilder.security.views import AuthView
from flask_login import login_user, logout_user
from superset.extensions import db
from superset.security import SupersetSecurityManager

logger = logging.getLogger(__name__)

#: Role holding the permissions to edit (owned) dashboards and their charts.
DASHBOARD_EDITOR_ROLE = "smartai_dashboard_editor"
#: Per-dashboard roles granting access to that dashboard's datasets: `smartai_dashboard_<id>`.
DASHBOARD_ROLE_PREFIX = "smartai_dashboard_"
DASHBOARD_EDITOR_PERMISSIONS = [
    ("can_read", "Dashboard"),
    ("can_write", "Dashboard"),
    ("can_read", "Chart"),
    ("can_write", "Chart"),
    ("can_read", "Dataset"),
    ("can_explore", "Superset"),
    ("can_explore_json", "Superset"),
    ("can_csv", "Superset"),
]


def _app_url(fragment: str = "") -> str:
    return current_app.config["SMARTAI_APP_URL"].rstrip("/") + fragment


def _safe_next(path: Optional[str]) -> str:
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/superset/welcome/"
    return path


class SmartAIAuthView(AuthView):
    """No login form: sign-in happens in the SmartAI app."""

    @expose("/login/", methods=["GET", "POST"])
    def login(self) -> Any:
        if g.user is not None and g.user.is_authenticated:
            return redirect(_safe_next(request.args.get("next")))
        # The app signs the user in to Superset with their existing session and
        # comes straight back (BI setup page, `#/bi/setup`).
        target = quote(_safe_next(request.args.get("next")), safe="")
        return redirect(_app_url(f"/#/bi/setup?open=1&next={target}"))

    @expose("/smartai/sso", methods=["GET"])
    def sso(self) -> Any:
        code = request.args.get("code", "")
        ticket = self._redeem(code) if code else None
        if ticket is None:
            return redirect(_app_url("/#/bi/setup?error=sso"))
        user = self.appbuilder.sm.sign_in_from_ticket(ticket)
        if user is None:
            return redirect(_app_url("/#/bi/setup?error=sso"))
        login_user(user, remember=False)
        return redirect(_safe_next(ticket.get("next")))

    @expose("/logout/")
    def logout(self) -> Any:
        logout_user()
        return redirect(_app_url("/"))

    @staticmethod
    def _redeem(code: str) -> Optional[dict[str, Any]]:
        config = current_app.config
        try:
            response = requests.post(
                config["SMARTAI_INTERNAL_URL"].rstrip("/") + "/bi/sso/token",
                json={
                    "client_id": config["SMARTAI_SSO_CLIENT_ID"],
                    "client_secret": config["SMARTAI_SSO_CLIENT_SECRET"],
                    "code": code,
                },
                timeout=config.get("SMARTAI_SSO_TIMEOUT", 10),
            )
        except requests.RequestException as exc:
            logger.warning("SmartAI sign-in: the SmartAI API did not answer: %s", exc)
            return None
        if response.status_code != 200:
            logger.warning("SmartAI sign-in refused (%s): %s", response.status_code, response.text[:200])
            return None
        return response.json()


class SmartAISecurityManager(SupersetSecurityManager):
    # `AUTH_TYPE = AUTH_REMOTE_USER` picks this view; nothing reads REMOTE_USER.
    authremoteuserview = SmartAIAuthView
    # Superset 6 would otherwise put its own (React) login page on /login/.
    register_superset_auth_view = False

    def sync_role_definitions(self) -> None:
        """`superset init`: Superset's roles, plus the one per-dashboard editors get."""
        super().sync_role_definitions()
        role = self.add_role(DASHBOARD_EDITOR_ROLE)
        for permission, view in DASHBOARD_EDITOR_PERMISSIONS:
            pv = self.add_permission_view_menu(permission, view)
            if pv is not None:
                self.add_permission_role(role, pv)
        db.session.commit()

    def sign_in_from_ticket(self, ticket: dict[str, Any]) -> Any:
        """Creates or updates the user exactly as SmartAI says: roles replaced,
        ownership of the dashboards it may edit (and only those) kept in step."""
        from superset.models.dashboard import Dashboard

        roles = [role for role in (self.find_role(name) for name in ticket.get("roles", [])) if role is not None]
        if not roles:
            logger.warning("SmartAI sign-in: none of the roles %s exist in Superset", ticket.get("roles"))
            return None
        username = ticket["username"]
        email = ticket["email"]
        clash = self.find_user(email=email)
        if clash is not None and clash.username != username:
            email = f"{username.replace('/', '.')}@users.smartai.invalid"
        user = self.find_user(username=username)
        previous = {
            int(role.name[len(DASHBOARD_ROLE_PREFIX):])
            for role in (user.roles if user is not None else [])
            if role.name.startswith(DASHBOARD_ROLE_PREFIX) and role.name[len(DASHBOARD_ROLE_PREFIX):].isdigit()
        }
        owned = set(ticket.get("owned_dashboards") or [])
        session = db.session
        dashboards = {
            dashboard.id: dashboard
            for dashboard in session.query(Dashboard).filter(Dashboard.id.in_(owned | previous)).all()
        }
        for dashboard_id in sorted(owned):
            if dashboard_id in dashboards:
                roles.append(self._dashboard_role(dashboards[dashboard_id]))

        if user is None:
            user = self.add_user(
                username=username,
                first_name=ticket.get("first_name") or username,
                last_name=ticket.get("last_name") or "-",
                email=email,
                role=roles,
            )
            if not user:
                logger.warning("SmartAI sign-in: could not create the Superset user %s", username)
                return None
        else:
            user.first_name = ticket.get("first_name") or user.first_name
            user.last_name = ticket.get("last_name") or user.last_name
            user.email = email
            user.roles = roles
            user.active = True
            self.update_user(user)

        for dashboard_id, dashboard in dashboards.items():
            if dashboard_id in owned and user not in dashboard.owners:
                dashboard.owners.append(user)
            elif dashboard_id not in owned and user in dashboard.owners:
                # The grant was withdrawn in Casdoor since the last sign-in.
                dashboard.owners.remove(user)
        session.commit()
        self.update_user_auth_stat(user)
        return user

    def _dashboard_role(self, dashboard: Any) -> Any:
        """`smartai_dashboard_<id>`: access to the datasets of that dashboard's charts."""
        role = self.add_role(f"{DASHBOARD_ROLE_PREFIX}{dashboard.id}")
        for datasource in dashboard.datasources:
            pv = self.add_permission_view_menu("datasource_access", datasource.perm)
            if pv is not None:
                self.add_permission_role(role, pv)
        return role
