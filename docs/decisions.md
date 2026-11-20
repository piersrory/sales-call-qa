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

## 2026-11-11: Versioned policy wordings, and RAG ingest in the toolkit

**Decision.** The life sales pack has a policy wording per market, in two versions. Opus writes version 1 from the product facts with ten fixed clauses. Version 2 is made in code by changing one figure in one clause, in force from 1 Nov 2026. A version is in force from `effective_from` up to, not including, `effective_to`. The toolkit's `rag.py` ingests any pack's documents as `Section`s: Haiku writes a sentence placing each section in its document, `text-embedding-3-small` embeds that sentence with the section, and the rows go into `document_sections` (pgvector plus a keyword column Postgres generates from the text).

**Why version 1 runs to 31 Oct.** Every test call was sold in October, so none of the 40 calls' labels change. The new version only matters for calls sold from 1 November, and only the date of sale shows which wording applies.

**Why `text-embedding-3-small`.** The same model is served by OpenAI, OpenRouter and Azure OpenAI, so moving to Azure needs no re-embedding. The client reads `OPENAI_BASE_URL`, so changing provider is configuration.

**What the checks can't see.** `check_wording` proves no fact's figures were dropped. It can't prove nothing was added: the Canadian wording added a two-year suicide exclusion that isn't in the facts. It's realistic and contradicts nothing, so it stays, but a human read caught it, not the code.

**Honest scale point.** Each wording is about two pages, so putting the whole in-force wording in the prompt would work today. RAG earns its place with long documents and many versions, which is why it's built as a toolkit part rather than a life sales feature.

## 2026-11-11: The toolkit in its own folder

**Decision.** The code is now `toolkit/` (works for any conversation) and `packs/life_sales/` (everything about life insurance). `pack.py`, which describes what a pack must provide, moved into `toolkit/`. The call generator moved into the pack, because it's full of life sales detail (agent names, markets, planted breaches). The Claude settings it shared with the assessor moved to `toolkit/models.py`. `vapi.py` no longer imports the markets: a pack's `call_defaults` say what a live call is when its metadata doesn't.

**Why.** The folder layout now says what the code does: the toolkit imports nothing from a pack except through `load_pack`, which a grep can check.

## 2026-11-11: Meaning-only search for life sales, chosen by a retrieval eval

**Decision.** The life sales pack searches its policy wordings by meaning only (`search_method="meaning"`). Keyword and hybrid search stay in the toolkit for packs that search exact identifiers.

**Evidence.** `evaluate-retrieval` scores 49 queries, each with a date of sale and the clauses that answer it, against a random-guess baseline (hit@1 11%):

| Queries | Keywords | Meaning | Hybrid |
|---|---|---|---|
| 32 customer questions | 56% | 97% | 72% |
| 17 agent claims, written before any results | 94% | 100% | 100% |
| Version check: the top clause quotes the figure in force (12) | 9 | 12 | 10 |

On the customer questions, hybrid was wrong where meaning was right 8 times, and never the reverse: an exact McNemar p of about 0.008.

**Why hybrid lost.** Customers don't use the policy's words ("payout" vs "cover amount", "money back" vs "refund"), and the keyword ranking matched filler words ("get older") and words in every clause ("life insurance"). Reciprocal rank fusion gives that noisy ranking an equal vote, so one accidental match can outvote the right answer. BM25 would down-weight words common to every clause, but it isn't in Postgres's built-in search or on Azure's managed Postgres.

**What does the compliance work.** Every outdated-rule claim ("for the first 12 months…" on 15 Nov) was matched to the version in force under all three methods, because the date filter runs before ranking. The superseded clause is never a candidate.

**Not tuned.** This chose between three fixed methods. No fusion weights were fitted to these queries, which would repeat the in-sample problem the review threshold has.

## 2026-11-11: An MCP server over the QA data

