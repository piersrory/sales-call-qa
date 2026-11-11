from datetime import date

from sales_call_qa.packs.life_sales.markets import Market
from sales_call_qa.packs.life_sales.policies import (
    CLAUSES,
    Clause,
    Policy,
    Wording,
    check_wording,
    from_markdown,
    to_markdown,
    version_2,
)

# A made-up AU wording that states every AU fact, with "12 months" once, in clause 5
AU_TEXTS = {
    "3": "You can choose cover from $50,000 to $1,000,000.",
    "2": "There's no medical exam. We ask a few health questions.",
    "5": "Only accidental death is covered in the first 12 months.",
    "4": "Premiums are stepped, so they rise each year.",
    "6": "You have a 30-day cooling-off period with a full refund.",
}


def au_wording() -> Wording:
    return Wording(clauses=[
        Clause(number=str(i), title=title, text=AU_TEXTS.get(str(i), "Ordinary policy detail."))
        for i, title in enumerate(CLAUSES, start=1)
    ])


def test_a_good_wording_passes():
    assert check_wording(Market.AU, au_wording()) == []


def test_a_missing_fact_is_caught():
    wording = au_wording()
    wording.clauses[5].text = "You can cancel and get a refund."  # the 30-day period is gone
    assert any("30" in p for p in check_wording(Market.AU, wording))


def test_the_changing_figure_must_appear_only_once():
    wording = au_wording()
    wording.clauses[7].text = "Suicide in the first 12 months isn't covered."  # a second "12 months"
    assert any("exactly once" in p for p in check_wording(Market.AU, wording))


def test_version_2_changes_one_clause_and_nothing_else():
    v1 = au_wording()
    v2 = version_2(Market.AU, v1)
    changed = [(a, b) for a, b in zip(v1.clauses, v2.clauses) if a != b]
    assert len(changed) == 1
    old, new = changed[0]
    assert old.number == "5"
    assert new.text == old.text.replace("12 months", "24 months")


def test_a_wording_file_reads_back_as_written():
    policy = Policy(Market.AU, "Acme Life Cover", 1, date(2026, 1, 1), date(2026, 11, 1), au_wording().clauses)
    assert from_markdown(to_markdown(policy)) == policy
    still_in_force = Policy(Market.AU, "Acme Life Cover", 2, date(2026, 11, 1), None, au_wording().clauses)
    assert from_markdown(to_markdown(still_in_force)) == still_in_force
