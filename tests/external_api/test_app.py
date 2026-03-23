from __future__ import annotations

import os
import shutil
import tempfile
import unittest

from fastapi import HTTPException

from gridscope_external_api.app import (
    app,
    compare_modes_endpoint,
    evaluate,
    get_contract,
    get_evaluation_endpoint,
    get_market_detail,
    get_markets,
    get_mode_detail,
    get_modes,
    get_report_endpoint,
    healthz,
    preview_evaluation,
    resolve_parcel_endpoint,
)
from gridscope_external_api.contract import EvaluationRequest, ParcelInput, ParcelLocatorInput, ParcelResolveRequest


class ExternalApiAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.mkdtemp(prefix="external_api_store_")
        os.environ["GRIDSCOPE_EXTERNAL_API_STORE_ROOT"] = self._tempdir

    def tearDown(self) -> None:
        os.environ.pop("GRIDSCOPE_EXTERNAL_API_STORE_ROOT", None)
        shutil.rmtree(self._tempdir, ignore_errors=True)

    def _demo_request(self, modes=None, include_report=True) -> EvaluationRequest:
        return EvaluationRequest(
            parcel=ParcelInput(
                locator=ParcelLocatorInput(parcel_id="P-1001"),
                market="demo-local",
            ),
            modes=modes or ["data_center"],
            include_report=include_report,
        )

    def test_healthz(self) -> None:
        payload = healthz()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["service"], "gridscope_external_api")
        self.assertEqual(payload["default_market"], "tx-statewide")

    def test_contract_snapshot(self) -> None:
        payload = get_contract()
        self.assertEqual(payload["contract_version"], "2026-03-18.v1")
        self.assertEqual(len(payload["modes"]), 3)
        self.assertGreaterEqual(len(payload["markets"]), 3)

    def test_app_registers_expected_routes(self) -> None:
        paths = {route.path for route in app.routes}
        self.assertIn("/v1/parcel/resolve", paths)
        self.assertIn("/v1/evaluate", paths)
        self.assertIn("/v1/evaluate/compare-modes", paths)
        self.assertIn("/v1/evaluations/{evaluation_id}", paths)
        self.assertIn("/v1/reports/{report_id}", paths)
        self.assertIn("/v1/markets", paths)

    def test_modes_endpoint(self) -> None:
        payload = get_modes()
        self.assertEqual(len(payload["modes"]), 3)
        self.assertEqual(get_mode_detail("data_center")["delivery_status"], "pilot")

    def test_markets_endpoint(self) -> None:
        payload = get_markets()
        self.assertGreaterEqual(len(payload["markets"]), 3)
        market = get_market_detail("demo-local")
        self.assertEqual(market["slug"], "demo-local")

    def test_resolve_endpoint(self) -> None:
        payload = resolve_parcel_endpoint(
            ParcelResolveRequest(
                parcel=ParcelInput(
                    locator=ParcelLocatorInput(parcel_id="P-1001"),
                    market="demo-local",
                )
            )
        )
        self.assertEqual(payload.resolution_status, "resolved")
        self.assertEqual(payload.normalized_parcel.parcel_id, "P-1001")
        self.assertEqual(payload.normalized_parcel.market, "demo-local")
        self.assertGreater(payload.normalized_parcel.acreage or 0, 0)

    def test_preview_endpoint(self) -> None:
        payload = preview_evaluation(
            self._demo_request(modes=["data_center", "industrial_logistics"], include_report=False)
        )
        self.assertEqual(payload.implementation_status, "preview_available")
        self.assertEqual(payload.normalized_parcel.parcel_id, "P-1001")
        self.assertEqual(len(payload.requested_modes), 2)

    def test_evaluate_and_fetch(self) -> None:
        evaluation = evaluate(self._demo_request())
        self.assertIsNotNone(evaluation.evaluation_id)
        self.assertEqual(evaluation.normalized_parcel.parcel_id, "P-1001")
        self.assertEqual(len(evaluation.mode_evaluations), 1)
        self.assertIsNotNone(evaluation.report_id)

        stored = get_evaluation_endpoint(evaluation.evaluation_id or "")
        self.assertEqual(stored.evaluation_id, evaluation.evaluation_id)
        self.assertEqual(stored.normalized_parcel.parcel_id, "P-1001")

        report = get_report_endpoint(evaluation.report_id or "")
        self.assertEqual(report.evaluation_id, evaluation.evaluation_id)
        self.assertGreaterEqual(len(report.mode_summaries), 1)

    def test_compare_modes(self) -> None:
        comparison = compare_modes_endpoint(
            self._demo_request(
                modes=["data_center", "industrial_logistics", "outside_storage_flex"],
                include_report=True,
            )
        )
        self.assertIsNotNone(comparison.evaluation_id)
        self.assertEqual(len(comparison.ranked_modes), 3)
        self.assertIsNotNone(comparison.recommended_mode)

    def test_unresolved_parcel_raises(self) -> None:
        with self.assertRaises(HTTPException) as exc_ctx:
            evaluate(
                EvaluationRequest(
                    parcel=ParcelInput(
                        locator=ParcelLocatorInput(address="123 Main St"),
                        market="demo-local",
                    ),
                    modes=["data_center"],
                )
            )
        self.assertEqual(exc_ctx.exception.status_code, 422)

    def test_unknown_market_raises(self) -> None:
        with self.assertRaises(HTTPException) as exc_ctx:
            resolve_parcel_endpoint(
                ParcelResolveRequest(
                    parcel=ParcelInput(
                        locator=ParcelLocatorInput(parcel_id="P-1001"),
                        market="unknown-market",
                    )
                )
            )
        self.assertEqual(exc_ctx.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
