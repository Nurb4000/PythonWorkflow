#!/usr/bin/env python3
"""N13: secret rotation helper.

Usage:
    python scripts/rotate_secrets.py --status      Show backend and per-key state
    python scripts/rotate_secrets.py --reencrypt   Re-encrypt secrets with SECRET_KEY

Rotating SECRET_KEY:
  1. Set SECRET_KEY to the new value and SECRET_KEY_PREVIOUS to the old value
     (comma-separated if you rotated more than once).
  2. Restart the backend.
  3. Run: python scripts/rotate_secrets.py --reencrypt
  4. Remove the old key from SECRET_KEY_PREVIOUS and restart again.

No secret values are printed. Unreadable tokens are reported under "failed" and
left unchanged.
"""
import argparse
import asyncio
import json
import sys

# Add backend to path (dev checkout layout); inside the image PYTHONPATH=/app.
sys.path.insert(0, "backend")

from app.core.database import async_session_factory  # noqa: E402
from app.services.secret_rotation_service import (  # noqa: E402
    get_secrets_status,
    reencrypt_stored_secrets,
)


async def _run(reencrypt: bool) -> dict:
    async with async_session_factory() as db:
        if reencrypt:
            return await reencrypt_stored_secrets(db)
        return await get_secrets_status(db)


def main() -> int:
    parser = argparse.ArgumentParser(description="PythonWorkflow secret rotation helper")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true",
                       help="Show secret backend and per-key encryption state")
    group.add_argument("--reencrypt", action="store_true",
                       help="Re-encrypt stored secrets with the current SECRET_KEY")
    args = parser.parse_args()

    result = asyncio.run(_run(reencrypt=args.reencrypt))
    print(json.dumps(result, indent=2))
    if args.reencrypt and result.get("failed"):
        print("Some secrets could not be decrypted; check SECRET_KEY_PREVIOUS.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
