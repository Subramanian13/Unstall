import json
import secrets
from pathlib import Path

from backend.app.core.identity import AGENCY_SLUGS


def main():
    entries = []
    for agency in AGENCY_SLUGS:
        for name, scopes in (("reader", ["read"]), ("operator", ["read", "write"]),
                             ("execution-worker", ["read", "write"])):
            if agency == AGENCY_SLUGS[0] and name == "reader":
                scopes.append("catalog")
            entries.append({
                "agency": agency, "name": name, "scopes": scopes, "token": secrets.token_urlsafe(36),
            })
    with open(Path(".env"), "x", opener=_private_open) as output:
        output.write(f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n")
        output.write(f"UNSTALL_CREDENTIALS='{json.dumps(entries, separators=(',', ':'))}'\n")
    print("Created .env with local service credentials.")


def _private_open(path, flags):
    import os
    return os.open(path, flags, 0o600)


if __name__ == "__main__":
    main()
