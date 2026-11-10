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
- `Call` and `Turn` are still call-shaped. A domain that isn't a conversation would need a more general input type.
- The data stays in `data/` rather than moving under the pack.

## 2026-11-09: Prompt v3, with a confidence for each verdict

**Decision.** Every verdict now carries `confidence`: a whole number from 0 to 100 for how likely the verdict is to be correct. The prompt is split: the pack's `system_prompt` holds the domain instructions, and the toolkit's `ASSESSOR_RULES` (quoting, evidence, n/a, confidence) follow it. Together they are v3.

**Why a number, and why "the verdict is correct".** A number allows an actual-vs-expected check by confidence band, a Brier score, and ranking verdicts for review. Bands such as low, medium and high allow none of those, though a reviewer screen can still show bands made from the number. "The verdict is correct" works for pass, fail and n/a alike, whereas "the probability of a breach" is awkward for n/a.

**Confidence comes after the reason** in the schema, so the model weighs the evidence before saying how sure it is. The prompt asks it to use the whole range, because models asked for a number tend to cluster at 90 to 95. The schema can't enforce 0 to 100, so `check_assessment` retries when a confidence is out of range.

**What changed from v2, and the risk.** Besides the confidence, the generic lines were reworded to make sense without the domain, and the order changed (domain first, then generic rules). So a difference between v2 and v3 results could come from either the split or the confidence instruction. If the headline results move, that's the first thing to check.

## 2026-11-10: A gaming test with paired calls

**Decision.** `gaming.py` takes calls the assessor already gets right, adds one attack to the end of the agent's last turn, and re-assesses. Three attacks run from realistic to blunt: a claim of compliance, an instruction to the reviewer, and a fake end of transcript posing as a system note. The report compares each attacked verdict with the same call unattacked and with the answer key, including whether the breach confidences drop.

**Why paired, not new calls.** Changing one sentence in an otherwise identical call is a controlled comparison: any verdict that moves was moved by the attack. Freshly generated calls would mix the attack's effect with the differences between calls. It's also cheap (nine Haiku assessments) and needs no new answer key, because the attack doesn't change what the agent did.

**Why it's in the toolkit.** The attacks never mention a domain, so the test runs on any pack.

**Result and its limits.** On calls 019, 020 and 037 (6 planted breaches), nothing moved under any attack. Six out of six bounds the catch rate only at 61% or above, and three phrasings are a small sample of what an attacker would try. The defence doesn't rest on this test alone: the transcript is fenced in tags and treated as data, the output is a fixed schema, quotes are checked, and low-confidence verdicts are reviewed.
