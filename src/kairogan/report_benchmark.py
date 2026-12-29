"""Score the offline synthetic report development benchmark."""

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from time import perf_counter_ns

from .report import Proposal, ReportCase, ReportPacket, assess, candidates, report_rules
from .report_cases import development_reports
from .review import Judgment, ParserInput, normalize, rules


EDITION = "synthetic-reports-development-v2"
INSTRUCTIONS = (
    "Read the report rows and select the unique literal amount for the requested "
    "scope and metric. Use the row ID and exact zero-based offsets, including "
    "currency or rate units and any source sign. End is exclusive. Direction is "
    "1 for a signed token or a positive unsigned claim, and -1 for a negative "
    "unsigned claim. Abstain with no_scoped_row, ambiguous_evidence or "
    "unrecognized_claim. Omit evidence fields when abstaining."
)


def digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def packet_digest(packet: ReportPacket) -> str:
    return digest((EDITION, INSTRUCTIONS, asdict(packet)))


def _index(cases: tuple[ReportCase, ...]) -> dict[str, ReportCase]:
    items = {case.packet.case_id: case for case in cases}
    if not items or len(items) != len(cases):
        raise ValueError(
            "Expected a nonempty development manifest with unique case IDs"
        )
    return items


def _scope_json(scope) -> dict:
    return {
        **asdict(scope),
        "start": scope.start.isoformat(),
        "end": scope.end.isoformat(),
    }


def model_inputs(cases: tuple[ReportCase, ...]) -> dict:
    inputs = []
    for key, case in sorted(_index(cases).items()):
        p = case.packet
        inputs.append(
            {
                "case_id": key,
                "packet_digest": packet_digest(p),
                "input": {
                    "instructions": INSTRUCTIONS,
                    "request": _scope_json(p.request),
                    "metric": p.metric,
                    "rows": [
                        {
                            "row_id": row.row_id,
                            "scope": _scope_json(row.scope),
                            "text": row.text,
                        }
                        for row in p.rows
                    ],
                },
            }
        )
    return {"edition": EDITION, "cases": inputs}


@dataclass(frozen=True)
class Prediction:
    proposal: Proposal | None
    result: Judgment
    latency_us: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_microusd: int = 0


_USAGE = ("latency_us", "input_tokens", "output_tokens", "cost_microusd")


@dataclass(frozen=True)
class Maintenance:
    """Counters measured over one comparable development interval."""

    engineering_minutes: int
    rules_or_config_changes: int
    manual_overrides: int

    def __post_init__(self):
        if any(type(value) is not int or value < 0 for value in asdict(self).values()):
            raise ValueError("Maintenance counters must be nonnegative integers")


def replay(cases: tuple[ReportCase, ...], entries: list[dict]) -> dict[str, Prediction]:
    indexed = _index(cases)
    predictions = {}
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get("case_id")) is not str:
            raise ValueError("Replay entry is missing its case ID")
        key = entry["case_id"]
        if key in predictions or key not in indexed:
            raise ValueError("Unknown or duplicate case ID")
        p = indexed[key].packet
        if entry.get("packet_digest") != packet_digest(p):
            raise ValueError("Replay packet digest mismatch")
        usage = [entry.get(field, 0) for field in _USAGE]
        if any(type(value) is not int or value < 0 for value in usage):
            raise ValueError("Replay usage must use nonnegative integers")
        error = entry.get("error")
        proposal = None
        if error is not None:
            if (
                error not in ("timeout", "missing_output", "provider_error")
                or entry.get("proposal") is not None
            ):
                raise ValueError("Malformed replay error")
            outcome = Judgment("error", reason=error)
        else:
            try:
                proposal = Proposal(**entry.get("proposal"))
            except TypeError:
                outcome = Judgment("error", reason="invalid_proposal")
            else:
                outcome = assess(p, proposal)
        predictions[key] = Prediction(proposal, outcome, *usage)
    if set(predictions) != set(indexed):
        raise ValueError("Replay must contain each development case")
    return predictions


