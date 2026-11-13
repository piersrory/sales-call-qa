"""The nightly check against VAPI: queue any finished call that never reached the webhook.

The webhook can miss a call: VAPI's report arrives while the app is restarting, or the
network drops it. VAPI keeps every call, so once a night this asks VAPI for the voice
agent's recent calls and compares them with the queue (raw_events), like matching a bank
statement against the receipts. A call that ended, but isn't in the queue, is rebuilt as
the end-of-call report VAPI would have sent and queued for the worker, marked as recovered
so the audit trail shows it didn't come through the webhook.

Safe to run any time, as often as you like: a call already queued is left as it is.

    uv run reconcile              # the last 2 days
    uv run reconcile --dry-run    # only list what's missing

Needs VAPI_API_KEY (VAPI's private key, a secret, unlike the browser's public key) and
VAPI_ASSISTANT_ID, so only the sales agent's calls are checked.
"""

import argparse
import logging
import os
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
from dotenv import load_dotenv

from sales_call_qa.toolkit.pack import REPO_ROOT
from sales_call_qa.toolkit.pipeline import DATABASE_URL, save_raw
from sales_call_qa.toolkit.vapi import call_id_of

log = logging.getLogger(__name__)

VAPI_URL = "https://api.vapi.ai"
LOOKBACK = timedelta(days=2)  # a nightly run, with a night to spare if one run fails
GRACE = timedelta(minutes=10)  # the webhook's head start: a call this recent may still arrive


def vapi_calls(api_key: str, assistant_id: str, since: datetime) -> list[dict]:
    """The assistant's calls created since then, from VAPI."""
    response = httpx.get(
        f"{VAPI_URL}/call",
        params={"assistantId": assistant_id, "createdAtGt": since.isoformat(), "limit": 1000},
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def as_report(call: dict) -> dict:
    """A call from VAPI's API, in the shape of the end-of-call report the webhook receives,
    so the worker reads it exactly as it reads one that came through the webhook."""
    return {
        "message": {
            "type": "end-of-call-report",
            "call": call,
            "startedAt": call["startedAt"],
            "endedAt": call.get("endedAt"),
            "artifact": call.get("artifact") or {"messages": []},
            "recovered": "reconcile",  # the audit trail: not delivered by the webhook
        }
    }


def missing(calls: list[dict], queued: set[str], now: datetime) -> list[dict]:
    """The reports to queue: calls that have ended, more than GRACE ago, and aren't queued."""
    reports = []
    for call in calls:
        if call.get("status") != "ended" or not call.get("startedAt") or not call.get("endedAt"):
            continue
        if datetime.fromisoformat(call["endedAt"]) > now - GRACE:
            continue
        report = as_report(call)
        if call_id_of(report) not in queued:
            reports.append(report)
    return reports


def reconcile(url: str, api_key: str, assistant_id: str, dry_run: bool = False) -> list[str]:
    """Queue every recent call the webhook missed. Returns their IDs."""
    now = datetime.now(UTC)
    calls = vapi_calls(api_key, assistant_id, now - LOOKBACK)
    with psycopg.connect(url) as conn:  # commits when the block ends
        ids = [call_id_of(as_report(c)) for c in calls if c.get("startedAt")]
        queued = {row[0] for row in conn.execute("SELECT call_id FROM raw_events WHERE call_id = ANY(%s)", (ids,))}
        reports = missing(calls, queued, now)
        if not dry_run:
            for report in reports:
                save_raw(conn, call_id_of(report), report)  # a call queued meanwhile is left as it is
    found = [call_id_of(r) for r in reports]
    log.info("%d calls from VAPI, %d missing from the queue%s: %s", len(calls), len(found),
             " (dry run, nothing queued)" if dry_run else ", now queued", ", ".join(found) or "none")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="list missing calls without queuing them")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    log.setLevel(logging.INFO)
    load_dotenv(REPO_ROOT / ".env")
    reconcile(
        os.environ.get("DATABASE_URL", DATABASE_URL),  # read after .env, as the worker does
        os.environ["VAPI_API_KEY"],
        os.environ["VAPI_ASSISTANT_ID"],
        args.dry_run,
    )


if __name__ == "__main__":
    main()
