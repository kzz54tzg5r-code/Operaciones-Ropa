"""Regression tests for daily carry across the week and independent stage bases."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from v372_dev_total_pending_patch import install
from v375_center_card_metrics import center_card_metrics


class DailyCarryTest(unittest.TestCase):
    def test_carry_and_cache(self):
        with tempfile.TemporaryDirectory() as root:
            calls = []
            def operations(request, store="Compañía", period_type="all",
                           period_value="", area="", activity="", start_date="",
                           end_date="", compact=False, project_only=False):
                calls.append((period_type, period_value))
                incoming, acond, ubicado = {
                    ("week", "2026-W50"): (500, 400, 300),
                    ("day", "2026-12-14"): (100, 150, 100),
                    ("day", "2026-12-15"): (70, 60, 80),
                    ("day", "2026-12-16"): (30, 20, 25),
                }[(period_type, period_value)]
                return {
                    "stores": [{"store": "A", "muertos": incoming, "acondicionado": acond,
                                "ubicado": ubicado}],
                    "recovery_by_store": [{"store": "A", "dev_pzs": 0}],
                }
            module = SimpleNamespace(
                operations=operations, DATA_ROOT=Path(root),
                require_user=lambda request: {"username": "test", "role": "admin"},
                load_ops=lambda: {}, _get_recovery_fifo_rows=lambda source: [],
                _ops_source_stamp=lambda: 1,
            )
            install(module)
            with patch("reportes_dev_enlace.read", return_value={}):
                result = module.operations(None, store="Compañía", period_type="day", period_value="2026-12-15")
                row = result["stores"][0]
                self.assertEqual(row["pendiente_anterior"], 50)
                self.assertEqual(row["pendiente_anterior_ubicar"], 200)
                self.assertEqual(row["total_pzs"], 120)
                self.assertEqual(row["total_para_ubicar"], 270)
                self.assertEqual(row["pendiente_acondicionar"], 60)
                self.assertEqual(row["pendiente_ubicar"], 190)
                card = center_card_metrics(result)
                self.assertEqual(card["pendiente_ubicar"], 190)
                before = len(calls)
                result = module.operations(None, "Compañía", "day", "2026-12-16")
                row = result["stores"][0]
                self.assertEqual(row["pendiente_anterior"], 60)
                self.assertEqual(row["pendiente_anterior_ubicar"], 190)
                self.assertEqual(row["pendiente_acondicionar"], 70)
                self.assertEqual(row["pendiente_ubicar"], 195)
                self.assertEqual(len(calls), before + 1)


if __name__ == "__main__":
    unittest.main()