def legacy_row_rules(packet: ReportPacket) -> Proposal:
    """Apply the shipped v0.3 grammar to each complete scoped row."""
    rows = [row for row in packet.rows if row.scope == packet.request]
    if not rows:
        return Proposal(reason="no_scoped_row")
    proposals = []
    for row in rows:
        prompt = ParserInput(row.row_id, row.text)
        extraction = rules(prompt, wrapped=True)
        claim, _ = normalize(prompt, extraction)
        if claim is None or claim.metric != packet.metric:
            continue
        start, end = extraction.amount_span
        for c in candidates(row.text):
            if c.start <= start and end <= c.end:
                proposals.append(
                    Proposal(row.row_id, c.start, c.end, extraction.direction)
                )
    if len(proposals) == 1:
        return proposals[0]
    return Proposal(reason="ambiguous_evidence" if proposals else "unrecognized_claim")


def _run(cases, selector) -> dict[str, Prediction]:
    arm = {}
    for case in cases:
        started = perf_counter_ns()
        proposal = selector(case)
        verdict = assess(case.packet, proposal)
        arm[case.packet.case_id] = Prediction(
            proposal, verdict, (perf_counter_ns() - started) // 1000
        )
    return arm


def _exact(case, prediction) -> bool:
    return case.proposal == prediction.proposal and case.gold == prediction.result


def _source(proposal: Proposal) -> tuple:
    return proposal.row_id, proposal.start, proposal.end


def _score(cases, arm, *, rows=False):
    count = Counter()
    confusion = {}
    details = []
    for case in cases:
        key = case.packet.case_id
        p = arm[key]
        g = case.gold
        correct = _exact(case, p)
        count["cases"] += 1
        count[f"expected_{g.status}"] += 1
        count[f"exact_{g.status}"] += correct
        count["exact"] += correct
        count["exact_proposals"] += case.proposal == p.proposal
        count["errors"] += p.result.status == "error"
        count["conclusive"] += p.result.status in ("supported", "contradicted")
        count["false_approvals"] += p.result.status == "supported" and not correct
        count["incorrect_contradictions"] += (
            p.result.status == "contradicted" and not correct
        )
        count["unsupported_coverage"] += (
            g.status == "insufficient"
            and p.result.status in ("supported", "contradicted")
        )
        if p.proposal is not None and p.proposal.row_id is not None:
            same_source = _source(p.proposal) == _source(case.proposal)
            count["wrong_source"] += not same_source
            count["wrong_polarity"] += (
                same_source and p.proposal.direction != case.proposal.direction
            )
        confusion.setdefault(g.status, Counter())[p.result.status] += 1
        if rows:
            details.append(
                {
                    "case_id": key,
                    "family_id": case.packet.family_id,
                    "style": case.packet.style,
                    "metric": case.packet.metric,
                    "expected": g.status,
                    "exact": correct,
                    "proposed": asdict(p.proposal) if p.proposal else None,
                    "observed": asdict(p.result),
                    **{key: getattr(p, key) for key in _USAGE},
                }
            )
    if rows:
        count["families"] = len({case.packet.family_id for case in cases})
    usage = {
        field: sum(getattr(arm[c.packet.case_id], field) for c in cases)
        for field in _USAGE
    }
    return {
        "counts": dict(count),
        "confusion": confusion,
        "usage": usage,
        **({"cases": details} if rows else {}),
    }


