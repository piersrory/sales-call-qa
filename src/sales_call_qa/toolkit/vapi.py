"""Turn VAPI's end-of-call report into the Call the assessor understands."""

from datetime import datetime

from sales_call_qa.toolkit.pack import load_pack
from sales_call_qa.toolkit.schemas import Call, Speaker, Turn

# Who said it. Other roles (the system prompt, tool calls) aren't part of the conversation.
SPEAKERS = {"bot": Speaker.AGENT, "user": Speaker.CUSTOMER}


def mmss(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 60:02d}:{whole % 60:02d}"


def call_id_of(payload: dict) -> str:
    """The call's ID, without parsing the rest, so the webhook can queue even a payload
    the worker will fail to read (and record why)."""
    call = payload["message"]["call"]
    return (call.get("metadata") or {}).get("call_id", call["id"])


def call_from_vapi(payload: dict) -> Call:
    message = payload["message"]
    # Replayed test calls say which market, product, agent and customer they're from in
    # the call's metadata. A live call from the voice agent doesn't, so the pack's
    # defaults fill the gaps (for life_sales: the AU product and its agent).
    meta = {**load_pack().call_defaults, **(message["call"].get("metadata") or {})}
    return Call(
        call_id=call_id_of(payload),
        market=meta["market"],
        agent_id=meta.get("agent_id", "vapi"),
        agent_name=meta.get("agent_name", "Agent"),
        customer_name=meta.get("customer_name", ""),  # unknown on a live call
        product=meta["product"],
        started_at=datetime.fromisoformat(message["startedAt"]),
        turns=[
            Turn(
                timestamp=mmss(m["secondsFromStart"]),
                speaker=SPEAKERS[m["role"]],
                text=m["message"],
            )
            for m in message["artifact"]["messages"]
            if m["role"] in SPEAKERS
        ],
    )
