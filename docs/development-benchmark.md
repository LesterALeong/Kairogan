# Kairogan reviewer development benchmark

Kairogan checks whether a sentence makes a supported numerical claim about a
portfolio. The experiment asks whether a language model can interpret enough
additional claims to catch more errors without increasing false approvals.

## Run the offline comparison

From an installed checkout, run the benchmark and optionally export parser
inputs or full scores.

~~~sh
python -m kairogan.evaluation
python -m kairogan.evaluation --json
python -m kairogan.evaluation --inputs
python -m kairogan.evaluation --replay predictions.json --json
~~~

Each parser receives the same synthetic sentence and conventions for the
currency, metrics and full-period scope. Its structured output must name
source spans and units. The runner validates those fields, then verifies the
assertion against the packet's original records and citations. The v0.2
accounting engine checks gain, time-weighted return, benchmark return and
excess return. A second implementation computes gold values from session
profit and loss, independently of the verifier.

Replay accepts the development grammar and a finite set of full-period
sentence forms with approved opening or closing phrases. It checks that the
extracted spans match that form. Other wording abstains. This gives the
development harness a clear input contract and limits what it can measure
about broader prose.

An invented account begins with $400, receives $100 and closes at $495. A
claim that it gained $95 is contradicted. The investment lost $5. A claim
that it lost $5 requires the opening and closing citations.

### Replay format

Provide a JSON array with one row per exported case. Keep the exported
case ID and packet digest in the harness. Pass only the exported input
object to the parser. The example shows the input and outcome for a
fictional packet. Replace the IDs and digest with those from your export.

~~~json
{
  "case_id": "example",
  "packet_digest": "digest from the manifest",
  "extraction": {
    "period_id": "example-period",
    "metric": "gain",
    "amount_span": [20, 21],
    "metric_span": [14, 18],
    "direction": -1,
    "unit": "usd",
    "scope": "full"
  },
  "latency_ms": 0,
  "input_tokens": 0,
  "output_tokens": 0,
  "cost_microusd": 0
}
~~~

The spans are zero-based Unicode offsets with exclusive ends in
"The portfolio lost $5." Valid units are usd, cents, percent, pp and bps.
Direction applies to the source amount and is 1 or −1. A parser can
instead supply the period ID and a reason of missing_unit, wrong_scope or
unrecognized. To record a timeout, provider error or missing output, use
the top-level error field with timeout, provider_error or missing_output.
Keep a row for each error. Incorrect packet IDs, missing rows and duplicate
rows invalidate the join. Malformed extractions count as errors.

## Development results

| Reviewer | True claims approved | False claims caught | Correct abstentions | False approvals |
| --- | ---: | ---: | ---: | ---: |
| Rules parser | 29/40 | 29/40 | 32/40 | 0/80 |
| Rules with approved opening and closing phrases | 40/40 | 40/40 | 40/40 | 0/80 |
| Structured control | 40/40 | 40/40 | 40/40 | 0/80 |
| Always abstain | 0/40 | 0/40 | 0/40 | 0/80 |

The rules parser missed 11 contradicted claims and reported unrecognized
wording in all 30 of its errors. It caught 8 of 10 excess-return
contradictions and 7 of 10 for each other metric. Several misses have simple
introductory or trailing phrases. The expanded rules recover every miss
on these templates. This leaves zero incremental contradiction recall for an
AI reviewer to demonstrate on the current development set. The next design
needs broader language with verifiable period scope and a capable rules
baseline.
The structured control confirms agreement with the synthetic reference once
the assertion is identified.

The `--json` report includes the input and gold digests, per-metric confusion
matrices, and each mismatch by case ID. A replay adds paired wins, losses,
intervals and cost against both deterministic parsers. Local timings vary
between runs. All experiment data
here was invented. The held-out evaluation and provider selection are pending.

## Development and held-out protocol

Development comprises 40 invented scenario families, ten for each metric.
Every family contains a supported, contradicted and insufficient claim.
Development cases and labels are public so results here are for diagnosis.
The rules grammar handles full matches, literal amounts and explicit
financial units. Its misses include valid wording outside the grammar.

A future held-out edition calls for 120 new scenario families with separate
recipes and wording. Keep the complete input and gold manifests outside
the public checkout. Freeze model version, extraction prompt, grammar,
configuration and scoring before opening. Keep each family together across
splits, resamples and follow-up analysis. Keep all examples synthetic.

A correct verdict requires the exact assertion, value and evidence where
available, or the correct reason for insufficient evidence. Count false
approvals even if an explanation attached to them is malformed. Compare
both arms on identical packets. Report per-metric results, runtime, cost
and a paired family-level interval on the contradiction detection difference.
The proposed trial gate is at least five points of improvement with a
positive lower endpoint, zero observed false approvals, at least 95%
correct approval and abstention rates with no regression, and zero invalid
AI outputs. This balanced sample cannot estimate production error rates.
