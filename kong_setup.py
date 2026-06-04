"""Set up Kong Konnect Metering & Billing for the Hermes paid agent.

Re-runnable (idempotent): reuses anything that already exists by key.
Creates, in order:
  1. two meters   : hermes_tokens (sum), hermes_tool_calls (count)
  2. five features : input/output tokens + one per tool, each with a meter FILTER
  3. one plan      : hermes_pro, with a usage-based rate card per feature, then published
  4. one customer  : keyed to SUBJECT, with that subject in usage_attribution
  5. one subscription linking the customer to the plan

Prices below are illustrative so every invoice line is visible. For production,
use real per-single-unit decimals (e.g. 0.0000004) and per-tool costs.
"""
import os
import datetime

import httpx
from dotenv import load_dotenv

load_dotenv()

BASE = os.environ["KONG_API_URL"].rstrip("/") + "/v3/openmeter"
PAT = os.environ["KONG_PAT"]
SUBJECT = os.environ.get("SUBJECT", "hermes-demo")
H = {"Authorization": f"Bearer {PAT}", "Content-Type": "application/json"}

PLAN_KEY = "hermes_pro"

METERS = [
    {"key": "hermes_tokens", "name": "Hermes Tokens",
     "description": "Tokens consumed by the Hermes research agent",
     "event_type": "hermes.tokens", "aggregation": "sum",
     "value_property": "$.tokens", "dimensions": {"type": "$.type", "model": "$.model"}},
    {"key": "hermes_tool_calls", "name": "Hermes Tool Calls",
     "description": "Tool calls made by the Hermes research agent",
     "event_type": "hermes.tool_call", "aggregation": "count",
     "dimensions": {"tool": "$.tool"}},
]

# (feature key, name, meter key, filter dimension, filter value, price per unit)
FEATURES = [
    ("input_tokens",     "Input tokens",     "hermes_tokens",     "type", "input",       "0.0005"),
    ("output_tokens",    "Output tokens",    "hermes_tokens",     "type", "output",      "0.0015"),
    ("tool_web_search",  "Tool: web_search", "hermes_tool_calls", "tool", "web_search",  "0.02"),
    ("tool_fetch_url",   "Tool: fetch_url",  "hermes_tool_calls", "tool", "fetch_url",   "0.01"),
    ("tool_make_report", "Tool: make_report","hermes_tool_calls", "tool", "make_report", "0.10"),
]


def get_all(path):
    r = httpx.get(f"{BASE}/{path}?page_size=100", headers=H, timeout=30)
    r.raise_for_status()
    return r.json().get("data", [])


def find_by_key(path, key):
    return next((x for x in get_all(path) if x.get("key") == key), None)


def post(path, body):
    r = httpx.post(f"{BASE}/{path}", headers=H, json=body, timeout=30)
    if r.status_code >= 300:
        raise RuntimeError(f"POST {path} failed {r.status_code}: {r.text}")
    return r.json()


def ensure_meter(spec):
    found = find_by_key("meters", spec["key"])
    if found:
        print(f"meter   {spec['key']:18} exists  {found['id']}")
        return found
    m = post("meters", spec)
    print(f"meter   {spec['key']:18} created {m['id']}")
    return m


def ensure_feature(key, name, meter_id, dim, val):
    found = find_by_key("features", key)
    if found and found.get("meter", {}).get("filters"):
        print(f"feature {key:18} exists  {found['id']}")
        return found
    if found:  # exists but filter never persisted: delete and recreate
        httpx.delete(f"{BASE}/features/{found['id']}", headers=H, timeout=30)
        print(f"feature {key:18} had no filter, recreating")
    body = {"key": key, "name": name, "meter": {"id": meter_id, "filters": {dim: {"eq": val}}}}
    f = post("features", body)
    assert f.get("meter", {}).get("filters"), f"filter did not persist for {key}"
    print(f"feature {key:18} created {f['id']}  filter={f['meter']['filters']}")
    return f


def ensure_plan(feature_ids):
    found = find_by_key("plans", PLAN_KEY)
    if found:
        print(f"plan    {PLAN_KEY:18} exists  {found['id']} ({found.get('status')})")
        return found
    rate_cards = [{
        "billing_cadence": "P1M",
        "feature": {"id": feature_ids[key]},
        "key": key,                       # MUST equal the feature key
        "name": name,
        "price": {"type": "unit", "amount": price},
    } for key, name, _m, _d, _v, price in FEATURES]
    body = {"key": PLAN_KEY, "name": "Hermes Pro", "currency": "USD",
            "billing_cadence": "P1M",
            "phases": [{"key": "default", "name": "Default", "rate_cards": rate_cards}]}
    p = post("plans", body)
    print(f"plan    {PLAN_KEY:18} created {p['id']} ({p.get('status')})")
    return p


def publish_plan(plan):
    if plan.get("status") == "active":
        print("plan    already published")
        return
    r = httpx.post(f"{BASE}/plans/{plan['id']}/publish", headers=H, timeout=30)
    if r.status_code >= 300:
        raise RuntimeError(f"publish failed {r.status_code}: {r.text}")
    print("plan    published")


def ensure_customer():
    for c in get_all("customers"):
        if SUBJECT in c.get("usage_attribution", {}).get("subject_keys", []):
            print(f"customer {SUBJECT:17} exists  {c['id']}")
            return c
    body = {"name": f"{SUBJECT} (Hermes demo)", "key": SUBJECT,
            "usage_attribution": {"subject_keys": [SUBJECT]}}
    c = post("customers", body)
    print(f"customer {SUBJECT:17} created {c['id']}")
    return c


def ensure_subscription(customer):
    body = {"customer": {"id": customer["id"]}, "plan": {"key": PLAN_KEY},
            "active_from": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    r = httpx.post(f"{BASE}/subscriptions", headers=H, json=body, timeout=30)
    if r.status_code >= 300:
        print(f"subscription: HTTP {r.status_code}: {r.text}")
        return None
    s = r.json()
    print(f"subscription created {s.get('id')} (active_from now)")
    return s


def main():
    meters = {m["key"]: ensure_meter(m) for m in METERS}
    feature_ids = {}
    for key, name, mk, dim, val, _price in FEATURES:
        feature_ids[key] = ensure_feature(key, name, meters[mk]["id"], dim, val)["id"]
    plan = ensure_plan(feature_ids)
    publish_plan(plan)
    customer = ensure_customer()
    ensure_subscription(customer)
    print(f"\nReady. Run the agent with SUBJECT={SUBJECT}, then check the invoice for that customer.")


if __name__ == "__main__":
    main()
