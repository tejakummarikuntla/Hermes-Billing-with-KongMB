"""Emit usage events to Kong Konnect Metering & Billing (OpenMeter) as CloudEvents.

There is no gateway in the path. The agent app posts events straight to the
Metering & Billing ingest API. Two event types:

  hermes.tokens     one event per input/output token count from a model call
  hermes.tool_call  one event each time the agent runs a tool

CloudEvents are de-duplicated by (id, source), so every event gets a fresh uuid.
"""
import os
import uuid
import datetime

import httpx
from dotenv import load_dotenv

load_dotenv()

KONG_API_URL = os.environ["KONG_API_URL"].rstrip("/")
KONG_PAT = os.environ["KONG_PAT"]
SUBJECT = os.environ.get("SUBJECT", "acme")
SOURCE = "hermes-paid-agent"

INGEST_URL = f"{KONG_API_URL}/v3/openmeter/events"
HEADERS = {
    "Authorization": f"Bearer {KONG_PAT}",
    "Content-Type": "application/cloudevents+json",
}


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _post(event):
    resp = httpx.post(INGEST_URL, headers=HEADERS, json=event, timeout=30.0)
    if resp.status_code >= 300:
        raise RuntimeError(f"ingest failed {resp.status_code}: {resp.text}")
    return resp


def emit_token_event(tokens, token_type, model):
    """token_type is 'input' or 'output'."""
    _post({
        "specversion": "1.0",
        "id": str(uuid.uuid4()),
        "source": SOURCE,
        "type": "hermes.tokens",
        "time": _now(),
        "subject": SUBJECT,
        "data": {"tokens": tokens, "type": token_type, "model": model},
    })


def emit_tool_event(tool):
    _post({
        "specversion": "1.0",
        "id": str(uuid.uuid4()),
        "source": SOURCE,
        "type": "hermes.tool_call",
        "time": _now(),
        "subject": SUBJECT,
        "data": {"tool": tool, "value": 1},
    })
