"""Score saved assessments against the answer key and print the README tables.

A breach is a "fail". Recall asks how many planted breaches were caught; precision asks
how many of the breaches flagged were real. A missed breach is the expensive mistake, so
recall matters most; too many false alarms and reviewers stop trusting the flags.

    uv run evaluate                  # every model saved for prompt v1, plus the re-check set-up
    uv run evaluate --version v2     # the same for prompt v2
    uv run evaluate --version v3     # also calibration, Brier score and the human review table
"""

import argparse
import csv
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from sales_call_qa.toolkit.assess import ASSESSMENTS_DIR, PACK
from sales_call_qa.toolkit.schemas import AssessmentRecord, Verdict

# Dollars per million tokens (input, output), from Anthropic's pricing page, October 2026.
# Check current prices before quoting costs.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-fable-5-2": (8.00, 40.00),  # launched 9 Nov 2026 (Claude Platform release notes)
    # Challengers through OpenRouter. None: no fixed price (a router's depends on the model it
    # picks), so each call's cost is the one OpenRouter reported
    "typesafe/jev-router": None,
}
CHEAP, STRONG = "claude-haiku-5-5", "claude-sonnet-5-5"


def load_labels(name: str = "labels.csv") -> dict[tuple[str, str], Verdict]:
    with open(PACK.data_dir / name) as f:
        return {
            (r["call_id"], r["criterion"]): Verdict(r["expected"])
            for r in csv.DictReader(f)
        }


def load_run(model: str, version: str) -> dict[str, AssessmentRecord]:
    run_dir = ASSESSMENTS_DIR / model / version
    return {
        p.stem: AssessmentRecord.model_validate_json(p.read_text())
        for p in sorted(run_dir.glob("*.json"))
    }


def cost(record: AssessmentRecord, model: str) -> float:
    if record.cost is not None:  # what the provider charged
        return record.cost
    if PRICES[model] is None:
        raise ValueError(f"{record.call_id}: {model} has no fixed price and no reported cost")
    input_price, output_price = PRICES[model]
    return (
        record.input_tokens * input_price + record.output_tokens * output_price
    ) / 1_000_000


@dataclass
class Run:
    """One set-up's verdicts, one record per call, plus what each call cost and took."""

    name: str
    records: dict[str, AssessmentRecord]
    costs: dict[str, float]
    seconds: dict[str, float]


def single_model_run(model: str, version: str) -> Run:
    records = load_run(model, version)
    return Run(
        name=f"{model}, {version}",
        records=records,
        costs={c: cost(r, model) for c, r in records.items()},
        seconds={c: r.seconds for c, r in records.items()},
    )


def recheck_run(cheap: Run, strong: Run, version: str) -> Run:
    """The cheap model checks every call; only the calls it flags go to the strong model,
    whose verdicts then replace the cheap ones. Clean calls never reach the strong model,
    so a breach the cheap model misses is never re-checked: recall shows if that hurts."""
    records, costs, seconds = {}, {}, {}
    for call_id, record in cheap.records.items():
        flagged = any(v.verdict == Verdict.FAIL for v in record.verdicts)
        if flagged and call_id in strong.records:
            records[call_id] = strong.records[call_id]
            costs[call_id] = cheap.costs[call_id] + strong.costs[call_id]
            seconds[call_id] = cheap.seconds[call_id] + strong.seconds[call_id]
        else:
            records[call_id] = record
            costs[call_id] = cheap.costs[call_id]
            seconds[call_id] = cheap.seconds[call_id]
    return Run(f"Haiku → Sonnet re-check, {version}", records, costs, seconds)


@dataclass
class Score:
    caught: int = 0  # planted breaches flagged as fail (true positives)
    missed: int = 0  # planted breaches not flagged (false negatives)
    false_alarms: int = 0  # fails flagged where no breach was planted (false positives)

    @property
    def recall(self) -> float | None:
        planted = self.caught + self.missed
        return self.caught / planted if planted else None

    @property
    def precision(self) -> float | None:
        flagged = self.caught + self.false_alarms
        return self.caught / flagged if flagged else None


def score(
    run: Run, labels: dict[tuple[str, str], Verdict], criterion: str | None = None
) -> Score:
    """Breach-catching score for the whole run, or for one criterion."""
    s = Score()
    for call_id, record in run.records.items():
        for v in record.verdicts:
            if criterion and v.criterion != criterion:
                continue
            planted = labels[(call_id, v.criterion)] == Verdict.FAIL
            flagged = v.verdict == Verdict.FAIL
            if planted and flagged:
                s.caught += 1
            elif planted:
                s.missed += 1
            elif flagged:
                s.false_alarms += 1
    return s


def na_accuracy(run: Run, labels: dict[tuple[str, str], Verdict]) -> float:
    """Of the items that should be n/a, the share marked n/a."""
    expected_na = [
        v.verdict == Verdict.NOT_APPLICABLE
        for call_id, record in run.records.items()
        for v in record.verdicts
        if labels[(call_id, v.criterion)] == Verdict.NOT_APPLICABLE
    ]
    return sum(expected_na) / len(expected_na)


