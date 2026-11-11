from collections import Counter
from datetime import date

from sales_call_qa.toolkit.pack import Section, load_pack
from sales_call_qa.toolkit.rag import embedding_text, to_vector


def test_the_life_sales_pack_supplies_every_clause_of_every_wording():
    sections = load_pack("life_sales").documents()
    per_document = Counter((s.scope, s.version) for s in sections)
    assert len(per_document) == 8  # 4 markets, 2 versions each
    assert set(per_document.values()) == {10}


def test_exactly_one_version_is_in_force_on_any_date():
    sections = [s for s in load_pack("life_sales").documents() if s.number == "1"]
    for on, version in [(date(2026, 10, 31), 1), (date(2026, 11, 1), 2), (date(2027, 6, 1), 2)]:
        for market in ("AU", "UK", "NZ", "CA"):
            in_force = [s.version for s in sections if s.scope == market and s.in_force(on)]
            assert in_force == [version], (market, on)


def test_the_embedded_text_has_the_context_then_the_clause():
    section = Section("AU", "Acme Life Cover: policy wording", 1, date(2026, 1, 1), None, "5", "Waiting periods", "Only accidental death is covered in the first 12 months.")
    text = embedding_text(section, "From the AU policy: the waiting period.")
    assert text.startswith("From the AU policy")
    assert "5. Waiting periods\nOnly accidental death" in text


def test_vectors_are_written_in_pgvector_form():
    assert to_vector([0.5, -1.0, 2e-05]) == "[0.5,-1.0,2e-05]"
