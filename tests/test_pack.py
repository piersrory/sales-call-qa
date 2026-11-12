import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from sales_call_qa.toolkit.assess import PACK, build_prompt, load_call, system_prompt
from sales_call_qa.toolkit.pack import date_of_sale, load_pack

# Fingerprint of the full prompt for the pack's first call, by pack and prompt version. The
# saved results in data/assessments/<model>/<version> are only meaningful if the prompt
# hasn't moved. Run with DOMAIN_PACK=<name> to check another pack.
PROMPT_FINGERPRINTS = {
    "life_sales/v2": "f81b83c4ff1fddafc78b465030a7476dfb6ee8550c46868d6b2ff449759f9d1c",  # kept as a record
    "life_sales/v3": "4124e838afd798538c8a47201d4089493578b803b3e8d427dc2e05f55e5a4cbb",  # kept as a record
    "life_sales/v4": "09d7a30632d7471be968dcf383a67a0672d9d5131e49f7c3b47167e5002634cf",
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


def test_the_date_of_sale_is_the_customers_date_not_utcs():
    pack = load_pack("life_sales")
    late_on_31_october = datetime(2026, 10, 31, 23, 30, tzinfo=UTC)
    assert date_of_sale(pack, "AU", late_on_31_october) == date(2026, 11, 1)  # Sydney is ahead
    assert date_of_sale(pack, "UK", late_on_31_october) == date(2026, 10, 31)
    assert date_of_sale(pack, "CA", datetime(2026, 11, 1, 2, 0, tzinfo=UTC)) == date(2026, 10, 31)  # Toronto is behind


def test_so_the_version_in_force_follows_the_customers_date():
    pack = load_pack("life_sales")
    sold_on = date_of_sale(pack, "AU", datetime(2026, 10, 31, 23, 30, tzinfo=UTC))
    clause_5 = [s for s in pack.documents() if s.scope == "AU" and s.number == "5" and s.in_force(sold_on)]
    assert [s.version for s in clause_5] == [2]  # 24 months, not v1's 12


def test_a_pack_without_time_zones_uses_utc():
    pack = replace(load_pack("life_sales"), timezones={})
    assert date_of_sale(pack, "AU", datetime(2026, 10, 31, 23, 30, tzinfo=UTC)) == date(2026, 10, 31)