def quotes_found(run: Run) -> float:
    """Share of quotes that passed the evidence check. Market n/a rows have none to check."""
    checked = [
        v.evidence_verified
        for record in run.records.values()
        for v in record.verdicts
        if v.evidence_verified is not None
    ]
    return sum(checked) / len(checked)


def citations(run: Run) -> tuple[int, int]:
    """(citations naming a section the assessor was shown, verdicts that cited one). Like the
    quote check, a citation to a clause that wasn't in force is counted, not hidden."""
    checked = [
        v.citation_verified
        for record in run.records.values()
        for v in record.verdicts
        if v.citation_verified is not None
    ]
    return sum(checked), len(checked)


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """Wilson score interval for a proportion, 95% confidence by default."""
    if n == 0:
        return None
    p = successes / n
    denominator = 1 + z**2 / n
    centre = p + z**2 / (2 * n)
    margin = z * ((p * (1 - p) + z**2 / (4 * n)) / n) ** 0.5
    low = (centre - margin) / denominator
    high = (centre + margin) / denominator
    # Floating-point rounding can land a hair outside 0 to 1 (e.g. 1.0000000000000002 for 5/5)
    return max(0.0, low), min(1.0, high)


def pct(value: float | None) -> str:
    return "–" if value is None else f"{value:.0%}"


def rate(successes: int, n: int) -> str:
    """A rate with its counts and 95% interval, e.g. '83% (38/46, 69–91%)'."""
    interval = wilson(successes, n)
    if interval is None:
        return "–"
    low, high = interval
    return f"{successes / n:.0%} ({successes}/{n}, {low * 100:.0f}–{high:.0%})"


# Confidence bands for the calibration table, low and high both included
BANDS = [(0, 59), (60, 69), (70, 79), (80, 89), (90, 100)]


def confidence_pairs(
    run: Run, labels: dict[tuple[str, str], Verdict]
) -> list[tuple[int, bool]]:
    """(stated confidence, was the verdict right) for every verdict the model gave. Market
    n/a rows were decided by code and runs before v3 have no confidence, so both are left out."""
    return [
        (v.confidence, v.verdict == labels[(call_id, v.criterion)])
        for call_id, record in run.records.items()
        for v in record.verdicts
        if v.confidence is not None
    ]


def calibration(pairs: list[tuple[int, bool]]) -> list[str]:
    """Actual against expected, band by band. Each confidence is the model's own forecast
    that the verdict is right, so a band's expected number right is the sum of them.
    A/E below 1 means overconfident, above 1 underconfident. The interval comes from the
    Wilson interval on the actual rate: if it doesn't include 1, the gap is more than noise."""
    lines = [
        "| Confidence | Verdicts | Expected right | Actually right | A/E (95% interval) |",
        "|---|---|---|---|---|",
    ]
    for low, high in BANDS:
        band = [(c, right) for c, right in pairs if low <= c <= high]
        if not band:
            continue
        expected = sum(c for c, _ in band) / 100
        actual = sum(right for _, right in band)
        n = len(band)
        ci_low, ci_high = wilson(actual, n)
        stated = expected / n  # the band's average stated confidence
        lines.append(
            f"| {low}–{high} | {n} | {expected:.1f} | {rate(actual, n)} "
            f"| {actual / expected:.2f} ({ci_low / stated:.2f}–{ci_high / stated:.2f}) |"
        )
    return lines


def brier(pairs: list[tuple[int, bool]]) -> str:
    """The Brier score: the average squared gap between the forecast (confidence / 100) and
    what happened (1 if the verdict was right, 0 if not). 0 is perfect; lower is better.

    On its own the number is hard to judge, so compare it with a forecaster that knows
    only the overall hit rate and states it for every verdict. Skill above 0 means the
    confidences carry information beyond the average; 1 would be perfect."""
    score = statistics.mean((c / 100 - right) ** 2 for c, right in pairs)
    hit_rate = statistics.mean(right for _, right in pairs)
    baseline = hit_rate * (1 - hit_rate)  # the Brier score of always stating hit_rate
    skill = 1 - score / baseline if baseline else None
    skill_text = "–" if skill is None else f"{skill:.2f}"
    return (
        f"Brier score {score:.3f}. Always stating the average hit rate ({hit_rate:.0%}) "
        f"scores {baseline:.3f}, so the skill score is {skill_text}."
    )


class Graded(NamedTuple):
    """One of the model's verdicts next to the answer key."""

    call_id: str
    criterion: str
    confidence: int
    got: Verdict  # what the model said
    expected: Verdict  # what the answer key says