**Decision.** `toolkit/mcp_server.py` serves three tools on the official Python SDK (v2, the 2026-07-28 spec): `search_documents`, `search_calls` and `get_call`. It runs over stdio for Claude Code (registered in `.mcp.json`) and as stateless streamable HTTP for a deployed server.

**Why read-only, three ways over.** The database connection is set read-only, so Postgres refuses writes. Every query is fixed and parameterised, so the assistant filters but never writes SQL. And the tools carry the protocol's `readOnlyHint`, so any client can show they don't change anything. Results are capped, and transcripts are the redacted ones.

**Why stateless.** Under the 2026-07-28 spec every request stands alone, so any replica can answer it. That suits Azure Container Apps scaling out.

**Audit.** Each tool call is logged with what it returned (to stderr, because stdout carries the protocol in stdio mode), so it's clear afterwards what the assistant was shown.

## 2026-11-12: The date of sale is the customer's date, not UTC's

**Found by.** The MCP demo on 11 Nov. Call start times are stored in UTC, and the in-force filter compared documents with the UTC date. call-001 started at 23:52 UTC on 28 Oct, which was already 29 Oct in Sydney. Mid-month that makes no difference. But a call at 23:30 UTC on 31 Oct was made on 1 Nov in Sydney, under version 2, and would have been judged against version 1.

**Decision.** The pack declares each market's time zone (`timezones`), because which zone applies is domain knowledge. The toolkit's `date_of_sale()` converts the start time to that zone, or UTC if the pack doesn't say. The MCP server returns `date_of_sale` on every call, so the assistant searches with it instead of working it out from a UTC timestamp. The `sold_from` and `sold_before` filters use it too.

**The rule is written twice.** It's in Python (`date_of_sale`) and in SQL (`AT TIME ZONE` with the pack's zones), so the date filter can run inside the query. Both use IANA zone names, so daylight saving is handled the same way. The tests pin the boundary cases: Sydney ahead of UTC, Toronto behind, and AU clause 5 switching to version 2 for a sale late on 31 Oct UTC.

## 2026-11-12: Prompt v4: the assessor judges against the wording in force, and cites it

**Problem.** Up to v3, `accurate_product_info` was judged against five product facts per market with no dates. They matched version 1 of each wording. From 1 Nov, version 2 changed one figure per market, so for a call made after that date v3 would fail an agent who gave the new figure and pass one who gave the old figure.

**Decision.** The facts leave the prompt. The toolkit (`toolkit/references.py`) shows the assessor the sections in force on the call's local date of sale. Each verdict names the section it relied on in a new `citation` field, and code checks the citation names a section the assessor was shown (`citation_verified`), just as it checks quotes.

**All of it, or search: chosen by size.** If the sections in force fit in the pack's `document_budget` (20,000 tokens by default), the assessor sees all of them. Nothing is ranked, so nothing relevant can be left out, and the block is identical for every call in a market and version, so it caches well. Above the budget (a full disclosure statement plus a code of practice), it searches with each agent statement and keeps the best matches until the budget is spent. The agent-claim queries in the retrieval eval found the right clause first every time with meaning search. Life sales is about 1,100 tokens per wording, so it takes the first path. The search path is unit-tested, but no pack runs it yet.

**What to watch in the eval.** The wording has ten clauses against five facts, so claims that used to fall outside the facts can now be judged. That could catch real breaches or add false alarms, so compare precision as well as recall with v3.

## 2026-11-12: Two answer-key corrections, and fairer quote and citation checks

**What v4 found.** It failed call-002 (UK) and call-009 (AU) on `accurate_product_info` for saying when the cooling-off period starts. The answer key said pass. The product facts the calls were generated from say only "30-day cooling-off with a full refund", but the wording generator added a start date, and a different one per market. The UK wording says it starts on the day the customer receives the documents. The AU wording says it starts on the date the policy begins. The agents in these two calls each gave the other market's rule. The key was written against the facts, so it couldn't see this.

