from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.core.identity import Principal, authenticate, fixture_id

bearer = HTTPBearer(auto_error=False)


def get_principal(
    credential: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    principal = authenticate(f"Bearer {credential.credentials}" if credential else None)
    if principal is None or principal.name == "execution-worker":
        raise HTTPException(401, "Bearer credential required", headers={"WWW-Authenticate": "Bearer"})
    return principal


Authenticated = Annotated[Principal, Depends(get_principal)]


def require_scope(principal: Principal, scope: str):
    if scope not in principal.scopes:
        raise HTTPException(403, f"{scope.capitalize()} scope required")


def tenant_for_path(agency_slug: str, principal: Principal):
    require_scope(principal, "read")
    if fixture_id(agency_slug) != principal.tenant_id:
        raise HTTPException(404, "Agency not found")


