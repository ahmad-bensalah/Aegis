"""Load the synthetic demo documents into a running Aegis API, through the API.

    python scripts/seed_demo.py                       # http://127.0.0.1:8000
    python scripts/seed_demo.py --api http://localhost:8000

Uses the dev-token endpoint, so the API must run with AEGIS_AUTH__MODE=local and
AEGIS_AUTH__ENABLE_DEV_TOKEN_ENDPOINT=true. Documents already present are skipped (409).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def token(client: httpx.Client, user: str, info: dict) -> str:
    roles = (
        sorted(set(info.get("roles", ["viewer"])) | {"contributor"})
        if "admin" not in info.get("roles", [])
        else ["admin"]
    )
    r = client.post(
        "/api/v1/auth/dev-token",
        json={"user_id": user, "tenant_id": info["tenant"], "roles": roles, "groups": info.get("groups", [])},
    )
    if r.status_code == 404:
        sys.exit(
            "The dev-token endpoint is disabled. Set AEGIS_AUTH__ENABLE_DEV_TOKEN_ENDPOINT=true (local mode only)."
        )
    r.raise_for_status()
    return r.json()["access_token"]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://127.0.0.1:8000")
    p.add_argument("--dataset", default=str(ROOT / "data" / "eval"))
    a = p.parse_args()
    root = Path(a.dataset)
    ds = json.loads((root / "dataset.json").read_text(encoding="utf-8"))
    with httpx.Client(base_url=a.api, timeout=120) as client:
        tokens = {u: token(client, u, info) for u, info in ds["users"].items()}
        for d in ds["documents"]:
            data = (root / "documents" / d["file"]).read_bytes()
            r = client.post(
                "/api/v1/documents/upload",
                headers={"Authorization": f"Bearer {tokens[d['owner']]}"},
                files={"file": (d["file"], data)},
                data={
                    "visibility": d.get("visibility", "tenant"),
                    "allowed_groups": ",".join(d.get("allowed_groups", [])),
                    "tags": ",".join(d.get("tags", [])),
                },
            )
            if r.status_code == 409:
                print(f"skip   {d['tenant']:8} {d['file']} (already there)")
            elif r.is_success:
                body = r.json()
                flag = "  [flagged: instruction-like text]" if body["injection_flagged"] else ""
                print(f"added  {d['tenant']:8} {d['file']} ({body['chunk_count']} chunks){flag}")
            else:
                print(f"FAILED {d['file']}: HTTP {r.status_code} {r.text[:200]}")
    print("\nDemo users (sign in from the UI with a development token):")
    for u, info in ds["users"].items():
        print(
            f"  {u:12} tenant={info['tenant']:8} roles={','.join(info['roles'])} groups={','.join(info.get('groups', []))}"
        )


if __name__ == "__main__":
    main()
