"""The read-only queries over the QA data, shared by the MCP server (for an AI assistant) and
the results page (for a person), so both see exactly the same verdicts.

Every connection is read-only and every query is fixed and parameterised: nothing that
reads through here can write, or run its own SQL.
"""

import json
import os
from datetime import date, datetime

import psycopg
from pydantic import BaseModel

from sales_call_qa.toolkit.pack import load_pack

PACK = load_pack()
MAX_ROWS = 100
# Each market's time zone, for Postgres to turn a call's UTC start time into its date of sale
ZONES = json.dumps(PACK.timezones)


def database_url() -> str:
    # Read when called, not at import, so a .env loaded after import still counts. The local
    # Docker database by default; a deployed server sets DATABASE_URL
    return os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/postgres")


def read_only() -> psycopg.Connection:
    # A firewall that drops the connection would otherwise leave a page loading for minutes
    conn = psycopg.connect(database_url(), connect_timeout=5)
    conn.read_only = True  # Postgres refuses any write in this session
    return conn


class CallVerdict(BaseModel):
    call_id: str
    started_at: datetime
    date_of_sale: date  # in the customer's time zone: use this to search the documents
    market: str
    agent_id: str | None
    criterion: str
    verdict: str
    evidence: str | None
    evidence_found_in_transcript: bool | None
    confidence: int | None  # 0 to 100; None for runs before prompt v3
    citation: str | None  # the document section(s) the verdict relied on, e.g. AU-v1-5
    citation_in_force: bool | None  # was it a section in force on the date of sale


class CallDetail(BaseModel):
    call_id: str
    started_at: datetime
    date_of_sale: date
    market: str
    agent_id: str | None
    transcript: str  # redacted
    verdicts: list[CallVerdict]


class QueuedCall(BaseModel):
    """A call as the results page lists it: where it is in the queue, and its verdicts so far."""

    call_id: str
    arrived_at: datetime  # when the webhook received it, or its start time if it was loaded
    market: str | None  # None until the worker has stored the call
    agent_id: str | None
    status: str  # received, processing, assessed or failed
    error: str | None
    verdicts: dict[str, str]  # rubric item -> pass, fail or n/a

    @property
    def breaches(self) -> list[str]:
        return [criterion for criterion, verdict in self.verdicts.items() if verdict == "fail"]


# The call's start time as a date in its market's time zone (UTC if the pack doesn't say).
# The same rule as date_of_sale() in pack.py, in SQL so the date filters can use it
DATE_OF_SALE = "(c.started_at AT TIME ZONE COALESCE(%(zones)s::jsonb ->> c.market, 'UTC'))::date"

# The latest verdict for each call and rubric item, with the call's details
LATEST_VERDICTS = f"""
    SELECT DISTINCT ON (a.call_id, a.criterion)
           a.call_id, c.started_at, {DATE_OF_SALE} AS date_of_sale, c.market, c.agent_id,
           a.criterion, a.verdict, a.evidence, a.evidence_verified, a.confidence, a.citation,
           a.citation_verified
    FROM assessments a
    JOIN assessment_runs r USING (call_id, model, prompt_version)
    JOIN calls c USING (call_id)
"""
NEWEST_FIRST = "ORDER BY a.call_id, a.criterion, r.assessed_at DESC"


def verdicts_from(rows) -> list[CallVerdict]:
    return [CallVerdict(**dict(zip(CallVerdict.model_fields, row))) for row in rows]


