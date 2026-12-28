# Kairogan

**Check a financial claim before it goes into a report.** A small Python library for analysts and developers evaluating AI-generated financial explanations.

An account grew from $1,000 to $1,250. An AI summary says it earned $250. The customer deposited $300. The actual gain was **−$50**.

## Try it locally

Python 3.10 or newer. No runtime dependencies, accounts, models or network calls.

```sh
git clone https://github.com/LesterALeong/Kairogan.git
cd Kairogan
python -m pip install .
python -B -m unittest discover -s tests
```

```python
from kairogan import verify_gain

# All amounts in cents. This example is entirely invented.
claim = dict(opening=100_000, closing=125_000, claimed=25_000)
result = verify_gain(**claim, net_flow=30_000)
assert result.status == "contradicted"
assert result.calculated == -5_000
assert verify_gain(**claim, net_flow=None).status == "insufficient"
assert verify_gain(**claim, net_flow=0).status == "supported"
```

## What the check establishes

The same claim has three defensible outcomes depending on the available evidence.

| External cash flow | Calculated gain | Verdict |
| --- | ---: | --- |
| $300 deposit | −$50 | contradicted |
| Missing | Unknown | insufficient |
| Confirmed zero | $250 | supported |

Supply total opening and closing equity for one period in a single currency, including cash and marked positions. Use integer minor units. Net external flow is deposits less withdrawals, including the value of any assets transferred. Income and fees already reflected in equity remain part of the gain.

**Gain = closing equity − opening equity − net external flow.** A matching calculation establishes arithmetic consistency only. It cannot verify the source records, measure a percentage return or establish investment skill.

## Roadmap

1. Reconcile synthetic portfolio records and make each claim traceable to its inputs.
2. Compare hypothetical market paths and measure recovery under stress.
3. Evaluate whether an AI reviewer cites available evidence and abstains when facts are missing.
4. Combine the checks in a reproducible, offline research report.

Only the single-period gain check is implemented. See [contribution boundaries](AGENTS.md) and the [BSD 3-Clause license](LICENSE).
