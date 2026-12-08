"""Provision the dedicated local MCP write identities."""
import argparse
from pathlib import Path

from backend.app.core.identity import AGENCY_SLUGS
from scripts.recovery_approver import provision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rotate", action="store_true")
    args = parser.parse_args()
    for agency in AGENCY_SLUGS:
        provision(Path(".env"), agency, "execution-worker", args.rotate, scopes=("read", "write"), ensure=True)
    print("Configured the three sandbox execution identities in .env.")


if __name__ == "__main__":
    main()