def search_calls(
    criterion: str | None = None,
    verdict: str | None = "fail",
    market: str | None = None,
    agent_id: str | None = None,
    sold_from: date | None = None,
    sold_before: date | None = None,
    limit: int = 20,
) -> list[CallVerdict]:
    """Assessed calls by the latest verdict on a rubric item. Dates filter on the date of sale."""
    with read_only() as conn:
        rows = conn.execute(
            f"""SELECT * FROM ({LATEST_VERDICTS} {NEWEST_FIRST}) latest
                WHERE (%(criterion)s::text IS NULL OR criterion = %(criterion)s)
                  AND (%(verdict)s::text IS NULL OR verdict = %(verdict)s)
                  AND (%(market)s::text IS NULL OR market = %(market)s)
                  AND (%(agent_id)s::text IS NULL OR agent_id = %(agent_id)s)
                  AND (%(sold_from)s::date IS NULL OR date_of_sale >= %(sold_from)s)
                  AND (%(sold_before)s::date IS NULL OR date_of_sale < %(sold_before)s)
                ORDER BY started_at, call_id, criterion
                LIMIT %(limit)s""",
            {"criterion": criterion, "verdict": verdict, "market": market, "agent_id": agent_id,
             "sold_from": sold_from, "sold_before": sold_before, "limit": min(limit, MAX_ROWS),
             "zones": ZONES},
        ).fetchall()
    return verdicts_from(rows)


def get_call(call_id: str) -> CallDetail | None:
    """One call's redacted transcript and its latest verdict on each rubric item."""
    with read_only() as conn:
        params = {"call_id": call_id, "zones": ZONES}
        call = conn.execute(
            f"""SELECT c.call_id, c.started_at, {DATE_OF_SALE}, c.market, c.agent_id, c.transcript
                FROM calls c WHERE c.call_id = %(call_id)s""",
            params,
        ).fetchone()
        if call is None:
            return None
        rows = conn.execute(f"{LATEST_VERDICTS} WHERE a.call_id = %(call_id)s {NEWEST_FIRST}", params).fetchall()
    return CallDetail(**dict(zip(CallDetail.model_fields, call)), verdicts=verdicts_from(rows))


def recent_calls(limit: int = 50) -> list[QueuedCall]:
    """The newest calls first, including those still waiting for the worker, which have no
    calls row yet. A call loaded straight into the database has no queue row, so it shows
    as assessed."""
    with read_only() as conn:
        calls = conn.execute(
            """SELECT call_id, COALESCE(e.received_at, c.started_at) AS arrived_at, c.market,
                      c.agent_id, COALESCE(e.status, 'assessed'), e.error
               FROM calls c FULL JOIN raw_events e USING (call_id)
               ORDER BY arrived_at DESC
               LIMIT %s""",
            (min(limit, MAX_ROWS),),
        ).fetchall()
        rows = conn.execute(
            f"SELECT call_id, criterion, verdict FROM ({LATEST_VERDICTS} WHERE a.call_id = ANY(%(ids)s)"
            f" {NEWEST_FIRST}) latest",
            {"ids": [c[0] for c in calls], "zones": ZONES},
        ).fetchall()
    verdicts: dict[str, dict[str, str]] = {}
    for call_id, criterion, verdict in rows:
        verdicts.setdefault(call_id, {})[criterion] = verdict
    fields = [f for f in QueuedCall.model_fields if f != "verdicts"]
    return [QueuedCall(**dict(zip(fields, c)), verdicts=verdicts.get(c[0], {})) for c in calls]


def call_for_ticket(ticket: str) -> str | None:
    """The call started with this ticket, or None if it hasn't arrived. The Start a call page
    makes a random ticket for each call and sends it with the call to VAPI, which returns it
    in the end-of-call report; only the phone that made the call knows it."""
    with read_only() as conn:
        row = conn.execute(
            "SELECT call_id FROM raw_events"
            " WHERE payload #>> '{message,call,assistantOverrides,metadata,ticket}' = %s",
            (ticket,),
        ).fetchone()
    return row[0] if row else None


def queue_status(call_id: str) -> tuple[str, str | None] | None:
    """Where one call is in the queue (status, last error), or None if it never arrived."""
    with read_only() as conn:
        return conn.execute("SELECT status, error FROM raw_events WHERE call_id = %s", (call_id,)).fetchone()


def queue_counts() -> dict[str, int]:
    """How many calls are at each stage of the queue."""
    with read_only() as conn:
        rows = conn.execute("SELECT status, count(*) FROM raw_events GROUP BY status").fetchall()
    return {"received": 0, "processing": 0, "assessed": 0, "failed": 0, **dict(rows)}
