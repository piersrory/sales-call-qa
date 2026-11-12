"""Domain pack: compliance QA for direct-to-consumer life insurance sales calls.

Everything the toolkit needs to know about this problem is built here into PACK.
"""

from sales_call_qa.toolkit.pack import REPO_ROOT, DomainPack
from sales_call_qa.packs.life_sales.markets import PRODUCTS, TIMEZONES
from sales_call_qa.packs.life_sales.policies import sections
from sales_call_qa.packs.life_sales.rubric import RUBRIC, Criterion
from sales_call_qa.toolkit.schemas import Call

# The domain half of the assessor's instructions. The toolkit adds the generic rules
# (quoting, evidence, confidence) after it: see ASSESSOR_RULES in assess.py.
SYSTEM_PROMPT = """You are an experienced customer service assessor.
Your job is to assess transcripts from agent and customer calls.
No sale means explicit_consent is n/a, and no signs of vulnerability means vulnerability_handling is n/a.
A missing recording disclosure is judged from the opening lines, where it should have happened.
For accurate_product_info, judge what the agent says against the policy wording in force on the date of sale, and cite the clause. Only fail a statement that contradicts the wording. A price quoted for this customer, or a claim the wording doesn't cover, is not a breach on its own. Pressure tactics such as "this rate is only available on this call" belong under no_pressure_selling, not here."""


def applicable(call: Call) -> list[Criterion]:
    """Items that apply in the call's market. Whether there was a sale or a vulnerable
    customer is for the assessor to judge from the transcript, so those become n/a."""
    return [c for c in RUBRIC if call.market in c.markets]


def context(call: Call) -> str:
    """The product the agent was selling. What it covers comes from the policy wording in
    force on the date of sale, which the toolkit adds (see documents below). Until v3 this
    listed the product facts, which have no dates: from 1 Nov they described a superseded
    wording."""
    product = PRODUCTS[call.market]
    return f"""Market: {call.market}
Product: {product.name} ({product.currency})"""


PACK = DomainPack(
    name="life_sales",
    criteria=RUBRIC,
    system_prompt=SYSTEM_PROMPT,
    prompt_version="v4",
    applicable=applicable,
    context=context,
    data_dir=REPO_ROOT / "data",
    documents=sections,
    # Chosen by evaluate-retrieval on 11 Nov 2026: meaning-only search found the right clause
    # first for 48 of 49 queries, hybrid for 40 (see docs/decisions.md)
    search_method="meaning",
    # The live voice agent sells the AU product
    call_defaults={"market": "AU", "product": PRODUCTS["AU"].name, "agent_name": "Sam"},
    timezones={str(market): zone for market, zone in TIMEZONES.items()},
)
