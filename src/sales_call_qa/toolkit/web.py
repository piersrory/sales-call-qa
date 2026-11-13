"""The results page: every call newest first, where it is in the queue and its verdicts, and
each call's evidence. Served by the webhook's app (api.py).

    /results            the calls, with the queue counts; refreshes itself
    /results/{call_id}  one call: each verdict's quote, confidence and the clause it cites

It reads through queries.py, the same read-only queries as the MCP server, so a person and an
AI assistant see the same data.

Jinja2 escapes everything it shows. Transcripts are untrusted text, so whatever a caller says
appears as words and never runs as code in the reviewer's browser.
"""

from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from sales_call_qa.toolkit import queries
from sales_call_qa.toolkit.assess import cited_refs
from sales_call_qa.toolkit.queries import PACK
from sales_call_qa.toolkit.references import ref

REFRESH_SECONDS = 5  # a verdict appears within this long of being saved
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


templates.env.filters["label"] = label
templates.env.filters["when"] = when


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
    call = queries.get_call(call_id)
    queued = queries.queue_status(call_id)
    if call is None and queued is None:
        raise HTTPException(status_code=404)
    status, error = queued or ("assessed", None)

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
         "refresh": REFRESH_SECONDS if status in ("received", "processing") else None},
    )
