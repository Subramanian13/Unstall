"""Provision a dedicated local approver without displaying its token."""
import argparse
import json
import os
import re
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

from backend.app.core.identity import AGENCY_SLUGS


def provision(path: Path, agency: str, name: str, rotate: bool, scopes=("read", "approve"), *, ensure=False):
    data = path.read_text()
    line = re.compile(r"^UNSTALL_CREDENTIALS='(.*)'$", re.MULTILINE)
    matches = list(line.finditer(data))
    if len(matches) != 1:
        raise ValueError("Expected one UNSTALL_CREDENTIALS entry from scripts.init_env")
    entries = json.loads(matches[0][1])
    existing = next((item for item in entries if item["agency"] == agency and item["name"] == name), None)
    if existing and ensure and not rotate and set(existing["scopes"]) == set(scopes):
        return
    if existing and (not rotate or set(existing["scopes"]) != set(scopes)):
        raise ValueError("Identity already exists or has different scopes.")
    token = secrets.token_urlsafe(36)
    if existing:
        existing["token"] = token
    else:
        entries.append({"agency": agency, "name": name, "scopes": list(scopes), "token": token})
    replacement = "UNSTALL_CREDENTIALS='" + json.dumps(entries, separators=(",", ":")) + "'"
    revised = data[:matches[0].start()] + replacement + data[matches[0].end():]
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as temp:
        temp.write(revised)
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temp.name, path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("agency", choices=AGENCY_SLUGS)
    parser.add_argument("--name", default="recovery-approver")
    parser.add_argument("--rotate", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9-]{3,50}", args.name) or args.name in {"reader", "operator"}:
        parser.error("Use a dedicated lowercase approver name")
    provision(Path(".env"), args.agency, args.name, args.rotate)
    print(f"Stored dedicated approver {args.name} for {args.agency} in the local .env")


if __name__ == "__main__":
    main()
