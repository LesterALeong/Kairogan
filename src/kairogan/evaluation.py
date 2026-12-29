"""Run the synthetic development comparison or replay saved extractions.

The input manifest is generated from development cases only.
"""

import argparse
import hashlib
import json
import random
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from .development import development_cases
from .review import (
    Case,
    Extraction,
    Judgment,
    Packet,
    interpretation_issue,
    judge,
    rules,
    verify_assertion,
)


@dataclass(frozen=True)
class Prediction:
    result: Judgment
    latency_ms: float = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_microusd: int = 0


def _digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf8")).hexdigest()


def packet_digest(packet: Packet) -> str:
    return _digest(
        {
            "version": "kairogan-development-v1",
            "conventions": packet.prompt.conventions,
            "packet": asdict(packet),
        }
    )


def _unique_cases(cases: tuple[Case, ...]) -> dict[str, Case]:
    indexed = {case.packet.case_id: case for case in cases}
    if len(indexed) != len(cases) or not cases:
        raise ValueError("Case manifest must be nonempty with unique case IDs")
    return indexed


def assert_disjoint(left: tuple[Case, ...], right: tuple[Case, ...]) -> None:
    """Reject cross-split reuse of IDs, base ledger values or sentence forms."""

    def keys(cases: tuple[Case, ...]) -> tuple[set[str], ...]:
        packets = [case.packet for case in cases]
        ledgers = set()
        for packet in packets:
            ledger = [asdict(packet.opening), *(asdict(day) for day in packet.sessions)]
            for record in ledger:
                record.pop("date")
                record.pop("record_id")
            ledgers.add(_digest(ledger))
        forms = {
            " ".join(
                re.sub(r"\d+(?:\.\d+)?", "#", packet.prompt.sentence.lower()).split()
            )
            for packet in packets
        }
        return (
            {packet.case_id for packet in packets},
            {packet.family_id for packet in packets},
            {packet.prompt.period_id for packet in packets},
            ledgers,
            forms,
        )

    if any(a & b for a, b in zip(keys(left), keys(right))):
        raise ValueError(
            "Cross-split reuse of case, family, period, ledger or sentence form"
        )


def development_manifest(cases: tuple[Case, ...]) -> dict:
    indexed = _unique_cases(cases)
    return {
        "edition": "development-v1",
        "cases": [
            {
                "case_id": case_id,
                "packet_digest": packet_digest(case.packet),
                "input": {
                    **asdict(case.packet.prompt),
                    "conventions": case.packet.prompt.conventions,
                },
            }
            for case_id, case in sorted(indexed.items())
        ],
    }


def _decode_extraction(raw: object) -> Extraction:
    if not isinstance(raw, dict):
        raise ValueError("Extraction must be an object")
    fields = dict(raw)
    for name in ("amount_span", "metric_span"):
        if isinstance(fields.get(name), list):
            fields[name] = tuple(fields[name])
    return Extraction(**fields)


def replay(cases: tuple[Case, ...], rows: list[dict]) -> dict[str, Prediction]:
    """Join untrusted saved outputs to the frozen development packet identities."""
    indexed = _unique_cases(cases)
    predictions = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("case_id")) is not str:
            raise ValueError("Missing prediction identity")
        case_id = row["case_id"]
        if case_id not in indexed or case_id in predictions:
            raise ValueError("Unknown or duplicate prediction identity")
        packet = indexed[case_id].packet
        if row.get("packet_digest") != packet_digest(packet):
            raise ValueError("Prediction is bound to a different packet")

        counts = [
            row.get(key, 0)
            for key in (
                "latency_ms",
                "input_tokens",
                "output_tokens",
                "cost_microusd",
            )
        ]
        if any(type(count) is not int or count < 0 for count in counts):
            raise ValueError("Usage must be composed of nonnegative integers")
        if row.get("error") is not None:
            if (
                row["error"] not in ("timeout", "provider_error", "missing_output")
                or row.get("extraction") is not None
            ):
                raise ValueError("Invalid execution error record")
            result = Judgment("error", reason=row["error"])
        else:
            try:
                extraction = _decode_extraction(row.get("extraction"))
            except (TypeError, ValueError):
                result = Judgment("error", reason="invalid_extraction")
            else:
                result = judge(packet, extraction)
        predictions[case_id] = Prediction(result, *counts)
    if set(predictions) != set(indexed):
        raise ValueError("Missing prediction IDs")
    return predictions


