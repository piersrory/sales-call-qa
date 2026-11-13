import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sales_call_qa.toolkit.reconcile import GRACE, as_report, missing
from sales_call_qa.toolkit.vapi import call_from_vapi, call_id_of

REPORT = json.loads((Path(__file__).parent / "fixtures" / "vapi_end_of_call.json").read_text())
ENDED = datetime.fromisoformat(REPORT["message"]["endedAt"])


def api_call(**changes) -> dict:
    """The fixture's call as VAPI's API returns it: the report's details on the call itself."""
    m = REPORT["message"]
    return {**m["call"], "status": "ended", "startedAt": m["startedAt"], "endedAt": m["endedAt"],
            "artifact": m["artifact"], **changes}


def test_a_recovered_call_reads_exactly_like_one_the_webhook_received():
    recovered = call_from_vapi(as_report(api_call()))
    delivered = call_from_vapi(REPORT)
    assert recovered == delivered  # same ID, start time, market and every turn


def test_a_recovered_call_is_marked_as_recovered():
    assert as_report(api_call())["message"]["recovered"] == "reconcile"


def test_only_finished_calls_missing_from_the_queue_are_queued():
    later = ENDED + GRACE + timedelta(minutes=1)
    call = api_call()
    assert [call_id_of(r) for r in missing([call], set(), later)] == [call["id"]]
    assert missing([call], {call["id"]}, later) == []  # already queued: left alone
    assert missing([api_call(status="in-progress")], set(), later) == []
    assert missing([api_call(endedAt=None)], set(), later) == []


def test_the_webhook_gets_a_head_start_on_a_call_that_just_ended():
    assert missing([api_call()], set(), ENDED + GRACE - timedelta(seconds=1)) == []
    assert missing([api_call()], set(), datetime.now(UTC))  # long ago: queued
