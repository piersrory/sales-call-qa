"""Tell a person about a possible breach within seconds, in Slack. If n8n is set up, also hand
it every assessed call, so a workflow the operations team can see and change decides who else
gets told and where it's logged. The verdicts themselves stay here, in tested Python."""

import os

import httpx

from sales_call_qa.toolkit.schemas import AssessmentRecord, Verdict


def breach_message(record: AssessmentRecord) -> str | None:
    """One message per call listing every failed item with its evidence, or None if it's clean."""
    fails = [v for v in record.verdicts if v.verdict == Verdict.FAIL]
    if not fails:
        return None
    lines = [f"Possible breach on {record.call_id}:"]
    for v in fails:
        unchecked = (
            "" if v.evidence_verified else " _(quote not found in the transcript)_"
        )
        lines.append(
            f"• *{v.criterion}* at {v.timestamp}: {v.reason}\n> {v.evidence}{unchecked}"
        )
    return "\n".join(lines)


async def alert(record: AssessmentRecord) -> None:
    url = os.environ.get("SLACK_WEBHOOK_URL")
    message = breach_message(record)
    if not url or message is None:
        return  # no Slack set up, or nothing to report
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(url, json={"text": message})
        response.raise_for_status()


def n8n_request(record: AssessmentRecord) -> tuple[str, dict, dict] | None:
    """The URL, headers and body to send to n8n, or None if N8N_WEBHOOK_URL isn't set.
    Every call goes, breach or not: filtering is the workflow's job. The shared secret goes
    in a header, never in the URL, the same as VAPI's webhook to us."""
    url = os.environ.get("N8N_WEBHOOK_URL")
    if not url:
        return None
    secret = os.environ.get("N8N_WEBHOOK_SECRET")
    headers = {"X-QA-Secret": secret} if secret else {}
    return url, headers, record.model_dump(mode="json")


async def hand_off(record: AssessmentRecord) -> None:
    request = n8n_request(record)
    if request is None:
        return  # no n8n set up
    url, headers, body = request
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(url, headers=headers, json=body)
        response.raise_for_status()
