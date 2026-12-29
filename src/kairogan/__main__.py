"""Run the synthetic verification suite from the installed package."""

from .synthetic import evaluate


def main() -> int:
    results = evaluate()
    passed = sum(case.result.status == case.expected for case in results)
    for case in results:
        detail = case.result.reason or (
            f"value={case.result.calculated}, evidence={','.join(case.result.evidence)}"
        )
        print(
            f"{case.name}: {case.result.status} (expected {case.expected}) [{detail}]"
        )
    print(f"{passed}/{len(results)} expected verdicts")
    return int(passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
