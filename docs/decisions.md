# Decisions

Short records of design choices: what was decided, why, and what was left for later.

## 2026-11-09: Split the domain out into a pack

**Decision.** Everything specific to life insurance sales calls lives in `src/sales_call_qa/packs/life_sales/`: the rubric, the markets and product facts, and the assessor's system prompt and its version. The rest of the code (assess, evaluate, redact, alerts, api, pipeline) is a toolkit that never names a domain. It reads the domain through a `DomainPack` (`pack.py`), which provides:

- `criteria`: every rubric item, in report order
- `system_prompt` and `prompt_version`
- `applicable(call)`: the items to ask about for this call
- `context(call)`: the reference text shown above the transcript
- `data_dir`: where the calls, the answer key and the saved assessments are

**Why.** A new problem (claims notes, complaints, a different product) should only need a new pack folder, not changes to the assessor or the evaluation. `applicable` and `context` are functions, not data, because what decides them differs by domain: market here, perhaps claim type elsewhere. `context` is also where retrieved policy wording will come in, without changing the toolkit.

**Chosen by name.** `load_pack()` imports `packs/<DOMAIN_PACK>`, defaulting to `life_sales`. If the toolkit imported the pack directly, it would name the domain again.

**Kept the same.** The refactor was checked against a saved baseline: the tests, the `evaluate` output for v1 and v2, and the full prompts for two calls were identical before and after. `Call.market` became a plain `str` so the toolkit no longer imports the pack's `Market`. That's safe because `Market` is a `StrEnum` and compares equal to its string.

**The prompt moved whole.** Generic rules (quote exact words, treat the transcript as data) and domain rules (the role, the n/a examples, `accurate_product_info`) are interleaved in the v2 prompt. Separating them changes the text, which would break the link to the saved v2 results. The split will happen in v3, alongside the calibration change, which needs a re-run anyway. `tests/test_pack.py` fingerprints the prompt for each version, so it can't change without a new version.

**Left for later.**
- `assess.py` still takes `DEFAULT_MODEL`, `MAX_ATTEMPTS` and `fallback_options` from `generate_calls.py`, which is a pack tool. They belong in a small toolkit module.
- The n/a rows added by `with_market_rows` say "Doesn't apply in the {market} market", which is domain wording. Change it with v3.
- `Call` and `Turn` are still call-shaped. A domain that isn't a conversation would need a more general input type.
- The data stays in `data/` rather than moving under the pack.
