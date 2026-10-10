"""Single sign-on from the SmartAI app into Apache Superset.

SmartAI is the identity provider: a signed-in user asks the SmartAI API for a
one-time link (`POST /bi/sso`); Superset's `/smartai/sso?code=…` redeems the code
server to server (`POST {SMARTAI_INTERNAL_URL}/bi/sso/token`, with the SSO client
credentials) and receives who the user is, their Superset roles and the
dashboards they may edit — all decided by SmartAI from Casdoor. Superset never
shows a login form: `/login/` sends the browser back to the app, which signs the
user in to Superset with their existing session.
"""

from smartai_superset.security import SmartAISecurityManager

__all__ = ["SmartAISecurityManager"]
