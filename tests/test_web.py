from datetime import UTC, date, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from sales_call_qa.toolkit import queries, web
from sales_call_qa.toolkit.queries import CallDetail, CallVerdict, QueuedCall

TRANSCRIPT = """[00:00] Agent: Before we go any further, this call is recorded.
[00:41] Agent: You have 30 days to cool off. <script>alert('x')</script>"""


def client(monkeypatch, call=None, queued=None) -> TestClient:
    """The web app with its queries faked: no database."""
    monkeypatch.setattr(queries, "get_call", lambda call_id: call)
    monkeypatch.setattr(queries, "queue_status", lambda call_id: queued)
    app = FastAPI()
    app.include_router(web.router)
    return TestClient(app, follow_redirects=False)


def verdict(**changes) -> CallVerdict:
    fields = dict(
        call_id="c1", started_at=datetime(2026, 10, 31, 23, 30, tzinfo=UTC), date_of_sale=date(2026, 11, 1),
        market="AU", agent_id="a1", criterion="accurate_product_info", verdict="fail",
        evidence="You have 30 days to cool off.", evidence_found_in_transcript=True, confidence=96,
        citation="AU-v2-5", citation_in_force=True,
    )
    return CallVerdict(**{**fields, **changes})


def detail(*verdicts: CallVerdict) -> CallDetail:
    return CallDetail(
        call_id="c1", started_at=datetime(2026, 10, 31, 23, 30, tzinfo=UTC), date_of_sale=date(2026, 11, 1),
        market="AU", agent_id="a1", transcript=TRANSCRIPT, verdicts=list(verdicts),
    )


def test_a_quote_is_placed_at_its_line_or_else_beside_the_closest():
    assert web.said_at(TRANSCRIPT, "this call is recorded")[0] == "00:00"
    timestamp, line = web.said_at(TRANSCRIPT, "Before I go any further, this call is recorded.")
    assert line.startswith("[00:00]")  # one word changed: not found, but the closest line is shown


def test_times_are_shown_in_the_customers_time_zone():
    # 23:30 UTC on 31 Oct is the next morning in Sydney: the date the wording is chosen by
    assert web.when(datetime(2026, 10, 31, 23, 30, tzinfo=UTC), "AU") == "01 Nov 10:30 Sydney"
    assert web.when(datetime(2026, 10, 31, 23, 30, tzinfo=UTC), None).endswith("UTC")


def test_the_call_page_shows_the_evidence_and_the_clause_it_cites(monkeypatch):
    page = client(monkeypatch, call=detail(verdict()), queued=("assessed", None)).get("/results/c1").text
    assert "96% sure" in page
    assert "Said at 00:41" in page
    assert "AU-v2-5" in page and "In force on the date of sale" in page
    assert web.SECTIONS["AU-v2-5"].text[:40] in page  # the clause's own words, not just its ref


def test_what_a_caller_says_is_shown_as_words_never_run_as_code(monkeypatch):
    page = client(monkeypatch, call=detail(verdict()), queued=("assessed", None)).get("/results/c1").text
    assert "<script>alert" not in page
    assert "&lt;script&gt;alert" in page


def test_a_flagged_quote_shows_the_closest_real_line(monkeypatch):
    flagged = verdict(criterion="recording_disclosure", verdict="pass", citation="",
                      evidence="Before I go any further, this call is recorded.", evidence_found_in_transcript=False)
    page = client(monkeypatch, call=detail(flagged), queued=("assessed", None)).get("/results/c1").text
    assert "not word for word" in page
    assert "Closest line: [00:00] Agent: Before we go any further" in page


def test_a_call_that_hasnt_arrived_yet_waits_and_keeps_checking(monkeypatch):
    response = client(monkeypatch).get("/results/just-hung-up")
    assert response.status_code == 200
    assert "Not arrived yet" in response.text
    assert 'http-equiv="refresh"' in response.text


