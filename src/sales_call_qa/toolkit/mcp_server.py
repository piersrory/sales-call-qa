"""An MCP server, so an AI assistant (Claude Code, Claude Desktop) can query the QA data:
the pack's reference documents as they stood on a date, and the assessed calls.

Three tools, all read-only:
- search_documents: the sections in force on a date that best match a query
- search_calls: assessed calls, filtered by rubric item, verdict, market, agent and date
- get_call: one call's redacted transcript and its verdicts

The database connection is read-only and every query is fixed and parameterised, so the
assistant can't write anything or run its own SQL. Transcripts are the redacted ones.

    uv run mcp-server            # stdio, for Claude Code or Claude Desktop on this machine
    uv run mcp-server --http     # stateless streamable HTTP on port 9000, for a deployed server

Every tool call is logged to stderr with what it returned, so it's clear afterwards what
the assistant was shown. (stdout belongs to the protocol in stdio mode.)
"""

import argparse
import json
import logging
from datetime import date, datetime

import psycopg
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from sales_call_qa.toolkit.pack import REPO_ROOT, load_pack
from sales_call_qa.toolkit.rag import database_url, search

log = logging.getLogger(__name__)

load_dotenv(REPO_ROOT / ".env")
PACK = load_pack()
MAX_ROWS = 100
# Each market's time zone, for Postgres to turn a call's UTC start time into its date of sale
ZONES = json.dumps(PACK.timezones)
# Tells any MCP client these tools only read, and only from this system
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)

mcp = MCPServer(
    "sales-call-qa",
    instructions=(
        f"Compliance QA data for the {PACK.name} domain pack: reference documents, versioned "
        "by the dates they were in force, and calls assessed against a rubric. Rubric items: "
        + ", ".join(c.id for c in PACK.criteria)
        + ". Judge a call against the documents in force on its date_of_sale (the customer's "
        "local date), not today's, and not the date in its UTC start time."
    ),
)


class DocumentSection(BaseModel):
    scope: str
    document: str
    version: int
    in_force_from: date
    in_force_until: date | None  # the day the next version started; None means still in force
    section: str
    title: str
    text: str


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


def read_only() -> psycopg.Connection:
    conn = psycopg.connect(database_url())
    conn.read_only = True  # Postgres refuses any write in this session
    return conn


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


@mcp.tool(annotations=READ_ONLY)
def search_documents(query: str, scope: str, date_of_sale: date, limit: int = 5) -> list[DocumentSection]:
    """Find the sections of the reference documents that best match the query, from the
    versions in force on the date of sale. Scope is what the documents apply to: for
    life sales, the market (AU, UK, CA or NZ). Use this to check what an agent should have
    said on a call: pass the call's date_of_sale, not today's."""
    hits = search(query, scope, date_of_sale, limit=min(limit, 10))
    log.info("search_documents %r %s %s -> %s", query, scope, date_of_sale,
             [f"v{h.section.version} s{h.section.number}" for h in hits])
    return [
        DocumentSection(
            scope=h.section.scope,
            document=h.section.document,
            version=h.section.version,
            in_force_from=h.section.effective_from,
            in_force_until=h.section.effective_to,
            section=h.section.number,
            title=h.section.title,
            text=h.section.text,
        )
        for h in hits
    ]


@mcp.tool(annotations=READ_ONLY)
def search_calls(
    criterion: str | None = None,
    verdict: str | None = "fail",
    market: str | None = None,
    agent_id: str | None = None,
    sold_from: date | None = None,
    sold_before: date | None = None,
    limit: int = 20,
) -> list[CallVerdict]:
    """Find assessed calls by the latest verdict on a rubric item. By default, every
    breach (verdict 'fail'); pass verdict=None for all verdicts. Dates filter on the date
    of sale in the customer's time zone: sold_from is included, sold_before is not."""
    with read_only() as conn:
        rows = conn.execute(
            f"""SELECT * FROM ({LATEST_VERDICTS} ORDER BY a.call_id, a.criterion, r.assessed_at DESC) latest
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
    log.info("search_calls criterion=%s verdict=%s market=%s -> %d rows", criterion, verdict, market, len(rows))
    return [CallVerdict(**dict(zip(CallVerdict.model_fields, row))) for row in rows]


@mcp.tool(annotations=READ_ONLY)
def get_call(call_id: str) -> CallDetail | None:
    """One call's redacted transcript and its latest verdict on each rubric item.
    None if there's no such call."""
    with read_only() as conn:
        params = {"call_id": call_id, "zones": ZONES}
        call = conn.execute(
            f"""SELECT c.call_id, c.started_at, {DATE_OF_SALE}, c.market, c.agent_id, c.transcript
                FROM calls c WHERE c.call_id = %(call_id)s""",
            params,
        ).fetchone()
        if call is None:
            log.info("get_call %s -> not found", call_id)
            return None
        rows = conn.execute(
            f"{LATEST_VERDICTS} WHERE a.call_id = %(call_id)s ORDER BY a.call_id, a.criterion, r.assessed_at DESC",
            params,
        ).fetchall()
    log.info("get_call %s -> %d verdicts", call_id, len(rows))
    return CallDetail(
        call_id=call[0],
        started_at=call[1],
        date_of_sale=call[2],
        market=call[3],
        agent_id=call[4],
        transcript=call[5],
        verdicts=[CallVerdict(**dict(zip(CallVerdict.model_fields, row))) for row in rows],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--http", action="store_true", help="serve stateless streamable HTTP instead of stdio")
    parser.add_argument("--port", type=int, default=9000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")  # to stderr

    if args.http:
        # Stateless: every request stands alone, so any replica can answer it (the 2026-07-28 spec)
        mcp.run(transport="streamable-http", host="0.0.0.0", port=args.port, stateless_http=True, json_response=True)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
