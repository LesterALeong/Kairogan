# Synthetic report evidence benchmark

Kairogan's report benchmark checks whether a reviewer can select an exact
piece of evidence from a multi-sentence financial report. It tests the
selection separately from the arithmetic and includes documents with
competing values, different periods, and neighboring forecast rows.

## Run it locally

~~~sh
python -m kairogan.report_benchmark
python -m kairogan.report_benchmark --json
python -m kairogan.report_benchmark --inputs
python -m kairogan.report_benchmark --replay predictions.json --maintenance effort.json --json
~~~

The benchmark compares the v0.3 parser applied to whole rows, two versions
of a scoped clause parser, and an independently labeled structured control.
All arms use the same final evidence checks.
A replay adds another arm. The exported input object contains the same
instructions, requested metric and scope, and original report rows. The
harness keeps the ledger, citations, routing identity and gold labels
outside that input object.

### Proposal and replay

Keep the case ID and packet digest supplied by the export. Each row in a
replay array uses this shape with actual offsets from its input.

~~~json
{
  "case_id": "exported-case-id",
  "packet_digest": "exported-digest",
  "proposal": {"row_id": "row-a", "start": 10, "end": 13, "direction": 1},
  "latency_us": 4200,
  "input_tokens": 180,
  "output_tokens": 27,
  "cost_microusd": 0
}
~~~

Offsets are zero-based Unicode character indexes into the unchanged row,
with an exclusive end. Include the full amount token with its unit and any
explicit sign. Direction is 1 with an explicit sign and for a positive
unsigned amount, or -1 when a recognized negative cue immediately precedes
the unsigned amount. The checker rejects conflicting adjacent currency or
unit markers and recognized subperiod overrides in the row.

For abstention, use a proposal with only reason. The allowed reasons are
no_scoped_row, ambiguous_evidence and unrecognized_claim. An execution
failure uses a top-level error of timeout, missing_output or provider_error.
Supply one row for every case. A missing, duplicate, unknown or digest-mismatched
identity invalidates the join. Malformed proposals count as errors.

Use an optional maintenance object keyed by reviewer, with nonnegative
integer fields engineering_minutes, rules_or_config_changes and
manual_overrides. Record the same development interval for each reviewer.
Unrecorded maintenance is displayed as null. The usage fields in a saved
replay come from its producer. Local runs measure latency and have no model
token usage or inference cost.

## What an exact result requires

- Match the requested portfolio, benchmark, currency, return basis,
  actual status and both dated endpoints against the original row and ledger
  scope. Require a fixture author's binding to the exact original row ID,
  text, and scope. Keep the binding outside the reviewer input and require a
  new review if the source changes. More than one admitted row for the
  requested scope blocks a verdict.
- Select the complete literal span for the requested metric. Derive the
  amount and units from that source text using exact rational arithmetic.
- Match the independently labeled row, offsets, polarity, financial verdict,
  exact value and original evidence IDs. A numerically identical decoy still
  counts as incorrect evidence. Missing citations prevent a financial verdict.
- Treat a supported shadow result on a failed exact check as a false approval.
  Keep incorrect contradictions and unsupported coverage visible. Unsupported
  coverage is a conclusive shadow result on an unanswerable case.

The accounting result is provisional. A row can carry current-period metadata
while its prose refers to a different period. The benchmark evaluates that
semantic error against independently authored labels. The scope gate
establishes fixture provenance and prevents switches between rows or ledgers.
This path is for offline development evaluation. The third development
edition requires a unique admitted row for a verdict. Re-export inputs
before creating replays for this edition.

The JSON report includes a digest of the parser input manifest, the gold
labels and the benchmark source files. It reports confusion counts and usage
by reviewer, with outcomes grouped by writing style, metric, polarity and
scenario family. A replay reports paired wins and losses on contradicted
claims by family against the scoped clause parser. Sibling cases share a base
scenario. Their outcomes are dependent.

## Development results

The corpus contains 48 invented packets in 12 families across ledger notes,
committee letters and correction notices. Each family has supported,
contradicted, missing-citation and unanswerable versions. The fixture labels
come from hand-defined source offsets and closed-form accounting on
invented balances and mark changes. The structured control recomputes the
outcome using Kairogan.

| Reviewer | Exact results | False claims caught | False approvals |
| --- | ---: | ---: | ---: |
| v0.3 whole-row parser | 8/48 | 0/12 | 0 |
| Initial scoped rules with final evidence checks | 32/48 | 9/12 | 0 |
| Revised scoped rules | 48/48 | 12/12 | 0 |
| Structured control | 48/48 | 12/12 | 0 |

The initial rules missed three committee-letter phrasings. Before review,
four approvals came from correction notices with a prior-month qualifier
in a preceding sentence. Final shared evidence checks block those
proposals. The revised rules also abstain before proposing those spans and
recognize the three additional phrasings. The resulting 48/48 measures
performance on the
material used to revise the rules. The saved-replay path can reproduce
labeled selections or evaluate future saved model output. No model output
or maintenance-time comparison has been collected on this corpus.

For the next experiment, freeze the strongest rules and extraction
configuration before scoring fresh author-grouped development reports.
Broaden the ways time, entity and the target amount are established,
including contradictory provenance across sentences. Record rule changes,
manual interventions, elapsed engineering time and inference cost over
matched rounds. Use the paired disagreements to estimate the sample size
before considering a sealed evaluation.