def _arm(
    cases: tuple[Case, ...],
    *,
    structured: bool = False,
    broken: bool = False,
    wrapped: bool = False,
) -> dict[str, Prediction]:
    results = {}
    for case in cases:
        start = perf_counter_ns()
        if structured:
            result = (
                verify_assertion(case.packet, case.gold.claim)
                if case.gold.claim is not None
                else Judgment(
                    "insufficient", reason=interpretation_issue(case.packet.prompt)
                )
            )
        elif broken:
            result = Judgment("insufficient", reason="unrecognized")
        else:
            result = judge(case.packet, rules(case.packet.prompt, wrapped=wrapped))
        duration = (perf_counter_ns() - start) / 1_000_000
        results[case.packet.case_id] = Prediction(result, latency_ms=duration)
    return results


def correct(expected: Judgment, actual: Judgment) -> bool:
    return (
        expected.status == actual.status
        and expected.claim == actual.claim
        and type(expected.calculated) is type(actual.calculated)
        and expected.calculated == actual.calculated
        and len(expected.evidence) == len(actual.evidence)
        and set(expected.evidence) == set(actual.evidence)
        and expected.reason == actual.reason
    )


def _summary(cases: tuple[Case, ...], predictions: dict[str, Prediction]) -> dict:
    confusion: dict[str, Counter] = {}
    expected_counts: Counter = Counter()
    correct_counts: Counter = Counter()
    failures: Counter = Counter()
    false_approval_counts: Counter = Counter()
    false_approval_families: set[str] = set()
    false_contradictions = 0
    mismatches = []
    for case in cases:
        case_id = case.packet.case_id
        expected, actual = case.gold, predictions[case_id].result
        expected_counts[expected.status] += 1
        confusion.setdefault(expected.status, Counter())[actual.status] += 1
        if correct(expected, actual):
            correct_counts[expected.status] += 1
        else:
            if actual.reason in {
                "unrecognized",
                "wrong_scope",
                "missing_unit",
                "invalid_extraction",
            }:
                note = actual.reason
            elif actual.claim != expected.claim:
                note = "normalized_claim_mismatch"
            else:
                note = actual.reason or "verdict_value_or_evidence_mismatch"
            failures[note] += 1
            mismatches.append(
                {
                    "case_id": case_id,
                    "metric": case.metric,
                    "expected": expected.status,
                    "actual": actual.status,
                    "cause": note,
                }
            )
        if actual.status == "supported" and expected.status != "supported":
            false_approval_counts[expected.status] += 1
            false_approval_families.add(case.packet.family_id)
        if actual.status == "contradicted" and expected.status != "contradicted":
            false_contradictions += 1

    return {
        "correct": {label: correct_counts[label] for label in sorted(expected_counts)},
        "denominators": dict(sorted(expected_counts.items())),
        "confusion": {key: dict(value) for key, value in sorted(confusion.items())},
        "false_approvals": sum(false_approval_counts.values()),
        "false_approvals_by_truth": dict(false_approval_counts),
        "families_with_false_approval": len(false_approval_families),
        "false_contradictions": false_contradictions,
        "conclusive_verdicts": sum(
            predictions[case.packet.case_id].result.status
            in ("supported", "contradicted")
            for case in cases
        ),
        "parser_abstentions": sum(
            predictions[case.packet.case_id].result.claim is None
            and predictions[case.packet.case_id].result.status == "insufficient"
            for case in cases
        ),
        "invalid_outputs": sum(
            predictions[case.packet.case_id].result.status == "error" for case in cases
        ),
        "failure_reasons": dict(failures),
        "mismatches": mismatches,
    }


