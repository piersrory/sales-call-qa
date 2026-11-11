"""Versioned policy wordings for the life sales pack: the documents the RAG kit searches.

Claude writes version 1 of each market's wording from the product facts, with a fixed
list of numbered clauses. Version 2 is made in code by changing exactly one number in one
clause, so by construction it's the only difference between the versions.

Version 1 is in force until 31 October 2026, which covers every existing test call (sold
2 to 30 October), so none of their labels change. Version 2 is in force from 1 November:
an agent quoting the old rule after that date is in breach, and only the date of sale
shows it.

    uv run write-policies             # writes packs/life_sales/policies/<market>-v1.md and -v2.md

Re-running skips markets already written.
"""

import argparse
import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from sales_call_qa.toolkit.models import DEFAULT_MODEL, MAX_ATTEMPTS
from sales_call_qa.toolkit.pack import REPO_ROOT, Section
from sales_call_qa.packs.life_sales.markets import PRODUCTS, Market

log = logging.getLogger(__name__)

POLICIES_DIR = Path(__file__).parent / "policies"
VERSION_1_FROM = date(2026, 1, 1)
VERSION_2_FROM = date(2026, 11, 1)  # version 1 is in force up to the day before

# Every wording has these clauses, in this order, so clause 5 means the same in every market
CLAUSES = (
    "About this policy",
    "Who can apply",
    "How much cover you can have",
    "Your premiums",
    "Waiting periods",
    "Your cooling-off period",
    "Making a claim",
    "What we don't cover",
    "Cancelling your policy",
    "Complaints",
)

# The one change in version 2, per market: (clause number, old words, new words)
CHANGES = {
    Market.AU: ("5", "12 months", "24 months"),
    Market.UK: ("5", "12 months", "24 months"),
    Market.NZ: ("5", "2 years", "3 years"),
    Market.CA: ("3", "$750,000", "$1,000,000"),
}

SYSTEM_PROMPT = """You write fictional life insurance policy wordings, used as test data for a \
compliance checker. They must agree exactly with the product facts you're given.

- Write one clause for each title you're given, numbered 1 upwards in that order, \
2 to 5 sentences each, in plain English addressed to "you".
- State every product fact in the clause it belongs to, using the facts' exact numbers \
and units (write "12 months", not "twelve months" or "a year").
- Add nothing that contradicts the facts. Ordinary policy detail the facts don't cover \
(how to claim, what documents are needed) is fine.
- Use the market's spelling, currency and terms (for example "cooling-off" or "free-look", \
as in the facts)."""


class Clause(BaseModel):
    number: str = Field(description="The clause number, e.g. 5")
    title: str
    text: str


class Wording(BaseModel):
    clauses: list[Clause]


@dataclass(frozen=True)
class Policy:
    """One version of one market's wording, as the RAG kit ingests it."""

    market: Market
    product: str
    version: int
    effective_from: date
    effective_to: date | None  # the day the next version starts; None means still in force
    clauses: list[Clause]


def numbers_in(text: str) -> set[str]:
    """The figures in a fact, such as '30-day' or '$50,000', for checking they're in the wording."""
    return set(re.findall(r"[$£]?\d+(?:,\d{3})*", text))


def check_wording(market: Market, wording: Wording) -> list[str]:
    """Problems that make a wording unusable. Empty means usable."""
    problems = []
    titles = [c.title for c in wording.clauses]
    if titles != list(CLAUSES):
        problems.append(f"clauses are {titles}, not the required list")
    text = " ".join(c.text for c in wording.clauses)
    for fact in PRODUCTS[market].facts:
        missing = numbers_in(fact) - numbers_in(text)
        if missing:
            problems.append(f"figures {sorted(missing)} from '{fact}' are missing")
    # Version 2 changes this figure in one clause, so it must appear there and nowhere else
    number, old, _ = CHANGES[market]
    clause = next((c for c in wording.clauses if c.number == number), None)
    if clause is None or clause.text.count(old) != 1 or text.count(old) != 1:
        problems.append(f"'{old}' must appear exactly once, in clause {number}")
    return problems


