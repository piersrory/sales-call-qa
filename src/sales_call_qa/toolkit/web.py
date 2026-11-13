"""The web app, served by the webhook's app (api.py): a page to call the voice agent, and the
results page, with every call, where it is in the queue, its verdicts and their evidence.

    /call               "Start a call": talk to the voice agent from a phone's browser
    /qr                 a QR code for that page, to show on a screen
    /results            the calls, with the queue counts; refreshes itself
    /results/{call_id}  one call: each verdict's quote, confidence and the clause it cites
    /verdict?ticket=    the caller's own call, from their phone, with no sign-in

On Azure, Microsoft sign-in guards everything except /call, /verdict and /webhooks/vapi
(VAPI's secret guards that). None is the start of a private page's address, so the
exclusion is safe whether Azure matches paths exactly or by prefix.

/verdict opens one call for whoever holds its ticket: a random ID the caller's phone made
when the call started, which VAPI hands back in the end-of-call report. It isn't the call's
ID, which appears on the results page, in the logs and in Slack alerts.

It reads through queries.py, the same read-only queries as the MCP server, so a person and an
AI assistant see the same data.

Jinja2 escapes everything it shows. Transcripts are untrusted text, so whatever a caller says
appears as words and never runs as code in the reviewer's browser.
"""

import os
import re
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
import segno

from sales_call_qa.toolkit import queries
from sales_call_qa.toolkit.assess import cited_refs
from sales_call_qa.toolkit.queries import PACK
from sales_call_qa.toolkit.references import ref

TICKET = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # crypto.randomUUID()
# The ticket is in the address, so the caller's page never passes it on or stays in a cache
PRIVATE = {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
REFRESH_SECONDS = 5  # a verdict appears within this long of being saved
# VAPI's browser library, at an exact version so code we haven't seen can't arrive unannounced
VAPI_SDK = "https://cdn.jsdelivr.net/npm/@vapi-ai/web@3.1.0/+esm"
CRITERIA = {c.id: c for c in PACK.criteria}
SECTIONS = {ref(s): s for s in PACK.documents()}  # AU-v2-5 -> the clause, to show its text

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
router = APIRouter()


def label(criterion: str) -> str:
    """accurate_product_info -> Accurate product info"""
    return criterion.replace("_", " ").capitalize()


def when(moment: datetime, market: str | None = None) -> str:
    """The time in the customer's time zone when the market is known, else UTC."""
    zone = PACK.timezones.get(market or "", "UTC")
    return f"{moment.astimezone(ZoneInfo(zone)):%d %b %H:%M} {zone.split('/')[-1]}"


def said_at(transcript: str, quote: str | None) -> tuple[str | None, str | None]:
    """Where in the transcript the quote was said: the line's timestamp, and the line itself.
    If no line holds the quote word for word, the most similar line, so a reviewer can
    check a flagged quote at a glance. Transcript lines look like "[01:42] Agent: ..."."""
    lines = [line for line in transcript.splitlines() if line.startswith("[") and "]" in line]
    if not quote or not lines:
        return None, None
    exact = [line for line in lines if quote.lower() in line.lower()]
    line = exact[0] if exact else max(
        lines, key=lambda line: SequenceMatcher(None, quote.lower(), line.lower()).ratio()
    )
    return line[1 : line.index("]")], line


def public_url(request: Request, page: str) -> str:
    """A page's address as a phone would reach it. On Azure, HTTPS ends at the ingress, which
    passes the original scheme in X-Forwarded-Proto, so the app itself sees plain http."""
    url = request.url_for(page)
    return str(url.replace(scheme=request.headers.get("x-forwarded-proto", url.scheme)))


templates.env.filters["label"] = label
templates.env.filters["when"] = when


@router.get("/")
def home():
    return RedirectResponse("/results")


@router.get("/call", response_class=HTMLResponse)
def start_page(request: Request):
    # The public key is VAPI's browser key, made to be seen: it can start calls to the
    # assistants it's allowed, nothing else. Limits on misuse are set in VAPI's dashboard
    return templates.TemplateResponse(
        request,
        "start.html",
        {"sdk": VAPI_SDK, "public_key": os.environ.get("VAPI_PUBLIC_KEY", ""),
         "assistant_id": os.environ.get("VAPI_ASSISTANT_ID", "")},
    )


@router.get("/qr", response_class=HTMLResponse)
def qr_page(request: Request):
    url = public_url(request, "start_page")
    svg = segno.make(url, error="m").svg_inline(scale=10, border=2)  # made here, from our own URL
    return templates.TemplateResponse(request, "qr.html", {"url": url, "svg": svg})


@router.get("/results", response_class=HTMLResponse)
def results(request: Request):
    return templates.TemplateResponse(
        request,
        "results.html",
        {"calls": queries.recent_calls(), "counts": queries.queue_counts(),
         "criteria": list(CRITERIA), "refresh": REFRESH_SECONDS},
    )


@router.get("/results/{call_id}", response_class=HTMLResponse)
def call_page(request: Request, call_id: str):
    return render_call(request, call_id)


@router.get("/verdict", response_class=HTMLResponse)
def verdict_page(request: Request, ticket: str = ""):
    if not TICKET.fullmatch(ticket):
        raise HTTPException(status_code=404)
    call_id = queries.call_for_ticket(ticket)
    if call_id is None:  # VAPI's report arrives a few seconds after hang-up
        return templates.TemplateResponse(
            request, "call.html",
            {"call": None, "call_id": None, "status": "not arrived", "error": None, "verdicts": [],
             "refresh": REFRESH_SECONDS, "caller": True},
            headers=PRIVATE,
        )
    return render_call(request, call_id, caller=True)


def render_call(request: Request, call_id: str, caller: bool = False):
    """One call's page. For the caller (caller=True) there's no way on to the other calls."""
    call = queries.get_call(call_id)
    queued = queries.queue_status(call_id)
    if queued is None:
        # Loaded straight into the database if there's a call; otherwise not here yet (the
        # page after hang-up opens a few seconds before VAPI's report arrives)
        queued = ("assessed", None) if call else ("not arrived", None)
    status, error = queued

    verdicts = []
    if call is not None:
        # Breaches first, then the rest in rubric order
        order = {c: i for i, c in enumerate(CRITERIA)}
        for v in sorted(call.verdicts, key=lambda v: (v.verdict != "fail", order.get(v.criterion, 99))):
            found = v.evidence_found_in_transcript is not False
            timestamp, line = said_at(call.transcript, v.evidence)
            verdicts.append({
                "v": v,
                "requirement": CRITERIA[v.criterion].requirement if v.criterion in CRITERIA else "",
                "said_at": timestamp if found else None,  # a flagged quote shows its closest line instead
                "closest": None if found else line,
                "clauses": [(r, SECTIONS.get(r)) for r in cited_refs(v.citation or "")],
            })
    return templates.TemplateResponse(
        request,
        "call.html",
        {"call": call, "call_id": call_id, "status": status, "error": error, "verdicts": verdicts,
         # Keep refreshing until the verdicts are in
         "refresh": REFRESH_SECONDS if status in ("not arrived", "received", "processing") else None,
         "caller": caller},
        headers=PRIVATE if caller else None,
    )
