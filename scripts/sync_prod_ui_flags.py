#!/usr/bin/env python3
"""Read-only sync/check of non-secret UI & feature flags against prod-01.boostudy.ru."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "config" / "prod_feature_flags.json"

SECRET_KEY_RE = re.compile(
    r"(SECRET|KEY|TOKEN|PASS|DATABASE|REDIS|SMTP|S3|DSN|CREDENTIAL|WEBHOOK|AUTH|PRIVATE|RELAY|TELEGRAM|DAILY|COOKIE|EMAIL|URL|HOST|PORT|ADDR|BOT)",
    re.I,
)
ALLOW_PREFIXES = (
    "BOOSTUDY_",
    "FEATURE_",
    "ENABLE_",
    "UI_",
    "USE_",
    "ORISTERA_",
    "TIMESPACE_",
    "POCKET_",
    "LIVEKIT_MODE",
    "LIVEKIT_PILOT_USER_IDS",
    "MAINTENANCE_",
    "DISABLE_BACKGROUND_WORKERS",
    "AUTO_DB_SCHEMA_SYNC",
    "DEMO_SITE",
    "SHOW_",
    "ALLOW_",
)

# Flags enforced implicitly in prod/sandbox by ENVIRONMENT != local
IMPLICIT_PROD_LOCK_FLAGS = {
    "ORISTERA_NEXT_SWITCH_ENABLED": "0",
}

REMOTE_READ_SCRIPT = r"""
import json, subprocess
out = {}
for name in ["boostudy_web_green", "boostudy_sandbox_web"]:
    raw = subprocess.check_output(["docker", "inspect", name], text=True)
    info = json.loads(raw)[0]
    out[name] = info["Config"]["Env"]
print(json.dumps(out))
"""


def filter_safe_flags(env_lines: list[str]) -> dict[str, str]:
    flags: dict[str, str] = {}
    for line in env_lines:
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if SECRET_KEY_RE.search(k):
            continue
        if k.startswith(ALLOW_PREFIXES):
            flags[k] = v
    return dict(sorted(flags.items()))


def fetch_remote_envs(ssh_alias: str) -> dict[str, list[str]]:
    cmd = ["ssh", "-o", "BatchMode=yes", ssh_alias, "sudo -n python3 -"]
    raw = subprocess.check_output(cmd, input=REMOTE_READ_SCRIPT, text=True)
    return json.loads(raw)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check or sync config/prod_feature_flags.json from prod.")
    parser.add_argument("--ssh-alias", default="boostudy-admin")
    parser.add_argument("--check", action="store_true", help="Exit non-zero if local manifest drifts from prod/sandbox.")
    parser.add_argument("--write", action="store_true", help="Update config/prod_feature_flags.json from prod.")
    args = parser.parse_args()

    if not args.check and not args.write:
        args.check = True

    remote = fetch_remote_envs(args.ssh_alias)
    prod_flags = filter_safe_flags(remote.get("boostudy_web_green", []))
    prod_flags.update(IMPLICIT_PROD_LOCK_FLAGS)
    prod_flags = dict(sorted(prod_flags.items()))

    sandbox_flags = filter_safe_flags(remote.get("boostudy_sandbox_web", []))
    sandbox_flags.update(IMPLICIT_PROD_LOCK_FLAGS)
    sandbox_flags = dict(sorted(sandbox_flags.items()))

    # Compare shared UI flags (ignore prod-only ORISTERA_EVENTS_ENV on sandbox)
    sb_compare_keys = [k for k in prod_flags if k not in ("ORISTERA_EVENTS_ENV",)]
    sb_drift = {
        k: {"prod": prod_flags.get(k), "sandbox": sandbox_flags.get(k)}
        for k in sb_compare_keys
        if prod_flags.get(k) != sandbox_flags.get(k)
    }

    if args.write:
        existing = json.loads(MANIFEST_PATH.read_text(encoding="utf-8")) if MANIFEST_PATH.exists() else {}
        existing.setdefault("_meta", {})
        existing["_meta"]["generated_from"] = "boostudy_web_green"
        existing["_meta"]["source_host"] = "prod-01.boostudy.ru"
        existing["flags"] = prod_flags
        MANIFEST_PATH.write_text(json.dumps(existing, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        print(f"WROTE {MANIFEST_PATH} ({len(prod_flags)} flags)")
        return 0

    local = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    local_flags = dict(sorted((local.get("flags") or {}).items()))

    # Hard check: no secret key names inside manifest
    bad_keys = [k for k in local_flags if SECRET_KEY_RE.search(k)]
    if bad_keys:
        print(f"SECRET KEY VIOLATION in manifest: {bad_keys}", file=sys.stderr)
        return 2

    all_keys = sorted(set(local_flags) | set(prod_flags))
    drift = {
        k: {"local": local_flags.get(k), "prod": prod_flags.get(k)}
        for k in all_keys
        if local_flags.get(k) != prod_flags.get(k)
    }

    if drift or sb_drift:
        print("DRIFT DETECTED:")
        if drift:
            print("  local vs prod:", json.dumps(drift, indent=2, ensure_ascii=False))
        if sb_drift:
            print("  prod vs sandbox:", json.dumps(sb_drift, indent=2, ensure_ascii=False))
        return 1

    print(f"0 drift: local ({len(local_flags)} flags) == prod == sandbox (UI flags)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