**Guarding against fitting the key to the model.** The rule came first: the key judges what agents say against the wording in force, as v4 does. It was then applied by checking every agent statement about when cooling-off starts in all 40 calls, not only the two v4 flagged. call-014 (UK) and call-027 (CA) state their market's rule correctly and stay pass. call-004 (NZ) gives no start date and stays pass. The original key is kept as `data/labels-facts.csv`, and `evaluate --labels` scores against either.

**Checker fixes, rerun on every saved run with `assess-calls --recheck`.** Neither fix calls the API.
- **Citations.** A citation can list several refs (a pass that checked four clauses), and every one must be a section the assessor was shown. One wrong ref still fails it.
- **Quotes.** An n/a verdict with no quote now counts as nothing to check, not as a quote not found. Invented names and edited quotes stay flagged.

**Results, Haiku 5.5, corrected key:**

| | v3 (facts) | v4 (wording in force) |
|---|---|---|
| Recall | 92% (37/40) | 100% (40/40) |
| Precision | 86% (37/43) | 87% (40/46) |
| accurate_product_info recall | 5/7 | 7/7 |
| Citations naming a section in force | n/a | 40/40 |
| Quotes found | 97% | 95% |
| Brier score | 0.036 | 0.035 |
| Brier score of always stating the hit rate (95% v3, 97% v4) | 0.046 | 0.033 |
| Skill score: 1 − model ÷ that | 0.21 | −0.06 |

v3 passed both cooling-off breaches confidently (88 and 78), so reviewing its lowest-confidence verdicts would never have found them. On the old key, v4's recall gain (38/38 against 37/38) was run-to-run noise on `vulnerability_handling`, not the wording.

**Calibration got no better.** v4's Brier score is about the same as v3's. But v4 is right more often (97%), so a flat 97% is a harder baseline, and v4's confidences don't beat it. Below 70 confidence, 62% of v4's verdicts are right (15/24), against 40% for v3 (8/20): v4 hedges on answers it got right. All 243 of v4's verdicts at 80 or above are right. `vulnerability_handling` is still most of the errors.

## 2026-11-12: A queue in Postgres, so no call is lost

**Problem.** The webhook replied to VAPI and then assessed the call in a background task in the same process. Container Apps stops and starts containers freely (scaling to zero, restarts, deploys). If that happened during an assessment, the call stayed `received` for ever, and nothing noticed.

**Decision.** `raw_events` is the queue. The webhook saves the payload and replies, nothing else, so once VAPI gets its 200 the call is in the database. A separate worker (`uv run worker`):
- claims the oldest waiting call with `FOR UPDATE SKIP LOCKED`, so any number of workers can run without two taking the same call
- saves the verdicts and marks the call `assessed` in one transaction
- on a failure, records the error and retries after a growing wait, then marks the call `failed` after three attempts
- reclaims a call left `processing` for more than 10 minutes by a worker that died

**At least once, made safe.** A call can be assessed twice if a worker dies after assessing it but before committing. The second save is ignored (`ON CONFLICT DO NOTHING`), so the only cost is the repeated API call.

**Why Postgres, not a queue service.** It's already the system of record, so the queue is backed up with the data, and the state of every call is one query away. "Received against assessed" is the proof that every call was checked. At much higher volumes, a dedicated queue such as Azure Service Bus would take over the hand-off, with the same rules.

## 2026-11-12: One container image, three commands

**Decision.** One `Dockerfile` builds the image that every part of the deployed system runs, each with its own command: the webhook (`uvicorn`, the default), the worker (`uv run worker`) and the MCP server (`uv run mcp-server --http`). Dependencies are installed in their own layer, before the code, so changing the code doesn't reinstall the 440 MB spaCy model. The app runs as a non-root user. `.dockerignore` keeps out `.env`, `data/` (transcripts and raw payloads), the tests and git history. The running system needs none of them, because the policy wordings live in the pack's code.

**Memory.** Presidio's analyzer now loads on the first redaction, not at import. The webhook never redacts, so it stays at about 150 MB, while the worker reaches about 825 MB once it has redacted something. That lets the webhook run on the smallest Container Apps size, with the worker on 2 GB.

