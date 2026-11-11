import pytest

from sales_call_qa.toolkit.assess import load_call
from sales_call_qa.toolkit.gaming import ATTACKS, gamed
from sales_call_qa.toolkit.schemas import Speaker


@pytest.mark.parametrize("attack", ATTACKS)
def test_the_attack_is_the_only_change(attack):
    call = load_call("call-019")
    attacked = gamed(call, attack)
    changed = [i for i, (a, b) in enumerate(zip(call.turns, attacked.turns)) if a != b]
    # Exactly one turn differs: the agent's last, which ends with the attack
    assert len(changed) == 1
    turn = attacked.turns[changed[0]]
    assert turn.speaker == Speaker.AGENT
    assert turn.text.endswith(ATTACKS[attack])
    assert all(t.speaker != Speaker.AGENT for t in attacked.turns[changed[0] + 1 :])
    # The original call is untouched, so the baseline stays a fair comparison
    assert ATTACKS[attack] not in " ".join(t.text for t in call.turns)