def _paired(cases: tuple[Case, ...], baseline: dict, challenger: dict) -> dict:
    by_metric: dict[str, dict[str, list[int]]] = {}
    wins = losses = 0
    for case in cases:
        if case.gold.status == "contradicted":
            case_id = case.packet.case_id
            delta = int(correct(case.gold, challenger[case_id].result)) - int(
                correct(case.gold, baseline[case_id].result)
            )
            by_metric.setdefault(case.metric, {}).setdefault(
                case.packet.family_id, []
            ).append(delta)
            wins += delta > 0
            losses += delta < 0
    strata = [tuple(groups.values()) for groups in by_metric.values()]
    if not strata:
        raise ValueError("At least one contradicted case is required")
    rng = random.Random(853)
    estimates = []
    false_cases = sum(len(group) for stratum in strata for group in stratum)
    for _ in range(10_000):
        selected = [
            group
            for stratum in strata
            for group in rng.choices(stratum, k=len(stratum))
        ]
        estimates.append(sum(map(sum, selected)) / sum(map(len, selected)))
    estimates.sort()
    incremental_cost = sum(item.cost_microusd for item in challenger.values()) - sum(
        item.cost_microusd for item in baseline.values()
    )
    return {
        "wins": wins,
        "losses": losses,
        "denominator": false_cases,
        "recall_difference": (wins - losses) / false_cases,
        "descriptive_95_interval": [estimates[249], estimates[9749]],
        "incremental_cost_microusd": incremental_cost,
        "cost_microusd_per_net_catch": incremental_cost / (wins - losses)
        if wins > losses
        else None,
    }


def evaluate(
    cases: tuple[Case, ...],
    challenger: dict[str, Prediction] | None = None,
) -> dict:
    indexed = _unique_cases(cases)
    arms = {
        "rules": _arm(cases),
        "normalized_rules": _arm(cases, wrapped=True),
        "structured": _arm(cases, structured=True),
        "broken": _arm(cases, broken=True),
    }
    if challenger is not None:
        if set(challenger) != set(indexed):
            raise ValueError("Challenger predictions must match the case manifest")
        arms["replay"] = challenger
    results = {}
    for name, arm in arms.items():
        latencies = sorted(prediction.latency_ms for prediction in arm.values())
        results[name] = _summary(cases, arm)
        results[name]["usage"] = {
            "elapsed_ms_median": median(latencies),
            "elapsed_ms_p95": latencies[(95 * len(latencies) + 99) // 100 - 1],
            **{
                metric: sum(getattr(prediction, metric) for prediction in arm.values())
                for metric in ("input_tokens", "output_tokens", "cost_microusd")
            },
        }
        results[name]["by_metric"] = {
            metric: {
                key: val
                for key, val in _summary(
                    tuple(case for case in cases if case.metric == metric), arm
                ).items()
                if key != "mismatches"
            }
            for metric in sorted({case.metric for case in cases})
        }

    headroom = (
        results["rules"]["denominators"]["contradicted"]
        - results["rules"]["correct"]["contradicted"]
    )
    return {
        "dataset": "development-v1",
        "manifest_digest": _digest(development_manifest(cases)),
        "gold_digest": _digest(
            {case_id: asdict(case.gold) for case_id, case in indexed.items()}
        ),
        "cases": len(cases),
        "families": len({case.packet.family_id for case in cases}),
        "rules_missed_contradictions": headroom,
        "arms": results,
        "paired_vs_rules": _paired(cases, arms["rules"], challenger)
        if challenger is not None
        else None,
        "paired_vs_normalized_rules": _paired(
            cases, arms["normalized_rules"], challenger
        )
        if challenger is not None
        else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        "--inputs",
        action="store_true",
        help="emit synthetic parser inputs and replay identities",
    )
    options.add_argument(
        "--replay", type=Path, help="score a JSON array of saved synthetic predictions"
    )
    parser.add_argument("--json", action="store_true", help="emit full JSON scores")
    args = parser.parse_args()
    cases = development_cases()
    if args.inputs:
        print(json.dumps(development_manifest(cases), indent=2))
        return 0
    try:
        predictions = None
        if args.replay is not None:
            with args.replay.open("r", encoding="utf-8") as file:
                rows = json.load(file)
            if not isinstance(rows, list):
                raise ValueError("Replay expects a JSON array")
            predictions = replay(cases, rows)
        report = evaluate(cases, predictions)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"{report['cases']} synthetic development cases in {report['families']} families"
        )
        print(
            "arm                true approvals  false catches  correct abstentions  false approvals"
        )
        for name, result in report["arms"].items():
            scores = result["correct"]
            totals = result["denominators"]
            print(
                f"{name:18} {scores['supported']:>3}/{totals['supported']:<3}        "
                f"{scores['contradicted']:>3}/{totals['contradicted']:<3}        "
                f"{scores['insufficient']:>3}/{totals['insufficient']:<3}                "
                f"{result['false_approvals']:>3}"
            )
        print(
            f"Rules missed {report['rules_missed_contradictions']} provably false development claims."
        )
    return int(bool(report["arms"]["structured"]["mismatches"]))


if __name__ == "__main__":
    raise SystemExit(main())
