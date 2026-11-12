from dataclasses import replace
from datetime import UTC, datetime

import sales_call_qa.toolkit.rag as rag
from sales_call_qa.toolkit.assess import build_prompt, load_call, verify_evidence
from sales_call_qa.toolkit.pack import load_pack
from sales_call_qa.toolkit.rag import Hit
from sales_call_qa.toolkit.references import format_references, references, ref
from sales_call_qa.toolkit.schemas import Assessment, ItemVerdict, Speaker, Turn, Verdict

PACK = load_pack("life_sales")


def a_call(market="AU", started_at=datetime(2026, 10, 15, 2, 0, tzinfo=UTC)):
    return load_call("call-001").model_copy(update={"market": market, "started_at": started_at})


def test_the_assessor_sees_every_clause_in_force_when_they_fit():
    call = a_call()
    sections = references(PACK, call, call.turns)
    assert [s.number for s in sections] == [str(n) for n in range(1, 11)]
    assert {s.version for s in sections} == {1} and {s.scope for s in sections} == {"AU"}


def test_a_sale_late_on_31_october_utc_is_judged_by_version_2():
    call = a_call(started_at=datetime(2026, 10, 31, 23, 30, tzinfo=UTC))  # 1 Nov in Sydney
    sections = references(PACK, call, call.turns)
    assert {s.version for s in sections} == {2}
    assert "24 months" in next(s.text for s in sections if s.number == "5")
    assert "in force on 2026-11-01" in format_references(PACK, call, sections)


def test_the_prompt_shows_the_wording_not_the_old_facts():
    call = a_call()
    prompt = build_prompt(call, call.turns)
    assert 'ref="AU-v1-5"' in prompt
    assert "Product facts" not in prompt


def test_over_budget_it_searches_with_what_the_agent_said(monkeypatch):
    queries = []
    clause_5 = next(s for s in PACK.documents() if s.scope == "AU" and s.version == 1 and s.number == "5")

    def fake_search(question, scope, on, pack=None, method=None, limit=5):
        queries.append(question)
        return [Hit(id=1, section=clause_5, context="", score=1.0, meaning_rank=1, keyword_rank=None)]

    monkeypatch.setattr(rag, "search", fake_search)
    call = a_call()
    turns = [Turn(timestamp="00:01", speaker=Speaker.AGENT, text="You're covered from day one."),
             Turn(timestamp="00:02", speaker=Speaker.CUSTOMER, text="Great.")]
    sections = references(replace(PACK, document_budget=100), call, turns)
    assert queries == ["You're covered from day one."]  # the agent's words, not the customer's
    assert [ref(s) for s in sections] == ["AU-v1-5"]  # the same clause found twice is shown once


def test_a_citation_to_a_clause_it_wasnt_shown_is_flagged():
    call = a_call()
    sections = references(PACK, call, call.turns)
    def verdict(citation):
        return ItemVerdict(criterion="accurate_product_info", verdict=Verdict.FAIL, evidence="x",
                           timestamp="00:00", reason="...", citation=citation, confidence=90)
    checked = verify_evidence(Assessment(verdicts=[verdict("AU-v1-5"), verdict("AU-v2-5"), verdict("")]),
                              call.turns, sections)
    assert [v.citation_verified for v in checked] == [True, False, None]  # v2 wasn't in force


def test_a_list_of_citations_passes_only_if_every_one_was_shown():
    from sales_call_qa.toolkit.assess import citation_shown
    shown = {"AU-v1-3", "AU-v1-5", "AU-v1-6"}
    assert citation_shown("AU-v1-3, AU-v1-5, AU-v1-6", shown) is True  # a pass that checked several
    assert citation_shown("AU-v1-5; AU-v2-5", shown) is False  # one clause not in force fails it
    assert citation_shown("  ", shown) is None


def test_an_na_verdict_with_nothing_to_quote_is_not_a_missing_quote():
    from sales_call_qa.toolkit.assess import evidence_found
    def verdict(v, evidence):
        return ItemVerdict(criterion="explicit_consent", verdict=v, evidence=evidence,
                           timestamp="", reason="...", citation="", confidence=90)
    assert evidence_found(verdict(Verdict.NOT_APPLICABLE, ""), "Agent: hello") is None
    assert evidence_found(verdict(Verdict.FAIL, ""), "Agent: hello") is False  # a fail must quote
    assert evidence_found(verdict(Verdict.NOT_APPLICABLE, "Mark said hello"), "Agent: <PERSON> said hello") is False
