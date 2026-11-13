"""Data shapes shared by the generator and, later, the assessor."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class Speaker(StrEnum):
    AGENT = "Agent"
    CUSTOMER = "Customer"


class Verdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NOT_APPLICABLE = "n/a"


class Turn(BaseModel):
    timestamp: str = Field(description="Time since the call started, as mm:ss")
    speaker: Speaker
    text: str


class Dialogue(BaseModel):
    """What Claude writes: only the turns of the call."""

    turns: list[Turn]


class Call(BaseModel):
    """One call as a phone system would hand it over: metadata and turns, no labels."""

    call_id: str
    market: str  # the pack decides what markets exist, e.g. "AU"
    agent_id: str
    agent_name: str
    customer_name: str
    product: str
    started_at: datetime
    turns: list[Turn]

    def transcript(self) -> str:
        return "\n".join(f"[{t.timestamp}] {t.speaker}: {t.text}" for t in self.turns)


class ItemVerdict(BaseModel):
    criterion: str  # rubric item id, e.g. "recording_disclosure"
    verdict: Verdict  # pass, fail or n/a
    evidence: str  # exact words from the transcript
    timestamp: str  # mm:ss of the evidence
    reason: str  # one sentence
    citation: str = Field(
        description="The ref of the reference section the verdict relies on, or empty if none"
    )
    # After the reason, so the model weighs the evidence before saying how sure it is
    confidence: int = Field(
        description="How likely the verdict is to be correct, from 0 to 100"
    )


class Assessment(BaseModel):
    verdicts: list[ItemVerdict]


class CheckedVerdict(ItemVerdict):
    """A verdict as saved: what Claude said, plus whether code found its evidence in the
    transcript. Kept separate from ItemVerdict so Claude is never asked to mark its own work."""

    evidence_verified: (
        bool | None
    )  # None when there's no evidence to check (market n/a rows)
    # None for market n/a rows (code, not the model, decided those) and runs before v3
    confidence: int | None = None
    # Empty for runs before v4, which had no documents to cite
    citation: str = ""
    # Whether the citation names a section the assessor was shown: None when it cites none
    citation_verified: bool | None = None


class AssessmentRecord(BaseModel):
    """What gets saved for each assessed call: the verdicts plus how they were produced,
    so runs with different models or prompt versions can be compared on accuracy and cost."""

    call_id: str
    model: str  # the model that answered, which can differ from the one asked if it fell back
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost: float | None = None  # USD, when the provider reports it; otherwise priced from tokens
    seconds: float
    verdicts: list[CheckedVerdict]  # one per rubric criterion, in rubric order
