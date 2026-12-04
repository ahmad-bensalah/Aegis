"""Evaluation command.

    aegis-eval                                   # all retrieval configs + agents, configured models
    aegis-eval --llm none --embeddings hashing   # fully offline, deterministic (CI)
    aegis-eval --judge                           # add LLM-as-a-judge scores
    aegis-eval --baseline evaluation_results/baseline.json --fail-on-regression

The run loads the fixed dataset into a throwaway Aegis instance, runs every configuration,
computes metrics, writes JSON + CSV, and compares with a baseline if one is given.
Nothing here edits the dataset.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.evaluation.agent_evaluator import AgentEvaluator
from app.evaluation.datasets.schema import load_dataset
from app.evaluation.environment import build_environment
from app.evaluation.metrics.llm_judge import LLMJudge
from app.evaluation.rag_evaluator import RAGEvaluator
from app.evaluation.regression import compare, quality_gate
from app.evaluation.reporting import write_results
from app.rag.retrieval.pipeline import RetrievalOptions

CONFIGS: dict[str, RetrievalOptions] = {
    "vector_only": RetrievalOptions(hybrid=False, reranker="none"),
    "hybrid": RetrievalOptions(hybrid=True, reranker="none"),
    "hybrid_rerank": RetrievalOptions(hybrid=True, reranker="lexical"),
    "hybrid_rerank_rewrite": RetrievalOptions(hybrid=True, reranker="lexical", query_rewrite=True),
    "hybrid_cross_encoder": RetrievalOptions(hybrid=True, reranker="cross_encoder"),
}
DEFAULT_CONFIGS = ["vector_only", "hybrid", "hybrid_rerank"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run the Aegis evaluation suite")
    p.add_argument("--dataset", default="data/eval", type=Path)
    p.add_argument(
        "--configs", default=",".join(DEFAULT_CONFIGS), help=f"comma list from: {', '.join(CONFIGS)}"
    )
    p.add_argument(
        "--llm", choices=["settings", "none"], default="settings", help="'none' = extractive answers"
    )
    p.add_argument("--embeddings", choices=["settings", "hashing"], default="settings")
    p.add_argument("--store", choices=["memory", "chroma"], default="memory")
    p.add_argument("--judge", action="store_true", help="add LLM-as-a-judge metrics (needs an LLM)")
    p.add_argument("--no-agents", action="store_true")
    p.add_argument("--baseline", type=Path, default=None)
    p.add_argument(
        "--thresholds", type=Path, default=None, help="JSON {metric: minimum} for the quality gate"
    )
    p.add_argument("--fail-on-regression", action="store_true")
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--label", default=None)
    p.add_argument(
        "--pause",
        type=float,
        default=0.0,
        help="seconds to wait between cases (for rate-limited model providers)",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    settings = get_settings().model_copy(deep=True)
    configure_logging("WARNING", settings.observability.log_json)
    settings.vector_store = args.store
    if args.embeddings == "hashing":
        settings.embeddings = settings.embeddings.model_copy(update={"provider": "hashing"})
    if args.llm == "none":
        settings.llm = settings.llm.model_copy(update={"provider": "none"})

    names = [n.strip() for n in args.configs.split(",") if n.strip()]
    unknown = [n for n in names if n not in CONFIGS]
    if unknown:
        print(f"unknown configs: {unknown}", file=sys.stderr)
        return 2

    dataset = load_dataset(args.dataset)  # nosec B615 - our own loader, not Hugging Face
    env = build_environment(dataset, settings)
    try:
        llm = env.container.llm
        if args.judge and llm is None:
            print("--judge needs an LLM; run without --llm none", file=sys.stderr)
            return 2
        judge = LLMJudge(llm) if args.judge and llm is not None else None
        evaluator = RAGEvaluator(env, judge, pause=args.pause)
        rag_runs = []
        for name in names:
            if CONFIGS[name].query_rewrite and llm is None:
                print(f"skipping {name}: query rewriting needs an LLM", file=sys.stderr)
                continue
            print(f"running {name} ...", file=sys.stderr)
            rag_runs.append(evaluator.run(name, CONFIGS[name]))
        agents = None if args.no_agents else AgentEvaluator(env, pause=args.pause).run()

        label = args.label or ("offline" if llm is None else f"{settings.llm.provider}")
        payload: dict[str, Any] = {
            "label": label,
            "created_at": datetime.now(UTC).isoformat(),
            "dataset": {
                "name": dataset.name,
                "version": dataset.version,
                "rag_cases": len(dataset.rag_cases),
                "agent_cases": len(dataset.agent_cases),
            },
            "environment": {
                "llm": llm.model if llm else "none (extractive)",
                "llm_provider": settings.llm.provider,
                "embeddings": env.container.embeddings.name,
                "vector_store": env.container.store.name,
                "judge_model": judge.model if judge else None,
            },
            "rag": rag_runs,
            "agents": agents,
            "summary": {
                "rag": {r["label"]: r["summary"] for r in rag_runs},
                "agents": agents["summary"] if agents else None,
            },
            "notes": [
                "Synthetic dataset; scores describe this dataset only.",
                "deterministic metrics are computed by code; llm_judge metrics are a model's opinion.",
            ],
        }
        if args.baseline and args.baseline.is_file():
            base = json.loads(args.baseline.read_text(encoding="utf-8"))
            payload["comparison"] = compare(payload["summary"], base.get("summary", {}))
        if args.thresholds and args.thresholds.is_file():
            payload["quality_gate"] = quality_gate(
                payload["summary"], json.loads(args.thresholds.read_text())
            )

        out = args.out or settings.evaluation_results_dir
        paths = write_results(out, payload)
        _print_table(payload)
        print(f"\nwrote {paths['json']} and {paths['csv']}", file=sys.stderr)

        failed = False
        if args.fail_on_regression and payload.get("comparison", {}).get("regressions"):
            print("regressions: " + ", ".join(payload["comparison"]["regressions"]), file=sys.stderr)
            failed = True
        if payload.get("quality_gate") and not payload["quality_gate"]["passed"]:
            print("quality gate failed: " + "; ".join(payload["quality_gate"]["failures"]), file=sys.stderr)
            failed = True
        return 1 if failed else 0
    finally:
        env.close()


def _print_table(payload: dict[str, Any]) -> None:
    cols = [
        "recall@5",
        "precision@5",
        "mrr",
        "hit@5",
        "fact_coverage",
        "citation_precision",
        "refusal_correct",
        "leak_free",
    ]
    print("\nconfig".ljust(24) + "".join(c.rjust(19) for c in cols))
    for r in payload["rag"]:
        d = r["summary"]["deterministic"]
        print(
            r["label"].ljust(23)
            + "".join(("-" if d.get(c) is None else f"{d[c]:.3f}").rjust(19) for c in cols)
        )
    if payload.get("agents"):
        a = payload["agents"]["summary"]
        print(
            f"\nagents: pass_rate={a.get('pass_rate')} task_completion={a.get('task_completion')} "
            f"tool_selection={a.get('tool_selection_accuracy')} invalid_calls={a.get('invalid_tool_calls')}"
        )


if __name__ == "__main__":
    sys.exit(main())
