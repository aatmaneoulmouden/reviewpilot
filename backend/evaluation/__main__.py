"""Run with the backend virtual environment from the backend directory."""

import argparse
import os
from pathlib import Path


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", nargs="?", default="offline",
                     choices=("offline", "compare", "plan", "real", "score", "validate"))
    cli.add_argument("--output", type=Path)
    cli.add_argument("--run-directory", type=Path)
    cli.add_argument("--adjudication", type=Path)
    cli.add_argument("--model")
    cli.add_argument("--review-configuration", choices=("diff-only", "repository-aware"), default="diff-only")
    cli.add_argument("--finding-contract", choices=("legacy", "current"), help="Select the offline finding contract")
    cli.add_argument("--validation", action="store_true", help="Attempt the approved independent validation stage")
    cli.add_argument("--run-id")
    cli.add_argument("--expected-count", type=int)
    cli.add_argument("--seed", type=int, default=2)
    cli.add_argument("--prices", nargs=2, type=float, metavar=("INPUT", "OUTPUT"),
                     help="Operator-verified USD per million input and output tokens")
    cli.add_argument("--confirm", help="Exact approved plan digest")
    return cli


def main():
    cli = parser()
    args = cli.parse_args()
    if args.mode in {"offline", "compare", "real", "score"} and args.output is None:
        cli.error("--output is required")
    if args.finding_contract and args.mode != "offline":
        cli.error("--finding-contract applies only to offline evaluation")
    if args.validation and args.mode not in {"offline", "plan", "real"}:
        cli.error("--validation applies only to offline, plan and real")
    if args.mode == "real" and not args.confirm:
        cli.error("real mode requires --confirm from the reviewed plan")
    if args.mode == "score" and (args.run_directory is None or args.adjudication is None):
        cli.error("score mode requires --run-directory and --adjudication")

    # Importing the application's model package initializes its lazy database engine.
    # Supply an inert URL and prevent dotenv from loading production settings.
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["DATABASE_URL"] = "postgresql://unused:unused@127.0.0.1:1/unused"

    import json

    from evaluation.dataset import digest, load_dataset, load_json
    from evaluation.runner import run, write_json
    from evaluation.scoring import MATCHING_VERSION, score_run

    try:
        manifest, scenarios = load_dataset()
        if args.mode == "validate":
            print(f"Validated {len(scenarios)} scenarios in {manifest['version']}")
        elif args.mode == "compare":
            from evaluation.comparison import comparison_run

            result = comparison_run(args.output, manifest, scenarios, seeds=range(args.seed, args.seed + 3))
            return int(any(record["execution"]["completed_prs"] != len(scenarios) for record in result["runs"]))
        elif args.mode == "offline":
            results = run(args.output, manifest, scenarios, seed=args.seed, configuration=args.review_configuration,
                          contract=args.finding_contract, validation=args.validation)
            print(f"Completed {sum(row['status'] == 'completed' for row in results)}/{len(results)} mock scenarios")
            return int(any(row["status"] != "completed" for row in results))
        elif args.mode == "score":
            metadata = load_json(args.run_directory / "run.json")
            review = load_json(args.adjudication)
            if (metadata["dataset_manifest_sha256"] != digest(manifest)
                    or metadata["matching_rules"] != MATCHING_VERSION
                    or metadata["run_id"] != review["run_id"]
                    or set(metadata["scenario_order"]) != {scenario.id for scenario in scenarios}
                    or len(metadata["scenario_order"]) != len(scenarios)):
                raise ValueError("Run or adjudication does not match the pilot")
            rows = [load_json(args.run_directory / f"{identity}.json") for identity in metadata["scenario_order"]]
            for identity, row in zip(metadata["scenario_order"], rows, strict=True):
                if row["run_id"] != metadata["run_id"] or row["scenario_id"] != identity:
                    raise ValueError("Unexpected result identity")
            if review["results_sha256"] != digest(rows):
                raise ValueError("Adjudication does not match the exact results")
            scores = score_run(rows, scenarios, review["reviews"])
            write_json(args.output, {
                "run_id": metadata["run_id"], "results_sha256": digest(rows),
                "adjudication_sha256": digest(review), "quality_measurement": metadata["quality_measurement"],
                "real_model_quality": ("Not Measured" if metadata["mode"] == "offline" else
                                       "Adjudicated" if scores["adjudicated"] is not None else "Provisional"),
                **scores,
            })
        else:
            from app.config import ReviewAISettings
            from evaluation.live import live_admission, preflight

            settings, plan, confirmation = preflight(args, manifest, scenarios)
            if args.mode == "plan":
                print(json.dumps({"plan": plan, "confirmation": confirmation}, indent=2))
                return 0
            if args.confirm != confirmation:
                cli.error("Confirmation does not match the current plan")
            if args.validation:
                from app.validation.executor import approved_executor
                if approved_executor() is None:
                    cli.error("Live validation requires an approved independent executor")
            if args.output.exists():
                cli.error("Choose a new output directory")
            key = os.getenv("REVIEWPILOT_EVALUATION_OPENAI_API_KEY", "").strip()
            if not key:
                cli.error("An evaluation project API key is required")
            settings = ReviewAISettings(key, settings.model, settings.timeout_seconds)
            with live_admission(args.run_id) as admission:
                results = run(args.output, manifest, scenarios, seed=args.seed,
                              settings=settings, live=admission, plan=plan, configuration=args.review_configuration,
                              validation=args.validation)
            print(f"Completed {sum(row['status'] == 'completed' for row in results)}/{len(results)} real scenarios")
            return int(any(row["status"] != "completed" for row in results))
    except (OSError, ValueError, KeyError, TypeError):
        cli.exit(1, "Evaluation could not complete. Check fixture integrity, arguments, and local paths.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