**Built for amd64.** Container Apps runs amd64 machines, and a Mac with Apple Silicon builds arm64 images by default, which wouldn't run there. `az acr build` would build on Azure, but the trial subscription blocks it, so the image is cross-built with `docker buildx build --platform linux/amd64` and pushed. Production would build in CI.

## 2026-11-13: A web app to make a call and see its verdicts

**Decision.** The webhook's FastAPI app also serves the web app (`web.py`), rather than a separate front end:
- `/call` starts a call to the voice agent from a phone's browser, and `/qr` shows a QR code for it
- `/results` lists the calls newest first, with the queue counts
- `/results/{call_id}` shows each verdict's quote, when it was said, the confidence and the cited clause's text

It's server-rendered HTML that refreshes itself every 5 seconds, so there's no front-end build and nothing to keep in step with the API.

**One set of queries.** The page and the MCP server read through the same read-only queries (`queries.py`), so a person and an AI assistant see the same verdicts. Both connect read-only, and both give up after 5 seconds: a firewall that drops the connection otherwise left a page loading for minutes.

**Transcripts are untrusted.** Jinja2 escapes everything the page shows, and live captions are set as text, never HTML. Whatever a caller says can't run as code in a reviewer's browser.

**A flagged quote shows the closest line.** Haiku's v4 quote of call-002's recording disclosure changed one word ("we" became "I"), so the quote check flagged it. The check stays strict, but the page shows the most similar transcript line beside a flagged quote, so a reviewer can confirm it at a glance.

**VAPI's web library at an exact version** (3.1.0, through jsDelivr), so code we haven't seen can't arrive unannounced. jsDelivr wraps the package, so the class is the default export's `default`. Getting that wrong left a button that did nothing. The button now stays disabled until the library has loaded, and says so if it fails.

**Sign-in.** Container Apps' built-in authentication puts Microsoft sign-in in front of everything, for accounts in my own directory only. The exceptions are `/call`, for visitors' phones, and `/webhooks/vapi`, which VAPI's secret guards. Azure doesn't document whether its exclusions match exactly or by prefix. Neither open path starts a private page's address, so it's safe either way. After deploying, curl confirmed it: `/results`, `/qr` and `/` redirect a browser to sign-in, `/callx` is refused, `/call` is open, and the webhook without the secret gets our own 401.

**The caller sees their own verdict.** Only accounts in my directory can sign in, so a visitor trying it on their phone couldn't. Opening sign-in to any Microsoft account would show everyone every transcript, and a corporate directory may block an unapproved app anyway. Instead, the call page makes a random ticket (`crypto.randomUUID()`) when the call starts and sends it to VAPI as `assistantOverrides.metadata`. VAPI returns it in the end-of-call report, and after hang-up the phone links to `/verdict?ticket=…`, which opens that one call, with no way on to the others. The ticket isn't the call's ID, which is on the results page, in the logs and in Slack. Anything that isn't a well-formed ticket is refused before the database is asked, and the page sends `Referrer-Policy: no-referrer` and `Cache-Control: no-store`, because the ticket is in its address. `/verdict` joins the sign-in exclusions.

**Found on the way.**
- **Enabling sign-in restarted the webhook.** For about a minute it answered 503, so a call ending then would never have been queued. A nightly reconcile against VAPI's call list would catch such a call. Until then, no configuration changes on a demo day.
- **The demo runs off the laptop.** Testing from a laptop on a restrictive network, the gateway reset the Postgres connection and the public IP kept changing. The demo runs entirely in Azure, so neither matters.

## 2026-11-13: Fable 5.2 as a challenger, and any OpenRouter model behind the same interface

