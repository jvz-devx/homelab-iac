"""Clear stale usage-limit cooldowns in CLIProxyAPI.

When OpenAI answers 429, the proxy parks the account until the resets_at in
that answer and doesn't look again. OpenAI sometimes resets the limit earlier,
so an account can sit idle for days while it is usable. For each Codex account
in cooldown this asks OpenAI for its live usage (wham/usage, through the proxy's
api-call, which costs no quota). If the limit is gone, it disables and
re-enables the account, which clears the cooldown.
"""

import json
import os
import sys
import time
import urllib.request

BASE = os.environ.get("CLIPROXYAPI_URL", "http://cliproxyapi.cliproxyapi.svc:8317").rstrip("/")
KEY = os.environ["CLIPROXYAPI_MANAGEMENT_KEY"].strip()
USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{BASE}/v0/management/{path}", data=data, method=method)
    req.add_header("Authorization", f"Bearer {KEY}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def parked(f):
    return (
        f.get("provider") == "codex"
        and not f.get("disabled")
        and (f.get("unavailable") or f.get("cooldowns") or f.get("status") == "error")
    )


def live_usage(f):
    res = call("POST", "api-call", {
        "auth_index": f["auth_index"],
        "method": "GET",
        "url": USAGE_URL,
        "header": {"Authorization": "Bearer $TOKEN$"},
    })
    if res.get("status_code") != 200:
        raise RuntimeError(f"wham/usage answered {res.get('status_code')}")
    return json.loads(res["body"])


def set_disabled(name, disabled):
    res = call("PATCH", "auth-files/status", {"name": name, "disabled": disabled})
    if res.get("status") != "ok":
        raise RuntimeError(f"status change answered {res}")


def reenable(name, who):
    # Retry: giving up here leaves the account switched off.
    for attempt in range(5):
        try:
            set_disabled(name, False)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"{who}: re-enable attempt {attempt + 1} failed: {e}")
            time.sleep(5)
    return False


def main():
    failed = False
    for f in call("GET", "auth-files").get("files", []):
        if not parked(f):
            continue
        who = f.get("email") or f.get("name")
        try:
            limit = live_usage(f).get("rate_limit") or {}
        except Exception as e:  # noqa: BLE001
            print(f"{who}: in cooldown, usage check failed: {e}")
            failed = True
            continue
        if not limit.get("allowed") or limit.get("limit_reached"):
            print(f"{who}: in cooldown, limit still reached")
            continue
        set_disabled(f["name"], True)
        time.sleep(1)
        if reenable(f["name"], who):
            print(f"{who}: limit is gone, cooldown cleared")
        else:
            print(f"{who}: LEFT DISABLED, re-enable it by hand")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
