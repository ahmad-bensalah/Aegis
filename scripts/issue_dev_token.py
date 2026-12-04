"""Print a local development token (AEGIS_AUTH__MODE=local only).

    python scripts/issue_dev_token.py --user alice --tenant corvane --role contributor
    export TOKEN=$(python scripts/issue_dev_token.py --user root --tenant corvane --role admin)

The token is signed with AEGIS_AUTH__LOCAL_JWT_SECRET from the environment or .env.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.security.authentication import LocalJWTAuthenticator


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--user", required=True)
    p.add_argument("--tenant", required=True)
    p.add_argument("--role", action="append", choices=["viewer", "contributor", "admin"], default=None)
    p.add_argument("--group", action="append", default=[])
    p.add_argument("--ttl-minutes", type=int, default=None)
    a = p.parse_args()
    settings = get_settings()
    if settings.auth.mode != "local":
        sys.exit("dev tokens only work with AEGIS_AUTH__MODE=local")
    auth = LocalJWTAuthenticator(settings.auth)
    ttl = a.ttl_minutes * 60 if a.ttl_minutes else None
    print(
        auth.issue(
            user_id=a.user, tenant_id=a.tenant, roles=a.role or ["viewer"], groups=a.group, ttl_seconds=ttl
        )
    )


if __name__ == "__main__":
    main()
