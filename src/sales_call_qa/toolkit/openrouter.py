"""Ask a model from another provider, through OpenRouter, for the same assessment Claude
gives, so a challenger can be measured against the champion with the same prompt, the same
schema, the same code checks and the same eval kit.

A model named in OpenRouter's vendor/model form (typesafe/jev-router) comes here; a Claude
model name goes to Anthropic as before. The reply is returned in the shape the assessor
reads from Claude's (parsed_output, stop_reason, model, usage), so nothing after the call
knows which provider answered.

Two things OpenRouter adds, both recorded:
- the model that actually answered, which a router chooses per request;
- the request's actual cost, since a router's price depends on what it chose.

Needs OPENROUTER_API_KEY. The transcripts it sends are the redacted ones, but they leave
Anthropic for OpenRouter and whichever provider it routes to, so with real data that route
needs the same data-residency check as any other supplier.
"""

import os
from functools import cache
from types import SimpleNamespace

import openai
from pydantic import BaseModel

BASE_URL = "https://openrouter.ai/api/v1"


def is_openrouter(model: str) -> bool:
    """OpenRouter names models vendor/model; Anthropic's names have no slash."""
    return "/" in model


@cache
def client() -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(base_url=BASE_URL, api_key=os.environ["OPENROUTER_API_KEY"], max_retries=5)


def reply(parsed, stop_reason: str, model: str, usage) -> SimpleNamespace:
    """The parts of a Claude reply the assessor reads."""
    return SimpleNamespace(
        parsed_output=parsed,
        stop_reason=stop_reason,
        model=model,
        usage=SimpleNamespace(
            input_tokens=getattr(usage, "prompt_tokens", 0),
            output_tokens=getattr(usage, "completion_tokens", 0),
            cost=getattr(usage, "cost", None),  # OpenRouter's charge in USD, when it says
        ),
    )


async def parse(model: str, system: str, prompt: str, schema: type[BaseModel], max_tokens: int) -> SimpleNamespace:
    """One structured assessment from an OpenRouter model, as the assessor reads Claude's."""
    try:
        completion = await client().chat.completions.parse(
            model=model,
            max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            response_format=schema,  # the same Pydantic schema, sent as a strict JSON schema
            extra_body={
                "usage": {"include": True},  # report the actual cost
                "provider": {"require_parameters": True},  # only providers that enforce the schema
            },
        )
    except openai.LengthFinishReasonError as e:  # cut off, as Claude's max_tokens
        return reply(None, "max_tokens", model, e.completion.usage)
    except openai.ContentFilterFinishReasonError:
        return reply(None, "refusal", model, None)

    message = completion.choices[0].message
    stop = "refusal" if message.refusal else "end_turn"
    return reply(message.parsed, stop, completion.model, completion.usage)
