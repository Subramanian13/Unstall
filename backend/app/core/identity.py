import json
import os
from dataclasses import dataclass
from functools import lru_cache
from hmac import compare_digest
from uuid import UUID, uuid5, NAMESPACE_URL

from pydantic import BaseModel, ConfigDict, Field, SecretStr

AGENCY_SLUGS = ("meridian-search", "copperbyte-staffing", "shiftbridge-contracts")


def fixture_id(key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"urn:unstall:sandbox:{key}")


@dataclass(frozen=True)
class Principal:
    name: str
    tenant_id: UUID
    scopes: frozenset[str]


class Credential(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    agency: str
    token: SecretStr
    scopes: frozenset[str]


@lru_cache
def credentials() -> tuple[tuple[bytes, Principal], ...]:
    entries = []
    tokens = set()
    principals = set()
    for raw in json.loads(os.environ.get("UNSTALL_CREDENTIALS", "[]")):
        item = Credential.model_validate(raw)
        token = item.token.get_secret_value().encode("ascii")
        identity = (item.agency, item.name)
        if (item.agency not in AGENCY_SLUGS or len(token) < 32 or token in tokens
                or identity in principals or not item.scopes <= {"read", "write", "catalog", "approve"}
                or any(byte < 33 or byte > 126 for byte in token)):
            raise ValueError("Invalid or duplicate sandbox credential configuration")
        tokens.add(token)
        principals.add(identity)
        entries.append((token, Principal(item.name, fixture_id(item.agency), item.scopes)))
    return tuple(entries)


def authenticate(authorization: str | None) -> Principal | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.isascii():
        return None
    supplied = token.encode("ascii")
    principal = None
    for expected, identity in credentials():
        if compare_digest(supplied, expected):
            principal = identity
    return principal


def investigation_reader(tenant_id: UUID) -> str:
    for token, identity in credentials():
        if (identity.tenant_id == tenant_id and identity.name == "reader"
                and "read" in identity.scopes and "write" not in identity.scopes):
            return token.decode("ascii")
    raise LookupError("A read-only sandbox credential is unavailable")


def execution_credential(tenant_id: UUID) -> str:
    for token, identity in credentials():
        if identity.tenant_id == tenant_id and identity.name == "execution-worker" and identity.scopes == {"read", "write"}:
            return token.decode("ascii")
    raise LookupError("Dedicated execution credential unavailable")


def active_operator(tenant_id: UUID, name: str) -> bool:
    return any(identity.tenant_id == tenant_id and identity.name == name and {"read", "write"} <= identity.scopes
               for _, identity in credentials())
