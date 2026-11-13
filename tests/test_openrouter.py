import asyncio
from types import SimpleNamespace

import openai
import pytest

from sales_call_qa.toolkit import evaluate, openrouter
from sales_call_qa.toolkit.schemas import Assessment, AssessmentRecord

USAGE = SimpleNamespace(prompt_tokens=5000, completion_tokens=900, cost=0.0123)


def fake_client(monkeypatch, respond):
    """OpenRouter replaced by a function, so nothing leaves the machine."""
    sent = {}

    async def parse(**request):
        sent.update(request)
        return respond()

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)))
    monkeypatch.setattr(openrouter, "client", lambda: fake)
    return sent


def ask():
    return asyncio.run(openrouter.parse("typesafe/jev-router", "system", "prompt", Assessment, max_tokens=8000))


def test_only_vendor_slash_model_names_go_to_openrouter():
    assert openrouter.is_openrouter("typesafe/jev-router")
    assert not openrouter.is_openrouter("claude-haiku-5-5")


def test_the_reply_reads_like_claudes_with_the_model_that_answered_and_its_cost(monkeypatch):
    assessment = Assessment(verdicts=[])
    sent = fake_client(monkeypatch, lambda: SimpleNamespace(
        model="vendor/the-model-the-router-chose",
        usage=USAGE,
        choices=[SimpleNamespace(message=SimpleNamespace(parsed=assessment, refusal=None))],
    ))
    response = ask()
    assert response.parsed_output is assessment and response.stop_reason == "end_turn"
    assert response.model == "vendor/the-model-the-router-chose"  # not the router's name
    assert (response.usage.input_tokens, response.usage.output_tokens, response.usage.cost) == (5000, 900, 0.0123)
    # The same schema, enforced: only providers that support it, and the cost reported
    assert sent["response_format"] is Assessment
    assert sent["extra_body"]["provider"]["require_parameters"] is True
    assert sent["extra_body"]["usage"]["include"] is True


def test_a_cut_off_reply_is_retried_like_claudes(monkeypatch):
    def cut_off():
        raise openai.LengthFinishReasonError(completion=SimpleNamespace(usage=USAGE))
    fake_client(monkeypatch, cut_off)
    response = ask()
    assert response.stop_reason == "max_tokens" and response.parsed_output is None


def test_a_reported_cost_is_used_and_a_router_without_one_is_an_error():
    record = AssessmentRecord(call_id="c1", model="m", prompt_version="v4", input_tokens=1, output_tokens=1,
                              cost=0.02, seconds=1, verdicts=[])
    assert evaluate.cost(record, "typesafe/jev-router") == 0.02
    with pytest.raises(ValueError):
        evaluate.cost(record.model_copy(update={"cost": None}), "typesafe/jev-router")
