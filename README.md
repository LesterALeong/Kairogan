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

## Verify a portfolio period

Run the complete offline demonstration with `python -m kairogan`. The
[notebook](examples/verification.ipynb) uses the same installed package and
includes exact results and a missing-evidence example.

```python
from fractions import Fraction

from kairogan.claims import verify_claim
from kairogan.ledger import reconcile
from kairogan.synthetic import synthetic_portfolio

opening, sessions = synthetic_portfolio()
report = reconcile(opening, sessions)
assert report.equity == (100_000, 125_000, 122_000)
assert report.twr == Fraction(17, 288)
assert report.benchmark_return == Fraction(1, 25)

result = verify_claim(
    report, metric="gain", claimed=22_000,
    citations=("opening", "deposit", "withdrawal"),
)
assert (result.status, result.calculated) == ("contradicted", 7_000)
```

The two sessions include a deposit, a withdrawal, purchases and sales,
fees, and closing marks. The account ended 22,000 cents higher, with 15,000
cents of net deposits. The gain was 7,000 cents.

### Record and calculation rules

- Start with cash and no securities in one currency. Provide one
  `Opening` followed by at least one ordered `Session`. Use unique IDs and
  strictly increasing `datetime.date` values. The caller defines the complete
  valuation schedule. The verifier cannot detect an entirely omitted session.
- Use built-in integers for minor units, signed whole-unit trade quantities
  and signed external flows. Provide zero explicitly when there was no flow.
  Each session applies the external flow first, then trades in supplied order.
  Each trade charges its fee to cash. Cash and inventory must stay nonnegative.
  Provide one closing mark per held asset and the reported closing equity.
- Reconcile every closing equity to cash plus marked positions. Gain equals
  closing equity less opening equity and cumulative net flows. Each subperiod's
  return factor is closing equity divided by prior closing equity plus this
  session's flow. Multiply the factors and subtract one for time-weighted
  return (TWR). A nonpositive denominator leaves TWR unavailable.
- Provide positive integer total-return index levels in a consistent scale at
  the opening and every closing valuation. Benchmark return uses these same
  dates. A missing level leaves benchmark and excess returns unavailable.
  Excess return is TWR minus benchmark return.
- Gain claims use integer minor units. TWR, benchmark, and excess claims use
  exact `fractions.Fraction` values. Cite each record ID in the period once.
  A session ID covers its flow, trades and marks. Kairogan returns a reason
  when the evidence cannot establish a verdict.

The tool checks consistency with supplied records. The caller is responsible
for their completeness, authenticity, and correct mapping to session
boundaries. The accounting model covers external flows and long-only cash
trades. Dividends, splits, margin, FX, and intraday flow timing are outside
this version's accounting contract.

### Evaluate the verifier

`python -m kairogan` checks 14 fixed synthetic cases against hand-computed
verdicts. Cases include cash flow mistakes, a wrong return convention,
missing or invented citations, a missing mark, a statement discrepancy, and
a missing benchmark level. These cases test the deterministic verifier.
A model-quality benchmark would also need held-out claims and model outputs.

## Reviewer development benchmark

Run `python -m kairogan.evaluation` to compare the raw and expanded rules
parsers, the structured control and a parser that always abstains on 120
invented claims. Add `--json`
for the per-metric scores and errors. Rules and saved AI extractions use
the same prose and delegate calculations to the existing verifier. The
structured control receives the independently labeled assertion directly.
Independent labels check both the interpretation and verdict.
See the [development protocol and results](docs/development-benchmark.md).

## Report evidence benchmark

Run `python -m kairogan.report_benchmark` to evaluate source selection on
synthetic multi-sentence reports. Each proposed amount must match its original
row and exact offsets. The runner compares the scoped selection with the
labeled evidence and checks the financial claim against the bound ledger.
The [protocol and replay guide](docs/report-benchmark.md) describes the
development corpus, metrics and limits of this offline test.

## Roadmap

1. Reconcile synthetic portfolio records and make each claim traceable to its inputs (v0.2).
2. Compare hypothetical market paths and measure recovery under stress.
3. Evaluate whether an AI reviewer cites available evidence and abstains when facts are missing.
4. Combine the checks in a reproducible, offline research report.

See [contribution boundaries](AGENTS.md) and the [BSD 3-Clause license](LICENSE).
