"""The queue's SQL, run against the local Docker Postgres on a temporary copy of raw_events,
so nothing real is touched. Skipped if the database isn't running."""

from datetime import timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from sales_call_qa.toolkit.pipeline import DATABASE_URL
from sales_call_qa.toolkit.worker import FAILED, SETTINGS, claim


@pytest.fixture
def queue():
    try:
        conn = psycopg.connect(DATABASE_URL, connect_timeout=2)
    except psycopg.OperationalError:
        pytest.skip("the local database isn't running")
    # A temporary table of the same shape hides the real one for this connection only
    conn.execute("CREATE TEMP TABLE raw_events (LIKE public.raw_events INCLUDING DEFAULTS)")

    def add(call_id, minutes_ago, **columns):
        conn.execute(
            "INSERT INTO raw_events (call_id, payload, received_at) VALUES (%s, %s, now() - %s)",
            (call_id, Jsonb({}), timedelta(minutes=minutes_ago)),
        )
        for column, value in columns.items():
            conn.execute(f"UPDATE raw_events SET {column} = %s WHERE call_id = %s", (value, call_id))

    def status(call_id):
        return conn.execute("SELECT status, attempts FROM raw_events WHERE call_id = %s", (call_id,)).fetchone()

    yield conn, add, status
    conn.rollback()
    conn.close()


def test_the_oldest_waiting_call_is_taken_first_and_marked_as_taken(queue):
    conn, add, status = queue
    add("newer", 1)
    add("older", 5)
    call_id, _, attempt = claim(conn)
    assert (call_id, attempt) == ("older", 1)
    assert status("older") == ("processing", 1)
    assert claim(conn)[0] == "newer"
    assert claim(conn) is None  # nothing left waiting


def test_a_failed_call_waits_before_its_retry(queue):
    conn, add, status = queue
    add("call", 5)
    claim(conn)
    conn.execute(FAILED, {**SETTINGS, "call_id": "call", "error": "attempt 1: API down"})
    assert status("call") == ("received", 1)
    assert claim(conn) is None  # claimed just now, so its 1-minute wait hasn't passed
    conn.execute("UPDATE raw_events SET claimed_at = now() - interval '2 minutes'")
    assert claim(conn)[2] == 2  # second attempt


def test_a_call_abandoned_by_a_dead_worker_is_taken_again_after_the_lease(queue):
    conn, add, status = queue
    add("abandoned", 30, status="processing", attempts=1, claimed_at=None)
    conn.execute("UPDATE raw_events SET claimed_at = now() - interval '5 minutes'")
    assert claim(conn) is None  # its worker may still be busy
    conn.execute("UPDATE raw_events SET claimed_at = now() - interval '11 minutes'")
    assert claim(conn)[:3:2] == ("abandoned", 2)


def test_the_third_failure_is_final_and_keeps_the_error(queue):
    conn, add, status = queue
    add("call", 30, attempts=2, claimed_at=None)
    conn.execute("UPDATE raw_events SET claimed_at = now() - interval '1 hour'")
    claim(conn)
    conn.execute(FAILED, {**SETTINGS, "call_id": "call", "error": "attempt 3: bad payload"})
    assert status("call") == ("failed", 3)
    assert conn.execute("SELECT error FROM raw_events").fetchone()[0] == "attempt 3: bad payload"
    assert claim(conn) is None


def test_a_dead_worker_on_the_last_attempt_ends_as_failed_not_stuck(queue):
    conn, add, status = queue
    add("call", 60, status="processing", attempts=3)
    conn.execute("UPDATE raw_events SET claimed_at = now() - interval '11 minutes'")
    assert claim(conn) is None
    assert status("call") == ("failed", 3)
