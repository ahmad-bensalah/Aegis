"""Read-only access to stored evaluation results (written by ``aegis-eval`` / scripts/run_eval.py)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_container, require
from app.api.schemas import ErrorResponse, EvaluationResults, EvaluationRun
from app.core.container import Container
from app.security.authorization import Permission
from app.security.principal import Principal

router = APIRouter(prefix="/api/v1/evaluation", tags=["evaluation"])


@router.get("/results", response_model=EvaluationResults, responses={401: {"model": ErrorResponse}})
def evaluation_results(
    limit: int = Query(20, ge=1, le=100),
    _: Principal = Depends(require(Permission.EVALUATION_READ)),
    container: Container = Depends(get_container),
) -> EvaluationResults:
    """Evaluation summaries, newest first. Results are produced offline on synthetic data."""
    root: Path = container.settings.evaluation_results_dir
    if not root.is_dir():
        return EvaluationResults(runs=[], latest=None)
    files = sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    runs: list[EvaluationRun] = []
    latest = None
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict) or "summary" not in data:
            continue
        runs.append(
            EvaluationRun(
                file=f.name,
                created_at=data.get("created_at"),
                label=data.get("label"),
                summary=data["summary"],
            )
        )
        if latest is None:
            latest = data
    return EvaluationResults(runs=runs, latest=latest)
