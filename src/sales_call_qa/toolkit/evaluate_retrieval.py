"""How well the RAG kit's search finds the right section, measured against an answer key:
queries with a date of sale and the sections that answer them.

    uv run evaluate-retrieval      # reads retrieval_questions.csv in the pack's data folder

Queries come in two kinds, reported separately because they behave differently:
- customer: a question in a customer's own words, which rarely match the document's
- agent: a claim an agent made on a call, as the assessor will search for it when
  checking the claim. Agents tend to use the document's own terms.

Three ways of searching are scored on the same queries, so the table shows what each one
adds: keywords only, meaning only, and the two fused. The baseline is a random guess: with
10 sections in force, it's right first time 10% of the time.

The version check: a query with a must_contain phrase (a figure version 2 changed) passes
if the top result quotes the figure in force on its date of sale.
"""

import argparse
import csv
from dataclasses import dataclass
from datetime import date
from math import comb
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from sales_call_qa.toolkit.evaluate import rate
from sales_call_qa.toolkit.pack import REPO_ROOT, load_pack
from sales_call_qa.toolkit.rag import IN_FORCE, METHODS, database_url, embed, ordered, rankings


@dataclass(frozen=True)
class Question:
    question: str
    kind: str  # customer or agent
    scope: str
    on: date  # the date of sale
    expected: frozenset[str]  # numbers of the sections that answer it; any of them counts
    must_contain: str  # words the top result must include on this date; '' means no check


@dataclass(frozen=True)
class Result:
    question: Question
    numbers: dict[str, list[str]]  # for each method, the section numbers it returned, best first
    top_text: dict[str, str]  # for each method, the text of its first result ('' if none)
    baseline: tuple[float, float, float]  # a random guess's hit@1, hit@3 and reciprocal rank

    def position(self, method: str) -> int | None:
        return first_right(self.numbers[method], self.question.expected)


def load_questions(path: Path) -> list[Question]:
    with path.open() as f:
        return [
            Question(
                question=row["question"],
                kind=row["kind"],
                scope=row["scope"],
                on=date.fromisoformat(row["on"]),
                expected=frozenset(row["expected"].split("|")),
                must_contain=row["must_contain"],
            )
            for row in csv.DictReader(f)
        ]


def first_right(numbers: list[str], expected: frozenset[str]) -> int | None:
    """The position, counting from 1, of the first section that answers the question.
    None if the search didn't return one at all."""
    return next((i for i, number in enumerate(numbers, start=1) if number in expected), None)


def hits(positions: list[int | None], k: int) -> int:
    """How many questions had a right section in the top k."""
    return sum(1 for p in positions if p is not None and p <= k)


def mrr(positions: list[int | None]) -> float:
    """Mean reciprocal rank: 1 for a right section first, 1/2 for second, 0 for not found.
    Unlike hit@k it rewards the right section being nearer the top."""
    return sum(1 / p for p in positions if p is not None) / len(positions)


def random_guess(n: int, right: int) -> tuple[float, float, float]:
    """What shuffling n sections would score when `right` of them answer the question:
    the chance of a right one first, the chance of one in the top 3, and the expected
    reciprocal rank (the chance the first right one is at position i, times 1/i)."""
    hit_1 = right / n
    hit_3 = 1 - comb(n - right, 3) / comb(n, 3)
    expected_rr = sum(comb(n - i, right - 1) / comb(n, right) / i for i in range(1, n + 1))
    return hit_1, hit_3, expected_rr


def run(pack_name: str, questions: list[Question]) -> list[Result]:
    """Search for every question each way. One embedding request covers them all."""
    vectors = embed([q.question for q in questions])
    results = []
    with psycopg.connect(database_url()) as conn:
        rows = conn.execute("SELECT id, number, body FROM document_sections WHERE pack = %s", (pack_name,))
        sections = {id_: (number, body) for id_, number, body in rows}
        for q, vector in zip(questions, vectors, strict=True):
            by_meaning, by_keyword = rankings(conn, q.question, vector, q.scope, q.on, pack_name)
            ids = {method: ordered(by_meaning, by_keyword, method) for method in METHODS}
            in_force = conn.execute(
                f"SELECT count(*) FROM document_sections WHERE {IN_FORCE}",
                {"pack": pack_name, "scope": q.scope, "on": q.on},
            ).fetchone()[0]
            results.append(Result(
                question=q,
                numbers={m: [sections[i][0] for i in ids[m]] for m in METHODS},
                top_text={m: sections[ids[m][0]][1] if ids[m] else "" for m in METHODS},
                baseline=random_guess(in_force, len(q.expected)),
            ))
    return results


def scores_table(results: list[Result]) -> str:
    n = len(results)
    lines = ["| Search | Right section first (hit@1) | In the top 3 (hit@3) | MRR |", "|---|---|---|---|"]
    hit_1, hit_3, rr = (sum(r.baseline[i] for r in results) / n for i in range(3))
    lines.append(f"| Random guess | {hit_1:.0%} | {hit_3:.0%} | {rr:.2f} |")
    for method in METHODS:
        p = [r.position(method) for r in results]
        lines.append(f"| {method} | {rate(hits(p, 1), n)} | {rate(hits(p, 3), n)} | {mrr(p):.2f} |")
    return "\n".join(lines)


def version_table(results: list[Result]) -> str:
    checked = [r for r in results if r.question.must_contain]
    lines = [
        "| Query | Date of sale | Must quote | " + " | ".join(METHODS) + " |",
        "|---|---|---|" + "---|" * len(METHODS),
    ]
    for r in checked:
        q = r.question
        marks = ["yes" if q.must_contain in r.top_text[m] else "**no**" for m in METHODS]
        lines.append(f"| {q.scope}: {q.question} | {q.on} | {q.must_contain} | " + " | ".join(marks) + " |")
    totals = [sum(r.question.must_contain in r.top_text[m] for r in checked) for m in METHODS]
    lines.append(f"| **Passed** | | | " + " | ".join(f"{t}/{len(checked)}" for t in totals) + " |")
    return "\n".join(lines)


def misses(results: list[Result], method: str) -> list[str]:
    return [
        f"- {r.question.kind}, {r.question.scope}: \"{r.question.question}\" wanted "
        f"{'/'.join(sorted(r.question.expected))}, got {', '.join(r.numbers[method][:3]) or 'nothing'}"
        for r in results
        if r.position(method) != 1
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pack", help="the domain pack (default: DOMAIN_PACK, or life_sales)")
    args = parser.parse_args()
    load_dotenv(REPO_ROOT / ".env")

    pack = load_pack(args.pack)
    results = run(pack.name, load_questions(pack.data_dir / "retrieval_questions.csv"))

    for kind in ("customer", "agent"):
        subset = [r for r in results if r.question.kind == kind]
        print(f"\n### {kind.capitalize()} queries ({len(subset)})\n\n{scores_table(subset)}")
    print(f"\n### All queries ({len(results)})\n\n{scores_table(results)}")
    print(f"\n### Version check\n\n{version_table(results)}")
    for method in METHODS:
        found = misses(results, method)
        print(f"\n### {method}: {len(found)} misses (right section not first)\n")
        print("\n".join(found) or "None")


if __name__ == "__main__":
    main()
