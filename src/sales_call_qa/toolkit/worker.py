"""The queue worker: assesses the calls the webhook has queued, so no call is lost.

raw_events is the queue. The webhook adds each call as 'received' and replies at once. This
worker, in a loop:
1. takes the oldest waiting call and marks it 'processing', with the time and attempt count.
   FOR UPDATE SKIP LOCKED means two workers never take the same call, so any number can run;
2. stores the cleaned, redacted call, assesses it, and saves the verdicts and 'assessed'
   in one transaction;
3. on a failure, records the error and puts the call back to wait a little longer each time
   (1 minute, then 2), or marks it 'failed' after MAX_ATTEMPTS.

A worker that dies mid-call (a restart, a deploy, scaling down) leaves its call
'processing'. After LEASE, any worker can take it again. So every call is assessed at least
once; a second assessment of the same call is ignored when saved (save_assessment).

    uv run worker            # run until stopped
    uv run worker --drain    # assess everything waiting, then stop
"""

import argparse
import asyncio
import logging
import os
from datetime import timedelta

import anthropic
import httpx
import psycopg
from dotenv import load_dotenv

from sales_call_qa.toolkit.alerts import alert, hand_off
from sales_call_qa.toolkit.assess import assess
from sales_call_qa.toolkit.pack import REPO_ROOT
from sales_call_qa.toolkit.pipeline import DATABASE_URL, MODEL, save_assessment, save_call
from sales_call_qa.toolkit.schemas import AssessmentRecord
from sales_call_qa.toolkit.vapi import call_from_vapi

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
LEASE = timedelta(minutes=10)  # longer than any assessment takes, retries included
POLL_SECONDS = 5  # how long an idle worker waits before looking again

SETTINGS = {"max_attempts": MAX_ATTEMPTS, "lease": LEASE}

# A call whose worker died on its last allowed attempt would otherwise sit at 'processing'
GIVE_UP = """
    UPDATE raw_events
    SET status = 'failed',
        error = concat_ws('; ', error, 'no worker finished it after ' || attempts || ' attempts')
    WHERE status = 'processing' AND claimed_at < now() - %(lease)s AND attempts >= %(max_attempts)s
"""

# Take the oldest call that's waiting (and past its retry wait), or abandoned by a worker
CLAIM = """
    UPDATE raw_events
    SET status = 'processing', claimed_at = now(), attempts = attempts + 1
    WHERE call_id = (
        SELECT call_id FROM raw_events
        WHERE attempts < %(max_attempts)s
          AND ((status = 'received'
                AND (claimed_at IS NULL OR claimed_at < now() - attempts * interval '1 minute'))
               OR (status = 'processing' AND claimed_at < now() - %(lease)s))
        ORDER BY received_at
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    RETURNING call_id, payload, attempts
"""

DONE = "UPDATE raw_events SET status = 'assessed' WHERE call_id = %s"

# Wait and retry, or give up after the last attempt. The error is kept either way
FAILED = """
    UPDATE raw_events
    SET status = CASE WHEN attempts >= %(max_attempts)s THEN 'failed' ELSE 'received' END,
        error = %(error)s
    WHERE call_id = %(call_id)s
"""


def claim(conn: psycopg.Connection) -> tuple[str, dict, int] | None:
    """The next call to assess, now marked as this worker's, or None if nothing is waiting."""
    conn.execute(GIVE_UP, SETTINGS)
    return conn.execute(CLAIM, SETTINGS).fetchone()


async def process(client: anthropic.AsyncAnthropic, url: str, call_id: str, payload: dict) -> AssessmentRecord:
    """Store, assess and record one claimed call. Raises if anything goes wrong."""
    call = call_from_vapi(payload)
    with psycopg.connect(url) as conn:
        save_call(conn, call)
    record = await assess(client, call, MODEL)
    if record is None:
        raise RuntimeError("Claude didn't return a usable assessment")
    with psycopg.connect(url) as conn:  # one transaction: the verdicts and 'assessed' together
        save_assessment(conn, record)
        conn.execute(DONE, (call_id,))
    return record


async def run(url: str, drain: bool = False) -> None:
    async with anthropic.AsyncAnthropic(max_retries=5) as client:
        while True:
            with psycopg.connect(url) as conn:
                job = claim(conn)
            if job is None:
                if drain:
                    return
                await asyncio.sleep(POLL_SECONDS)
                continue

            call_id, payload, attempt = job
            log.info("%s: attempt %d", call_id, attempt)
            try:
                record = await process(client, url, call_id, payload)
            except Exception as e:  # recorded, never swallowed: the call is retried or marked failed
                log.exception("%s: attempt %d failed", call_id, attempt)
                with psycopg.connect(url) as conn:
                    conn.execute(FAILED, {**SETTINGS, "call_id": call_id, "error": f"attempt {attempt}: {e}"})
                continue
            fails = [v.criterion for v in record.verdicts if v.verdict == "fail"]
            log.info("%s: assessed, %s", call_id, ", ".join(fails) or "no breaches")

            # After the verdicts are saved, so a Slack outage can't mark the call failed
            try:
                await alert(record)
            except httpx.HTTPError:
                log.exception("%s: Slack alert failed", call_id)
            # Separately, so a Slack outage doesn't stop the hand-off, or the other way round
            try:
                await hand_off(record)
            except httpx.HTTPError:
                log.exception("%s: n8n hand-off failed", call_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--drain", action="store_true", help="stop when nothing is waiting")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    log.setLevel(logging.INFO)
    load_dotenv(REPO_ROOT / ".env")

    # Read here, after .env is loaded; pipeline's default is the local Docker database
    url = os.environ.get("DATABASE_URL", DATABASE_URL)
    asyncio.run(run(url, args.drain))


if __name__ == "__main__":
    main()