def test_a_finished_call_stops_refreshing(monkeypatch):
    page = client(monkeypatch, call=detail(verdict()), queued=("assessed", None)).get("/results/c1").text
    assert 'http-equiv="refresh"' not in page


def test_the_list_shows_the_queue_and_each_calls_breaches(monkeypatch):
    monkeypatch.setattr(queries, "queue_counts", lambda: {"received": 1, "processing": 0, "assessed": 5, "failed": 0})
    monkeypatch.setattr(queries, "recent_calls", lambda: [
        QueuedCall(call_id="c1", arrived_at=datetime(2026, 11, 13, tzinfo=UTC), market="AU", agent_id="a1",
                   status="assessed", error=None, verdicts={"accurate_product_info": "fail", "recording_disclosure": "pass"}),
        QueuedCall(call_id="c2", arrived_at=datetime(2026, 11, 13, tzinfo=UTC), market=None, agent_id=None,
                   status="received", error=None, verdicts={}),
    ])
    page = client(monkeypatch).get("/results").text
    assert "1 breach" in page and "Accurate product info" in page
    assert "Waiting" in page
    assert 'href="/results/c2"' in page


def test_the_qr_code_points_at_the_https_address_a_phone_uses(monkeypatch):
    page = client(monkeypatch).get("/qr", headers={"x-forwarded-proto": "https"}).text
    assert "https://testserver/call" in page  # TLS ends at Azure's ingress; the app itself sees http
    assert "<svg" in page


def test_home_goes_to_the_results_and_the_call_page_needs_no_sign_in_path(monkeypatch):
    test_client = client(monkeypatch)
    assert test_client.get("/").headers["location"] == "/results"
    # The sign-in exclusions are /call, /verdict and /webhooks/vapi: no private page may start with one
    private = [r.path for r in web.router.routes if r.path not in ("/call", "/verdict")]
    assert not any(p.startswith(("/call", "/verdict", "/webhooks")) for p in private)


def test_the_call_page_never_sends_a_caller_to_the_signed_in_results(monkeypatch):
    monkeypatch.setenv("VAPI_PUBLIC_KEY", "public-key")
    monkeypatch.setenv("VAPI_ASSISTANT_ID", "assistant")
    page = client(monkeypatch).get("/call").text
    assert "metadata: { ticket }" in page  # each call carries its ticket to VAPI
    assert 'href="/results' not in page  # a caller on a phone would meet a Microsoft login


TICKET = "3f2b9c1e-8d4a-4b6f-9e2d-1a2b3c4d5e6f"


def test_a_ticket_opens_the_callers_own_call_and_no_way_on_to_others(monkeypatch):
    monkeypatch.setattr(queries, "call_for_ticket", lambda ticket: "c1" if ticket == TICKET else None)
    response = client(monkeypatch, call=detail(verdict()), queued=("assessed", None)).get(f"/verdict?ticket={TICKET}")
    assert "Your call" in response.text and "AU-v2-5" in response.text
    assert 'href="/results' not in response.text
    assert response.headers["referrer-policy"] == "no-referrer"  # the ticket never leaves in a Referer
    assert response.headers["cache-control"] == "no-store"


def test_a_ticket_waits_for_its_call_to_arrive(monkeypatch):
    monkeypatch.setattr(queries, "call_for_ticket", lambda ticket: None)
    page = client(monkeypatch).get(f"/verdict?ticket={TICKET}").text
    assert "Not arrived yet" in page and 'http-equiv="refresh"' in page


def test_anything_but_a_ticket_is_refused_before_the_database(monkeypatch):
    def never(ticket):
        raise AssertionError("looked up a malformed ticket")
    monkeypatch.setattr(queries, "call_for_ticket", never)
    for bad in ["", "c1", "' OR 1=1 --", TICKET.upper()]:
        assert client(monkeypatch).get("/verdict", params={"ticket": bad}).status_code == 404
