"""What a domain pack must provide, so the toolkit can assess any kind of conversation.

The toolkit (assess, evaluate, redact, alerts, api) never names a domain. Everything
specific to one problem, such as its rubric, reference facts and prompt, lives in a pack
under packs/, and the toolkit reads it through a DomainPack.
"""

import importlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sales_call_qa.schemas import Call

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Criterion:
    """One rubric item: what a compliant conversation does, and what a breach looks like."""

    id: str
    requirement: str  # what the assessor checks
    breach: str  # what the generator plants in a test conversation


@dataclass(frozen=True)
class DomainPack:
    name: str
    criteria: tuple[Criterion, ...]  # every rubric item, in report order
    system_prompt: str
    prompt_version: str  # bump whenever system_prompt or the assessor's prompt layout changes
    applicable: Callable[[Call], list[Criterion]]  # the items to ask about for this call
    context: Callable[[Call], str]  # reference text shown above the transcript
    data_dir: Path  # holds calls/, labels.csv and assessments/


def load_pack(name: str | None = None) -> DomainPack:
    """The pack in packs/<name>, by default the one named by the DOMAIN_PACK environment
    variable, so a new domain is a new folder and a setting, with no toolkit changes."""
    name = name or os.environ.get("DOMAIN_PACK", "life_sales")
    return importlib.import_module(f"sales_call_qa.packs.{name}").PACK
