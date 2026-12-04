"""An isolated Aegis instance loaded with the evaluation dataset.

Every evaluation run builds its own container in a fresh data directory, so results do not
depend on what is in the developer's local database, and the run never touches it.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.container import Container, build_container
from app.evaluation.datasets.schema import EvalDataset
from app.security.principal import Principal, Role


@dataclass
class EvalEnvironment:
    dataset: EvalDataset
    container: Container
    principals: dict[str, Principal]
    doc_ids: dict[str, str]  # file name -> document id
    files_by_id: dict[str, str] = field(default_factory=dict)
    workdir: Path | None = None

    def close(self) -> None:
        if self.workdir is not None:
            shutil.rmtree(self.workdir, ignore_errors=True)


def principal_for(dataset: EvalDataset, key: str) -> Principal:
    u = dataset.users[key]
    return Principal(
        user_id=key,
        tenant_id=u.tenant,
        roles=frozenset(u.roles),
        groups=frozenset(u.groups),
        auth_method="eval",
    )


def build_environment(dataset: EvalDataset, settings: Settings, **overrides: Any) -> EvalEnvironment:
    workdir = Path(tempfile.mkdtemp(prefix="aegis-eval-"))
    s = settings.model_copy(deep=True)
    s.data_dir = workdir
    s.database_url = None
    # Evaluation measures retrieval and generation, not the rate limiter.
    s.security = s.security.model_copy(update={"rate_limit_per_minute": 1_000_000})
    container = build_container(s, **overrides)

    principals = {key: principal_for(dataset, key) for key in dataset.users}
    doc_ids: dict[str, str] = {}
    for d in dataset.documents:
        owner = principals[d.owner]
        # The owner keeps their identity; the loader only adds the right to upload.
        uploader = owner.model_copy(update={"roles": owner.roles | {Role.CONTRIBUTOR}})
        data = (dataset.root / "documents" / d.file).read_bytes()
        record = container.ingestion.ingest(
            uploader,
            d.file,
            data,
            visibility=d.visibility,
            allowed_groups=d.allowed_groups,
            tags=d.tags,
            source="eval",
        )
        doc_ids[d.file] = record.id
    return EvalEnvironment(
        dataset=dataset,
        container=container,
        principals=principals,
        doc_ids=doc_ids,
        files_by_id={v: k for k, v in doc_ids.items()},
        workdir=workdir,
    )
