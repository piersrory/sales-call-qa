"""How calls and verdicts are saved: the webhook queues each arriving call (enqueue), and the
worker (worker.py) stores, assesses and records it."""

import logging
import os

import psycopg
from psycopg.types.json import Jsonb

from sales_call_qa.toolkit.assess import format_transcript, redacted_turns
from sales_call_qa.toolkit.schemas import AssessmentRecord, Call
from sales_call_qa.toolkit.vapi import call_id_of

log = logging.getLogger(__name__)


# The local Docker database by default; a deployed server sets DATABASE_URL instead
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/postgres"
)


def save_raw(conn: psycopg.Connection, call_id: str, payload: dict) -> bool:
    """Store the payload untouched. Returns False if this call was already received,
    so a repeated delivery changes nothing."""
    cursor = conn.execute(
        "INSERT INTO raw_events (call_id, payload) VALUES (%s, %s) ON CONFLICT (call_id) DO NOTHING",
        (call_id, Jsonb(payload)),
    )
    return cursor.rowcount == 1


def save_call(conn: psycopg.Connection, call: Call) -> None:
    """One cleaned row per call. Only the redacted transcript is stored."""
    conn.execute(
        "INSERT INTO calls (call_id, market, agent_id, started_at, transcript)"
        " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (call_id) DO NOTHING",
        (
            call.call_id,
            call.market,
            call.agent_id,
            call.started_at,
            format_transcript(redacted_turns(call)),
        ),
    )


# The best set-up from the evaluation: Haiku with prompt v4 (on 12 Nov's corrected answer
# key, 100% recall and 87% precision; see docs/decisions.md). The prompt version is the pack's
MODEL = "claude-haiku-5-5"


def save_assessment(conn: psycopg.Connection, record: AssessmentRecord) -> None:
    """One assessment_runs row (model, tokens, time) and one assessments row per rubric item."""
    conn.execute(
        "INSERT INTO assessment_runs (call_id, model, prompt_version, input_tokens, output_tokens, seconds)"
        " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (
            record.call_id,
            record.model,
            record.prompt_version,
            record.input_tokens,
            record.output_tokens,
            record.seconds,
        ),
    )
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO assessments (call_id, model, prompt_version, criterion, verdict, evidence,"
            " evidence_verified, confidence, citation, citation_verified)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            [
                (
                    record.call_id,
                    record.model,
                    record.prompt_version,
                    v.criterion,
                    v.verdict,
                    v.evidence,
                    v.evidence_verified,
                    v.confidence,
                    v.citation or None,  # NULL, not "", when it cites nothing
                    v.citation_verified,
                )
                for v in record.verdicts
            ],
        )


def enqueue(payload: dict) -> bool:
    """Put an arriving call on the queue: save the payload as it came, with status
    'received', for a worker to assess (see worker.py). Returns False if this call was
    already received, so a repeated delivery changes nothing."""
    with psycopg.connect(DATABASE_URL) as conn:  # commits when the block ends
        return save_raw(conn, call_id_of(payload), payload)


def load_saved(model: str, version: str) -> int:
    """Put an evaluation run's saved assessments (data/assessments/<model>/<version>) into the
    database, so what the MCP server and the SQL reports show is the run the eval measured.
    No API calls. A run already in the database is left as it is (see save_assessment)."""
    from sales_call_qa.toolkit.assess import ASSESSMENTS_DIR

    paths = sorted((ASSESSMENTS_DIR / model / version).glob("*.json"))
    with psycopg.connect(DATABASE_URL) as conn:
        for path in paths:
            save_assessment(conn, AssessmentRecord.model_validate_json(path.read_text()))
    return len(paths)


def load_main() -> None:
    import argparse

    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description=load_saved.__doc__)
    parser.add_argument("version", help="prompt version, e.g. v4")
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    load_dotenv()
    print(f"Loaded {load_saved(args.model, args.version)} assessments into {DATABASE_URL.split('@')[-1]}")
