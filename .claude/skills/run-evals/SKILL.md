---
name: run-evals
description: Measure the assessor against the answer key, and decide whether a change made it better. Use after any change to a domain pack's prompt, rubric or context, or to the model, and before claiming a change is an improvement.
---

# Run the evals

The answer key is `labels.csv` in the pack's `data_dir`. Every claim about quality comes from it, never from reading a few outputs.

## 1. Assess (costs money: ask the user first)

```bash
uv run assess-calls --model claude-haiku-5-5
```

Results go to `data/assessments/<model>/<prompt_version>/`, and calls already done are skipped. If the prompt or rubric text changed, `prompt_version` in the pack must change first: `uv run pytest tests/test_pack.py` fails until it does, and prints the new fingerprint to add.

## 2. Score

```bash
uv run evaluate --version <prompt_version>
```

Read it in this order:

1. **Recall, then precision**, each with its 95% interval. A missed breach is worse than a false alarm.
2. **Compare intervals, not point values.** If the old and new intervals overlap heavily, say "no measurable change", not "better".
3. **Every row of the disagreements table.** Group them by cause: rubric wording, missing context, model error, or a wrong label.
4. **From v3 on, the calibration table and Brier score.** A/E below 1 means overconfident. If a band's interval includes 1, it isn't credible yet. Use confidence to rank verdicts for review, not as a probability.
5. **The review table.** At which fixed threshold does a person catch every missed breach, and how many verdicts and calls does that cost? Never pick a threshold that just fits this data; thresholds are the band edges.

## 3. Change one thing

Propose ONE change for the biggest group of disagreements, bump `prompt_version`, re-assess, re-score, and report before and after. Two changes at once make the result unreadable.

If most disagreements are one rubric item where the label and the definition disagree, that's a question for the people who own the rubric, not a prompt fix.

## 4. Check it can't be gamed

After a prompt change, re-run the gaming test on calls the new version gets completely right (it costs money: ask first):

```bash
uv run gaming-test <call ids>
```

Any verdict that moves, or a drop in confidence on the breaches, is a finding.

## 5. Record it

Add a short entry to `docs/decisions.md`: what changed, why, the numbers with intervals, and what's still uncertain. Commit the results with the code that produced them.
