from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from .contract import EvaluationResponse, ReportPayload


class FileEvaluationStore:
    def __init__(self, root: Optional[str] = None) -> None:
        configured_root = root or os.getenv("GRIDSCOPE_EXTERNAL_API_STORE_ROOT", "external_api_outputs")
        self.root = Path(configured_root).expanduser().resolve()
        self.evaluations_dir = self.root / "evaluations"
        self.reports_dir = self.root / "reports"
        self.evaluations_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def save_evaluation(self, payload: EvaluationResponse) -> None:
        if not payload.evaluation_id:
            raise ValueError("evaluation_id is required before persisting an evaluation.")
        self._write_json(
            self.evaluations_dir / "{evaluation_id}.json".format(evaluation_id=payload.evaluation_id),
            payload.model_dump(mode="json"),
        )

    def load_evaluation(self, evaluation_id: str) -> EvaluationResponse:
        path = self.evaluations_dir / "{evaluation_id}.json".format(evaluation_id=evaluation_id)
        if not path.exists():
            raise FileNotFoundError("Evaluation not found: {evaluation_id}".format(evaluation_id=evaluation_id))
        return EvaluationResponse.model_validate(self._read_json(path))

    def save_report(self, payload: ReportPayload) -> None:
        self._write_json(
            self.reports_dir / "{report_id}.json".format(report_id=payload.report_id),
            payload.model_dump(mode="json"),
        )

    def load_report(self, report_id: str) -> ReportPayload:
        path = self.reports_dir / "{report_id}.json".format(report_id=report_id)
        if not path.exists():
            raise FileNotFoundError("Report not found: {report_id}".format(report_id=report_id))
        return ReportPayload.model_validate(self._read_json(path))

    def _write_json(self, path: Path, payload: dict) -> None:
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")

    def _read_json(self, path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))
