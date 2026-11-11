"""What a domain pack must provide, so the toolkit can assess any kind of conversation.

The toolkit (assess, evaluate, redact, alerts, api) never names a domain. Everything
specific to one problem, such as its rubric, reference facts and prompt, lives in a pack
under packs/, and the toolkit reads it through a DomainPack.
"""

import importlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from sales_call_qa.toolkit.schemas import Call

REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class Criterion:
    """One rubric item: what a compliant conversation does, and what a breach looks like."""

    id: str
    requirement: str  # what the assessor checks
    breach: str  # what the generator plants in a test conversation


@dataclass(frozen=True)
class Section:
    """One searchable piece of a reference document, such as one clause of a policy wording.

    Documents have versions, each in force from effective_from up to, but not including,
    effective_to, so a search can find the wording that applied on the date of a sale.
    """

    scope: str  # what the document applies to, such as a market
    document: str  # its title
    version: int
    effective_from: date
    effective_to: date | None  # the day the next version starts; None means still in force
    number: str
    title: str
    text: str

    def in_force(self, on: date) -> bool:
        return self.effective_from <= on and (self.effective_to is None or on < self.effective_to)


@dataclass(frozen=True)
class DomainPack:
    name: str
    criteria: tuple[Criterion, ...]  # every rubric item, in report order
    system_prompt: str
    prompt_version: str  # bump whenever system_prompt or the assessor's prompt layout changes
    applicable: Callable[[Call], list[Criterion]]  # the items to ask about for this call
    context: Callable[[Call], str]  # reference text shown above the transcript
    data_dir: Path  # holds calls/, labels.csv and assessments/
    # Reference documents for the RAG kit. The default, list, returns an empty list: no documents
    documents: Callable[[], list[Section]] = list
    # How the RAG kit searches the documents: keywords, meaning or hybrid. Choose it with
    # evaluate-retrieval on queries like the real ones, not by default
    search_method: str = "hybrid"
    # What a live call is assumed to be when its metadata doesn't say, e.g. {"market": "AU"}
    call_defaults: dict[str, str] = field(default_factory=dict)


def load_pack(name: str | None = None) -> DomainPack:
    """The pack in packs/<name>, by default the one named by the DOMAIN_PACK environment
    variable, so a new domain is a new folder and a setting, with no toolkit changes."""
    name = name or os.environ.get("DOMAIN_PACK", "life_sales")
    return importlib.import_module(f"sales_call_qa.packs.{name}").PACK
