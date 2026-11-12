"""The reference documents the assessor sees for one call: the sections in force on the
call's date of sale, in the customer's time zone.

Two ways to choose them, decided by size:
- If every section in force fits within the pack's budget, the assessor sees all of them.
  Nothing is ranked, so nothing relevant can be left out, and the block is the same for
  every call in a market and version, so prompt caching makes it cheap.
- If not (a full product disclosure statement plus a code of practice, say), it searches
  them with each thing the agent said, and keeps the best matches until the budget is spent.

Either way the date filter comes first, so a superseded clause is never shown. The
assessor cites a section by its ref, and code checks the citation is one it was shown,
just as it checks every quote is in the transcript.
"""

from datetime import date

from sales_call_qa.toolkit.pack import DomainPack, Section, date_of_sale
from sales_call_qa.toolkit.schemas import Call, Speaker, Turn

MATCHES_PER_STATEMENT = 3


def ref(section: Section) -> str:
    """A short, unique name for a section that the assessor can copy, e.g. AU-v1-5."""
    return f"{section.scope}-v{section.version}-{section.number}"


def in_force(pack: DomainPack, call: Call) -> list[Section]:
    """Every section of the call's documents in force on its date of sale."""
    on = date_of_sale(pack, call.market, call.started_at)
    return [s for s in pack.documents() if s.scope == call.market and s.in_force(on)]


def format_section(section: Section) -> str:
    return (
        f'<section ref="{ref(section)}" document="{section.document}" '
        f'title="{section.number}. {section.title}">\n{section.text}\n</section>'
    )


def estimated_tokens(sections: list[Section]) -> int:
    """Roughly four characters per token: close enough to choose between the two ways."""
    return sum(len(format_section(s)) for s in sections) // 4


def searched(pack: DomainPack, call: Call, turns: list[Turn], on: date) -> list[Section]:
    """The sections that best match what the agent said, until the budget is spent. Each
    agent turn is one query: the claims to check are the agent's, not the customer's."""
    from sales_call_qa.toolkit.rag import search  # needs the database, so only when used

    chosen: dict[str, Section] = {}
    for turn in turns:
        if turn.speaker != Speaker.AGENT:
            continue
        for hit in search(turn.text, call.market, on, pack=pack.name, limit=MATCHES_PER_STATEMENT):
            if ref(hit.section) in chosen:
                continue
            if estimated_tokens([*chosen.values(), hit.section]) > pack.document_budget:
                break
            chosen[ref(hit.section)] = hit.section
    return sorted(chosen.values(), key=lambda s: (s.document, s.number))


def references(pack: DomainPack, call: Call, turns: list[Turn]) -> list[Section]:
    """The sections to show the assessor for this call. Empty if the pack has none."""
    sections = in_force(pack, call)
    if estimated_tokens(sections) <= pack.document_budget:
        return sections
    return searched(pack, call, turns, date_of_sale(pack, call.market, call.started_at))


def format_references(pack: DomainPack, call: Call, sections: list[Section]) -> str:
    """The block shown to the assessor, or nothing if there are no sections."""
    if not sections:
        return ""
    on = date_of_sale(pack, call.market, call.started_at)
    body = "\n\n".join(format_section(s) for s in sections)
    return f"""Reference documents in force on {on.isoformat()}, the date of sale:
<documents>
{body}
</documents>"""
