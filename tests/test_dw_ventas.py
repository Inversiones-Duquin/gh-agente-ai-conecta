import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcps"))

from i2dw.dw_ventas import comparar_ventas, top_productos, ventas_por_dimension


def _api_result(payload):
    return {
        "status": "success",
        "content": [{"text": json.dumps(payload, ensure_ascii=False)}],
    }


class VentasPorDimensionTests(unittest.TestCase):
    @patch("i2dw.dw_ventas.call_api")
    def test_returns_deterministic_consolidated_totals_from_all_rows(self, call_api):
        call_api.return_value = _api_result(
            {
                "status": "success",
                "data": [
                    {
                        "id_co": "001",
                        "co": "BAZURTO",
                        "cant_vendida": 5,
                        "neto": 100.0,
                        "subtotal": 80.0,
                        "margen": 20.0,
                        "margen_porcentaje": 25.0,
                    },
                    {
                        "id_co": "002",
                        "co": "CENTRO",
                        "cant_vendida": 7,
                        "neto": 300.0,
                        "subtotal": 250.0,
                        "margen": 50.0,
                        "margen_porcentaje": 20.0,
                    },
                ],
            }
        )

        result = ventas_por_dimension(
            "co", "2026-11-01", "2026-11-30", limit=1
        )
        payload = json.loads(result["content"][1]["text"])

        self.assertEqual(call_api.call_args.args[2]["limit"], 500)
        self.assertEqual(payload["totales"]["venta_neta"], 400.0)
        self.assertEqual(payload["totales"]["margen"], 70.0)
        self.assertEqual(payload["totales"]["unidades"], 12)
        self.assertEqual(payload["totales"]["margen_porcentaje"], 21.21)
        self.assertEqual(payload["total_registros"], 2)
        self.assertEqual(len(payload["registros"]), 1)
        self.assertEqual(
            payload["registros"][0]["participacion_venta_porcentaje"], 25.0
        )


class CompararVentasTests(unittest.TestCase):
    @patch("i2dw.dw_ventas.call_api")
    def test_compares_periods_and_preserves_center_identity(self, call_api):
        call_api.side_effect = [
            _api_result({
                "data": [{
                    "id_co": "001",
                    "co": "GIGANTE DEL HOGAR BAZURTO",
                    "neto": 384244957,
                    "margen": 86303971,
                    "margen_porcentaje": 26.66,
                }]
            }),
            _api_result({
                "data": [{
                    "id_co": "001",
                    "co": "GIGANTE DEL HOGAR BAZURTO",
                    "neto": 495126049,
                    "margen": 108095367,
                    "margen_porcentaje": 25.96,
                }]
            }),
        ]

        result = comparar_ventas(
            "2026-12-04", "2026-12-04", "2026-12-03", "2026-12-03", id_co=1
        )
        payload = json.loads(result["content"][0]["text"])

        self.assertEqual(payload["diferencia_neta"], -110881092)
        self.assertEqual(payload["variacion_neta_absoluta"], 110881092)
        self.assertEqual(payload["crecimiento_neta_pct"], -22.39)
        self.assertEqual(payload["variacion_neta_pct_absoluta"], 22.39)
        self.assertEqual(payload["variacion_margen_absoluta"], 21791396)
        self.assertEqual(payload["centros_reportados"], 1)
        self.assertEqual(payload["comparacion_por_centro"][0]["id_centro"], "001")
        self.assertEqual(
            payload["comparacion_por_centro"][0]["nombre_centro"],
            "GIGANTE DEL HOGAR BAZURTO",
        )

    @patch("i2dw.dw_ventas.call_api")
    def test_keeps_percentage_variations_null_when_previous_period_is_zero(self, call_api):
        call_api.side_effect = [
            _api_result({"data": [{"id_co": "001", "neto": 100, "margen": 20}]}),
            _api_result({"data": [{"id_co": "001", "neto": 0, "margen": 0}]}),
        ]

        result = comparar_ventas(
            "2026-12-04", "2026-12-04", "2026-12-03", "2026-12-03", id_co=1
        )
        payload = json.loads(result["content"][0]["text"])

        self.assertIsNone(payload["crecimiento_neta_pct"])
        self.assertIsNone(payload["variacion_neta_pct_absoluta"])
        self.assertIsNone(payload["crecimiento_margen_pct"])
        self.assertIsNone(payload["variacion_margen_pct_absoluta"])


class TopProductosTests(unittest.TestCase):
    @patch("i2dw.dw_ventas.call_api")
    def test_adds_margin_fields_to_the_tool_evidence(self, call_api):
        call_api.return_value = _api_result(
            {
                "status": "success",
                "data": [
                    {
                        "id_item": 927,
                        "descripcion_item": "VASO SIENA BEBIDAS CRISTAR",
                        "cant_vendida": 581.0,
                        "venta_costo": 1044254.54,
                        "venta_neta": 1533840.0,
                    }
                ],
            }
        )

        result = top_productos(
            1, "2026-11-30", "2026-11-30", id_co=1
        )
        payload = json.loads(result["content"][1]["text"])
        product = payload["productos"][0]

        self.assertEqual(call_api.call_args.args[2]["ordenar_por"], "cantidad")
        self.assertEqual(product["margen"], 489585.46)
        self.assertEqual(product["margen_porcentaje"], 31.92)
        self.assertIn("Cifras exactas", result["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
