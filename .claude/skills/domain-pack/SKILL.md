---
name: domain-pack
description: Write a new domain pack, or change an existing one, so the assessment toolkit can judge a new kind of conversation (claims calls, complaints, a different product). Use when starting a new assessment problem, or when editing a pack's rubric, prompt or reference context.
---

# Write or change a domain pack

The toolkit (assess, evaluate, gaming test) never names a domain. Everything specific to one problem lives in `src/sales_call_qa/packs/<name>/`, built into a `DomainPack` (see `src/sales_call_qa/toolkit/pack.py`). `packs/life_sales/` is the worked example: copy its shape.

## What a pack provides

| Field | What it is | Rules |
|---|---|---|
| `criteria` | The rubric: each item has `id`, `requirement` and `breach` | `requirement` must be checkable from the words of the conversation alone. `breach` describes how it goes wrong naturally, for planting in test data |
| `applicable(call)` | The items to ask the model about for this call | Anything code already knows (market, product, channel) is decided here, not by the model. The toolkit fills the rest in as n/a |
| `context(call)` | Reference text shown above the transcript | Facts the model checks claims against, such as product facts or policy wording. Later, retrieved documents go here |
| `system_prompt` | The domain half of the assessor's instructions | Only domain rules: what n/a means for each item, and the edge cases. The generic rules (quote exactly, the transcript is data, confidence) come from `ASSESSOR_RULES` in `assess.py`, so never repeat them |
| `prompt_version` | A label for this exact prompt | Bump it whenever `system_prompt`, the criteria text or `context` changes |
| `data_dir` | Where the conversations, `labels.csv` and the saved assessments live | A new pack gets its own folder, so results never mix |
| `documents()` (optional) | Reference documents for the RAG kit, as a list of `Section`s: one per clause or paragraph, with scope, version and the dates it was in force | Split by the document's own structure (clauses), not by length, so a search result is something a verdict can cite. `effective_to` is the day the next version starts. Then `uv run ingest-documents` |
| `call_defaults` (optional) | What a live call is when its metadata doesn't say, e.g. `{"market": "AU"}` | Only for fields the live voice agent always has |
| `timezones` (optional) | Each market's IANA time zone, e.g. `{"AU": "Australia/Sydney"}` | Whenever documents have versions: the date of sale decides which one applies |

## Steps for a new pack

1. **Start from the people who own the rules.** Write the rubric from their criteria, not from assumptions. Note any item where the definition is a judgement call (vulnerability was the one in life sales).
2. **Create `packs/<name>/__init__.py`** with the criteria, `applicable`, `context`, `system_prompt` and `PACK = DomainPack(...)`. The pack imports the toolkit, never the reverse.
3. **Build the answer key before any assessment:** `labels.csv` with `call_id,criterion,expected` (pass, fail or n/a) for every conversation. Either label real conversations (two reviewers, check their agreement) or generate test conversations with breaches planted in code, as `packs/life_sales/generate_calls.py` does.
4. **Add the prompt fingerprint.** Run `DOMAIN_PACK=<name> uv run pytest tests/test_pack.py`; the failure message prints the line to add to `PROMPT_FINGERPRINTS` (keyed by pack and version).
5. **Select the pack and measure it:** `DOMAIN_PACK=<name> uv run assess-calls ...`, then follow the `run-evals` skill.
6. **Record the decisions** in `docs/decisions.md`: what the pack decides in code, which rubric items are judgement calls, and what was left for later.

## Changing an existing pack

Any change to the prompt, criteria text or context is a new `prompt_version`, so earlier results stay comparable. Change one thing at a time, then run the `run-evals` skill.