def review_table(run: Run, labels: dict[tuple[str, str], Verdict]) -> list[str]:
    """What a person reviewing every verdict at or below a confidence threshold would catch,
    and the workload: the verdicts and the calls they'd have to read. The thresholds are
    the band edges, fixed in advance, so none is picked to flatter this data."""
    # One row per verdict the model gave (market n/a rows were decided by code, so not here)
    rows = [
        Graded(
            call_id=call_id,
            criterion=v.criterion,
            confidence=v.confidence,
            got=v.verdict,
            expected=labels[(call_id, v.criterion)],
        )
        for call_id, record in run.records.items()
        for v in record.verdicts
        if v.confidence is not None
    ]
    errors = [r for r in rows if r.got != r.expected]
    # The expensive error: a planted breach the model didn't flag
    missed = [r for r in errors if r.expected == Verdict.FAIL]
    s = score(run, labels)

    lines = [
        "| Review at or below | Verdicts to review | Calls to read | Errors caught | Missed breaches caught | Recall after review |",
        "|---|---|---|---|---|---|",
    ]
    for _, threshold in BANDS[:-1]:  # every band's top edge except 100, which is everything
        reviewed = [r for r in rows if r.confidence <= threshold]
        calls = {r.call_id for r in reviewed}  # a set, so a call counts once
        errors_caught = sum(r in reviewed for r in errors)
        missed_caught = sum(r in reviewed for r in missed)
        planted = s.caught + s.missed
        lines.append(
            f"| {threshold} | {len(reviewed)} of {len(rows)} ({len(reviewed) / len(rows):.0%}) "
            f"| {len(calls)} of {len(run.records)} | {errors_caught} of {len(errors)} "
            f"| {missed_caught} of {len(missed)} | {rate(s.caught + missed_caught, planted)} |"
        )
    return lines


def disagreements(run: Run, labels: dict[tuple[str, str], Verdict]) -> list[str]:
    """Every verdict that differs from the answer key: the ones to read before changing the prompt."""
    lines = []
    for call_id, record in run.records.items():
        for v in record.verdicts:
            expected = labels[(call_id, v.criterion)]
            if v.verdict != expected:
                lines.append(
                    f"| {call_id} | {v.criterion} | {expected} | {v.verdict} | {v.timestamp} | {v.reason} |"
                )
    return lines


def report(runs: list[Run], labels: dict[tuple[str, str], Verdict]) -> str:
    out = [
        "| Run | Calls | Recall | Precision | n/a accuracy | Quotes found | Cost per call | Seconds per call |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for run in runs:
        s = score(run, labels)
        out.append(
            f"| {run.name} | {len(run.records)} | {rate(s.caught, s.caught + s.missed)} "
            f"| {rate(s.caught, s.caught + s.false_alarms)} | {pct(na_accuracy(run, labels))} "
            f"| {pct(quotes_found(run))} | ${statistics.mean(run.costs.values()):.4f} "
            f"| {statistics.median(run.seconds.values()):.1f} |"
        )

    out += [
        "",
        "| Rubric item | "
        + " | ".join(f"Recall ({r.name}) | Precision ({r.name})" for r in runs)
        + " |",
    ]
    out.append("|---|" + "---|---|" * len(runs))
    for criterion in PACK.criteria:
        cells = []
        for run in runs:
            s = score(run, labels, criterion.id)
            cells += [rate(s.caught, s.caught + s.missed), rate(s.caught, s.caught + s.false_alarms)]
        out.append(f"| {criterion.id} | " + " | ".join(cells) + " |")

    # From v4: verdicts that rely on a reference document cite a section of it
    cited = [(run, *citations(run)) for run in runs]
    if any(n for _, _, n in cited):
        out += [
            "",
            "| Run | Verdicts citing a document | Citation names a section in force |",
            "|---|---|---|",
            *[f"| {run.name} | {n} | {rate(ok, n)} |" for run, ok, n in cited],
        ]

    for run in runs:
        pairs = confidence_pairs(run, labels)
        if pairs:  # only prompt v3 onwards asks for a confidence
            out += ["", f"Calibration, {run.name}", "", *calibration(pairs), "", brier(pairs)]
            out += ["", f"Human review of the least confident verdicts, {run.name}", ""]
            out += review_table(run, labels)

    for run in runs:
        lines = disagreements(run, labels)
        out += ["", f"Disagreements with the answer key, {run.name}: {len(lines)}"]
        if lines:
            out += [
                "",
                "| Call | Criterion | Expected | Got | At | Reason |",
                "|---|---|---|---|---|---|",
                *lines,
            ]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Score saved assessments against data/labels.csv."
    )
    parser.add_argument(
        "--labels",
        default="labels.csv",
        help="answer key in the data folder (labels-facts.csv is the key before 12 Nov's corrections)",
    )
    parser.add_argument(
        "--version", default="v1", help="prompt version to score (default v1)"
    )
    args = parser.parse_args()

    labels = load_labels(args.labels)
    runs = {
        model: single_model_run(model, args.version)
        for model in PRICES
        if (ASSESSMENTS_DIR / model / args.version).is_dir()
    }
    if not runs:
        raise SystemExit(
            f"No saved assessments for prompt {args.version} in {ASSESSMENTS_DIR}"
        )
    ordered = list(runs.values())
    if CHEAP in runs and STRONG in runs:
        ordered.append(recheck_run(runs[CHEAP], runs[STRONG], args.version))
    print(report(ordered, labels))


if __name__ == "__main__":
    main()