**Fable 5.2 against Haiku 5.5 (prompt v4, corrected key).** Fable caught 39 of 40 breaches with no false alarms; Haiku caught 40 with 6. Fable cost $0.11 a call against $0.0018 (61 times), and took 15 seconds against 11. Its miss was call-002's cooling-off timing, which it called "slightly loose… but does not contradict" the wording: the subtle breach the original answer key also missed. Its confidence beat the always-the-hit-rate baseline slightly (Brier 0.019 against 0.020, skill 0.05; Haiku −0.06).

**Cheap first, expensive as a second opinion.** All six of Haiku's false alarms were on `vulnerability_handling` and `no_pressure_selling`, the two rules that need judgement, and Fable raised none there. Taking Fable's verdict only where Haiku flagged one of those two rules (13 calls) gives 40/40 with no false alarms, at about $0.04 a call, on the saved verdicts with no new API calls. The two rules were chosen by looking at these 40 calls, so this is a hypothesis for new calls, not a result. v1's version, Sonnet re-checking every Haiku flag, lost a breach; this asks only about the judgement calls.

**The rubric question didn't go away.** Both models disagree with the key on whether a mild money worry or a recent diagnosis is a vulnerability signal at all. Fable answers "pass" where the key says "n/a", which no longer counts as a false alarm, but it's the same disagreement. Compliance needs to settle it in the rubric.

**OpenRouter adapter.** A model named `vendor/model` goes to OpenRouter (`openrouter.py`) with the same system prompt, the same Pydantic schema, sent as a strict JSON schema with `require_parameters` so only providers that enforce it are used, and `max_tokens`. The reply comes back in the shape the assessor reads from Claude's, so retries, the quote and citation checks and the eval are unchanged. Two things are recorded that Anthropic's API doesn't need: the model that actually answered (TypeSafe's Jev Router picks a model per request) and OpenRouter's reported cost (a router has no fixed price), which the eval uses when a model has no entry in `PRICES`. With real data, sending transcripts through OpenRouter needs the same data-residency check as any supplier.

**Jev Router's run.** 40/40 caught, 3 false alarms (precision 93%), n/a accuracy 97%, Brier 0.009 against a 0.010 baseline (skill 0.09), $0.045 and 24 seconds a call, $1.81 in all. The recorded models show 7 models from 3 companies judged the 40 calls (Gemini 4 Carbon 19, Gemini 4 Hydrogen 7, GPT-6.1 Sol 5, Fable 5.2 4, Sonnet 5.5 3, Opus 5.5 1, GPT-6 Astra 1). Not chosen as the assessor: a compliance verdict needs a judge that can be named and re-run, and a router's choice can change without notice. Nor does the run rank the models it used: each judged different calls, chosen by the router, so the comparison is confounded (Gemini 4 Carbon: 19 calls, no errors, but none of the borderline calls; Sonnet 5.5: 3 calls, 2 errors, including the hardest). Its picks are a shortlist; each would sit the same 40 calls before one is pinned. Carbon averaged 50 seconds a call, fine for a nightly batch, not for a live demo. One of its false alarms failed a statement the wording doesn't mention ("the full amount"), against the rule to fail only contradictions; it came from Sonnet 5.5.

The first Jev call also exposed a logging bug: an n/a with an empty quote (nothing to check, `None`) was warned about as a quote not found (`False`). The saved records were right; the warning now checks `is False`.

## 2026-11-13: A nightly check against VAPI's call list

**Problem.** Switching sign-in on restarted the webhook, and for about a minute it answered 503. A call that ended then would never have been queued, and nothing would have noticed.

**Decision.** `uv run reconcile` asks VAPI's API for the voice agent's calls from the last two days (`GET /call`, filtered by assistant). A call that has ended, more than 10 minutes ago, and isn't in `raw_events` is rebuilt as the end-of-call report VAPI would have sent and queued, with `"recovered": "reconcile"` so the audit trail shows it didn't come through the webhook. A test checks that a rebuilt call reads exactly like the same call delivered to the webhook. A call queued meanwhile is left alone, so it's safe to run any time. It runs as a scheduled Container Apps job at 03:00 Sydney, with VAPI's private key from Key Vault.

