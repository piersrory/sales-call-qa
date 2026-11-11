import hashlib

import pytest

from sales_call_qa.toolkit.assess import PACK, build_prompt, load_call, system_prompt
from sales_call_qa.toolkit.pack import load_pack

# Fingerprint of the full prompt for the pack's first call, by pack and prompt version. The
# saved results in data/assessments/<model>/<version> are only meaningful if the prompt
# hasn't moved. Run with DOMAIN_PACK=<name> to check another pack.
PROMPT_FINGERPRINTS = {
    "life_sales/v2": "f81b83c4ff1fddafc78b465030a7476dfb6ee8550c46868d6b2ff449759f9d1c",  # kept as a record
    "life_sales/v3": "4124e838afd798538c8a47201d4089493578b803b3e8d427dc2e05f55e5a4cbb",
}


def test_prompt_matches_its_version():
    first_call = sorted((PACK.data_dir / "calls").glob("*.json"))[0].stem
    call = load_call(first_call)
    text = system_prompt() + build_prompt(call, call.turns)
    fingerprint = hashlib.sha256(text.encode()).hexdigest()
    key = f"{PACK.name}/{PACK.prompt_version}"
    expected = PROMPT_FINGERPRINTS.get(key)
    assert expected, (
        f"No fingerprint recorded for {key}. If this is a new pack or version, "
        f'add "{key}": "{fingerprint}" to PROMPT_FINGERPRINTS.'
    )
    assert fingerprint == expected, (
        f"The prompt has changed but prompt_version is still {PACK.prompt_version}. "
        "Bump prompt_version and add the new fingerprint here."
    )


def test_load_pack_defaults_to_life_sales():
    assert load_pack().name == "life_sales"


def test_load_pack_with_an_unknown_name_fails():
    with pytest.raises(ModuleNotFoundError):
        load_pack("no_such_pack")