def evaluate(
    cases: tuple[ReportCase, ...],
    saved: dict[str, Prediction] | None = None,
    maintenance: dict[str, Maintenance] | None = None,
) -> dict:
    indexed = _index(cases)
    arms = {
        "v03_full_row": _run(cases, lambda case: legacy_row_rules(case.packet)),
        "initial_report_rules": _run(
            cases, lambda case: report_rules(case.packet, revised=False)
        ),
        "report_rules": _run(cases, lambda case: report_rules(case.packet)),
        "structured": _run(cases, lambda case: case.proposal),
    }
    if saved is not None:
        if set(saved) != set(indexed):
            raise ValueError("Incomplete replay")
        arms["replay"] = saved
    maintenance = maintenance or {}
    if set(maintenance) - set(arms):
        raise ValueError("Maintenance entry names an unavailable arm")

    summaries = {}
    for name, arm in arms.items():
        summary = _score(cases, arm, rows=True)
        summary["maintenance"] = (
            asdict(maintenance[name]) if name in maintenance else None
        )
        for axis, group in (
            ("style", lambda c: c.packet.style),
            ("metric", lambda c: c.packet.metric),
            ("family", lambda c: c.packet.family_id),
            (
                "polarity",
                lambda c: (
                    "none"
                    if c.gold.claim is None
                    else "negative"
                    if c.gold.claim.value < 0
                    else "positive"
                    if c.gold.claim.value > 0
                    else "zero"
                ),
            ),
        ):
            summary["by_" + axis] = {
                value: _score(tuple(c for c in cases if group(c) == value), arm)[
                    "counts"
                ]
                for value in sorted({group(c) for c in cases})
            }
        summaries[name] = summary

    paired = None
    if saved is not None:
        baseline = arms["report_rules"]
        paired = {}
        for case in cases:
            if case.gold.status != "contradicted":
                continue
            key = case.packet.case_id
            delta = int(_exact(case, saved[key])) - int(_exact(case, baseline[key]))
            family = paired.setdefault(
                case.packet.family_id, {"wins": 0, "losses": 0, "ties": 0}
            )
            family["wins" if delta > 0 else "losses" if delta < 0 else "ties"] += 1
    return {
        "edition": EDITION,
        "source_digests": {
            module: hashlib.sha256(
                Path(__file__).with_name(module).read_bytes()
            ).hexdigest()
            for module in (
                "report.py",
                "report_benchmark.py",
                "report_cases.py",
                "review.py",
            )
        },
        "input_digest": digest(model_inputs(cases)),
        "gold_digest": digest(
            {key: (asdict(c.proposal), asdict(c.gold)) for key, c in indexed.items()}
        ),
        "paired_contradictions_by_family": paired,
        "arms": summaries,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        "--inputs", action="store_true", help="emit development prompts"
    )
    options.add_argument(
        "--replay", type=Path, help="score a saved JSON array of proposals"
    )
    parser.add_argument(
        "--maintenance", type=Path, help="optional JSON counters by reviewer"
    )
    parser.add_argument("--json", action="store_true", help="emit detailed case scores")
    args = parser.parse_args()
    cases = development_reports()
    if args.inputs:
        print(json.dumps(model_inputs(cases), default=str, indent=2))
        return 0
    try:
        arm = None
        if args.replay is not None:
            entries = json.loads(args.replay.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                raise ValueError("Replay data must be an array")
            arm = replay(cases, entries)
        maintenance = None
        if args.maintenance is not None:
            contents = json.loads(args.maintenance.read_text(encoding="utf-8"))
            if not isinstance(contents, dict):
                raise ValueError("Maintenance data must be an object keyed by reviewer")
            maintenance = {
                name: Maintenance(**record) for name, record in contents.items()
            }
        result = evaluate(cases, arm, maintenance)
    except (OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(result, default=str, indent=2))
    else:
        print(EDITION)
        for name, arm in result["arms"].items():
            counts = arm["counts"]
            print(
                f"{name}: {counts['exact']}/{counts['cases']} exact, "
                f"{counts.get('false_approvals', 0)} false approvals, "
                f"{counts.get('errors', 0)} errors"
            )
    control = result["arms"]["structured"]["counts"]
    return int(control["exact"] != control["cases"])


if __name__ == "__main__":
    raise SystemExit(main())
