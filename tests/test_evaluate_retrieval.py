from pytest import approx

from sales_call_qa.toolkit.evaluate_retrieval import first_right, hits, load_questions, mrr, random_guess
from sales_call_qa.toolkit.pack import load_pack


def test_the_first_right_section_counts_and_any_right_answer_will_do():
    assert first_right(["3", "5", "8"], frozenset({"5"})) == 2
    assert first_right(["3", "9", "1"], frozenset({"1", "9"})) == 2
    assert first_right(["3", "4"], frozenset({"5"})) is None


def test_hit_rates_and_mrr():
    positions = [1, 2, None, 4]
    assert hits(positions, 1) == 1
    assert hits(positions, 3) == 2
    assert mrr(positions) == approx((1 + 1 / 2 + 0 + 1 / 4) / 4)


def test_a_random_guess_among_ten_sections():
    hit_1, hit_3, expected_rr = random_guess(10, 1)
    assert hit_1 == approx(0.1)
    assert hit_3 == approx(0.3)
    assert expected_rr == approx(sum(1 / i for i in range(1, 11)) / 10)  # each position equally likely


def test_two_right_answers_make_a_random_guess_luckier():
    hit_1, hit_3, _ = random_guess(10, 2)
    assert hit_1 == approx(0.2)
    assert hit_3 == approx(1 - (8 * 7 * 6) / (10 * 9 * 8))  # not both missed from the top 3


def test_every_question_names_real_sections():
    questions = load_questions(load_pack("life_sales").data_dir / "retrieval_questions.csv")
    numbers = {s.number for s in load_pack("life_sales").documents()}
    assert len(questions) == 49
    assert {q.kind for q in questions} == {"customer", "agent"}
    assert all(q.expected <= numbers for q in questions)