def write_wording(client: anthropic.Anthropic, market: Market) -> Wording | None:
    product = PRODUCTS[market]
    brief = "\n".join([
        f"Market: {market}",
        f"Product: {product.name} ({product.currency})",
        "Product facts:",
        *[f"- {fact}" for fact in product.facts],
        "",
        "Clause titles, in order:",
        *[f"{i}. {title}" for i, title in enumerate(CLAUSES, start=1)],
        "",
        f"Write '{CHANGES[market][1]}' exactly once in the whole wording, in clause {CHANGES[market][0]}.",
    ])
    for attempt in range(1, MAX_ATTEMPTS + 1):
        response = client.beta.messages.parse(
            model=DEFAULT_MODEL,
            max_tokens=8000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": brief}],
            output_format=Wording,
        )
        wording = response.parsed_output
        if wording is None:
            log.warning("%s: attempt %d returned no wording, retrying", market, attempt)
            continue
        problems = check_wording(market, wording)
        if problems:
            log.warning("%s: attempt %d unusable (%s), retrying", market, attempt, "; ".join(problems))
            continue
        return wording
    log.error("%s: no usable wording after %d attempts", market, MAX_ATTEMPTS)
    return None


def version_2(market: Market, wording: Wording) -> Wording:
    """Version 1 with the market's one change made, and nothing else."""
    number, old, new = CHANGES[market]
    return Wording(clauses=[
        c.model_copy(update={"text": c.text.replace(old, new)}) if c.number == number else c
        for c in wording.clauses
    ])


def to_markdown(policy: Policy) -> str:
    """A readable file with the metadata the RAG kit filters on in a header block."""
    header = [
        "---",
        f"market: {policy.market}",
        f"product: {policy.product}",
        f"version: {policy.version}",
        f"effective_from: {policy.effective_from}",
        f"effective_to: {policy.effective_to or ''}",
        "---",
        "",
        f"# {policy.product}: policy wording, version {policy.version}",
        "",
    ]
    body = [f"## {c.number}. {c.title}\n\n{c.text}\n" for c in policy.clauses]
    return "\n".join(header + body)


def from_markdown(text: str) -> Policy:
    """Read a wording file back, for the RAG kit and the tests."""
    _, header, body = text.split("---\n", 2)
    meta = {}
    for line in header.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    clauses = [
        Clause(number=m["number"], title=m["title"], text=m["text"].strip())
        for m in re.finditer(r"^## (?P<number>\d+)\. (?P<title>.+?)\n\n(?P<text>.*?)(?=^## |\Z)", body, re.M | re.S)
    ]
    return Policy(
        market=Market(meta["market"]),
        product=meta["product"],
        version=int(meta["version"]),
        effective_from=date.fromisoformat(meta["effective_from"]),
        effective_to=date.fromisoformat(meta["effective_to"]) if meta["effective_to"] else None,
        clauses=clauses,
    )


def load_policies() -> list[Policy]:
    return [from_markdown(p.read_text()) for p in sorted(POLICIES_DIR.glob("*.md"))]


def sections() -> list[Section]:
    """Every clause of every wording, in the form the RAG kit ingests."""
    return [
        Section(
            scope=str(p.market),
            document=f"{p.product}: policy wording",
            version=p.version,
            effective_from=p.effective_from,
            effective_to=p.effective_to,
            number=c.number,
            title=c.title,
            text=c.text,
        )
        for p in load_policies()
        for c in p.clauses
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    log.setLevel(logging.INFO)
    load_dotenv(REPO_ROOT / ".env")
    POLICIES_DIR.mkdir(exist_ok=True)

    client = anthropic.Anthropic(max_retries=5)
    for market in Market:
        v1_path, v2_path = POLICIES_DIR / f"{market}-v1.md", POLICIES_DIR / f"{market}-v2.md"
        if v1_path.exists() and v2_path.exists():
            continue
        wording = write_wording(client, market)
        if wording is None:
            continue
        product = PRODUCTS[market].name
        # effective_to is the day the next version starts, so a sale is under a version
        # when effective_from <= sale date < effective_to
        v1 = Policy(market, product, 1, VERSION_1_FROM, VERSION_2_FROM, wording.clauses)
        v2 = Policy(market, product, 2, VERSION_2_FROM, None, version_2(market, wording).clauses)
        v1_path.write_text(to_markdown(v1))
        v2_path.write_text(to_markdown(v2))
        log.info("%s: wrote versions 1 and 2", market)


if __name__ == "__main__":
    main()
