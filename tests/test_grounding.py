import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from grounding import (
    CAPABILITIES_RESPONSE,
    GROUNDING_BLOCK_MESSAGE,
    GroundingDecision,
    ToolEvidenceCollector,
    guardian_recovery_response,
    normalize_empty_observation_section,
    remove_unsupported_claim_lines,
    sanitize_internal_implementation_terms,
    validate_grounding,
)


class ResponseSafetyTests(unittest.TestCase):
    def test_replaces_internal_tool_names_with_business_capabilities(self):
        response = "Uso dw_comparar_ventas para comparar los periodos."

        self.assertEqual(
            sanitize_internal_implementation_terms(response),
            CAPABILITIES_RESPONSE,
        )

    def test_keeps_business_response_without_internal_terms(self):
        response = "Puedo consultar ventas y comparar periodos."

        self.assertEqual(sanitize_internal_implementation_terms(response), response)

    def test_fills_empty_observation_section(self):
        response = "## Totales\n- Venta neta: $100\n\nObservaciones:\n"

        normalized = normalize_empty_observation_section(response)

        self.assertIn("Observaciones:\n- No se identifican patrones", normalized)


class GroundingValidationTests(unittest.TestCase):
    def test_allows_conversational_response_without_business_claims(self):
        decision = validate_grounding(
            "Hola",
            "Hola. Soy Jack, Analista Virtual de Inteligencia Comercial.",
            [],
        )

        self.assertTrue(decision.allowed)

    def test_blocks_money_claim_without_tool_evidence(self):
        decision = validate_grounding(
            "Dame la venta neta de Biffi",
            "La venta neta fue $76.432.198.",
            [],
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.safe_response, GROUNDING_BLOCK_MESSAGE)
        self.assertEqual(decision.reason, "missing_successful_tool")

    def test_blocks_numbers_copied_only_from_the_user(self):
        decision = validate_grounding(
            "La venta fue de 68241622 sin IVA y 81166320 con IVA",
            "Sin IVA: $68.241.622. Con IVA: $81.166.320.",
            [],
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "missing_successful_tool")

    def test_allows_claims_supported_by_a_successful_tool(self):
        evidence = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "success",
                "content": [
                    {
                        "text": (
                            '{"venta_neta": 68241622.0, "margen": 17031654.0, '
                            '"margen_porcentaje": 24.96, "unidades": 8567}'
                        )
                    }
                ],
            }
        ]

        decision = validate_grounding(
            "Dame las ventas de Biffi",
            (
                "Venta neta: $68.241.622. Margen: $17.031.654 (24,96%). "
                "Unidades: 8.567 unidades."
            ),
            evidence,
        )

        self.assertTrue(decision.allowed)

    def test_blocks_extra_financial_values_not_returned_by_tool(self):
        evidence = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "success",
                "content": [
                    {"text": '{"venta_neta": 68241622, "venta_bruta": 81166320}'},
                ],
            }
        ]

        decision = validate_grounding(
            "Dame la venta de Biffi",
            (
                "Sin IVA: $68.241.622. Con IVA: $81.166.320. "
                "Costo: $51.209.968. Margen: $29.956.352 (36,91%)."
            ),
            evidence,
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "unsupported_numeric_claims")
        self.assertIn("$51.209.968", decision.unsupported_claims)

    def test_does_not_accept_failed_or_date_only_tools_as_grounding(self):
        failed = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "error",
                "content": [{"text": "TIMEOUT"}],
            },
            {
                "name": "fecha_actual",
                "status": "success",
                "content": [{"text": '{"hoy": "2026-12-04"}'}],
            },
        ]

        decision = validate_grounding(
            "Dame la venta de ayer",
            "La venta fue $89.847.392.847.",
            failed,
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "missing_successful_tool")

    def test_blocks_tool_result_from_a_different_explicit_date(self):
        evidence = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "success",
                "input": {
                    "fecha_desde": "2026-10-02",
                    "fecha_hasta": "2026-10-02",
                    "id_co": 4,
                },
                "content": [{"text": '{"venta_neta": 68241622}'}],
            }
        ]

        decision = validate_grounding(
            "Dame la venta neta del 01/10/2026 del centro de operación 004",
            "Venta neta: $68.241.622.",
            evidence,
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "tool_input_mismatch")

    def test_blocks_tool_result_from_a_different_center(self):
        evidence = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "success",
                "input": {
                    "fecha_desde": "2026-10-01",
                    "fecha_hasta": "2026-10-01",
                    "id_co": 5,
                },
                "content": [{"text": '{"venta_neta": 68241622}'}],
            }
        ]

        decision = validate_grounding(
            "Dame la venta neta del 01/10/2026 del CO 004",
            "Venta neta: $68.241.622.",
            evidence,
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "tool_input_mismatch")

    def test_requires_fecha_actual_for_relative_periods(self):
        sales_call = {
            "name": "dw_ventas_por_dimension",
            "status": "success",
            "input": {
                "fecha_desde": "2026-12-03",
                "fecha_hasta": "2026-12-03",
            },
            "content": [{"text": '{"venta_neta": 68241622}'}],
        }

        blocked = validate_grounding(
            "Dame la venta de ayer",
            "Venta neta: $68.241.622.",
            [sales_call],
        )
        allowed = validate_grounding(
            "Dame la venta de ayer",
            "Venta neta: $68.241.622.",
            [
                {
                    "name": "fecha_actual",
                    "status": "success",
                    "input": {},
                    "content": [{"text": '{"ayer": "2026-12-03"}'}],
                },
                sales_call,
            ],
        )

        self.assertFalse(blocked.allowed)
        self.assertEqual(blocked.reason, "missing_date_tool")
        self.assertTrue(allowed.allowed)

    def test_blocks_raw_daily_tool_for_a_consolidated_total(self):
        decision = validate_grounding(
            "Dame la venta neta total de Biffi del 01/10/2026",
            "Venta neta total: $68.241.622.",
            [
                {
                    "name": "dw_get_ventas",
                    "status": "success",
                    "input": {
                        "fecha_desde": "2026-10-01",
                        "fecha_hasta": "2026-10-01",
                        "id_co": 4,
                    },
                    "content": [{"text": '{"venta_neta": 68241622}'}],
                }
            ],
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "invalid_tool_route")

    def test_requires_evidence_for_no_data_assertion(self):
        blocked = validate_grounding(
            "¿Hubo ventas de PLASTICO?",
            "No se encontraron registros para el periodo solicitado.",
            [],
        )
        allowed = validate_grounding(
            "¿Hubo ventas de PLASTICO?",
            "No se encontraron registros para el periodo solicitado.",
            [
                {
                    "name": "dw_ventas_por_clasificacion",
                    "status": "success",
                    "content": [{"text": "Sin datos para el periodo solicitado."}],
                }
            ],
        )

        self.assertFalse(blocked.allowed)
        self.assertTrue(allowed.allowed)

    def test_allows_clarifying_question_without_tool_call(self):
        decision = validate_grounding(
            "Dame las ventas de Biffi",
            "¿Qué periodo deseas consultar?",
            [],
        )

        self.assertTrue(decision.allowed)

    def test_allows_standalone_center_name_from_conversation_context(self):
        decision = validate_grounding(
            "¿Y qué tienda es?",
            "CO 001 = GIGANTE DEL HOGAR BAZURTO",
            [],
        )

        self.assertTrue(decision.allowed)

    def test_allows_clarification_that_repeats_a_center_identifier(self):
        decision = validate_grounding(
            "ventas del CO 001",
            "Necesito el periodo para consultar las ventas del CO 001. ¿Qué rango deseas?",
            [],
        )

        self.assertTrue(decision.allowed)

    def test_still_requires_evidence_when_center_name_includes_business_values(self):
        decision = validate_grounding(
            "¿Y qué tienda es?",
            "CO 001 = BAZURTO. Venta neta: $6.893.448.881.",
            [],
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "missing_successful_tool")


class ToolEvidenceCollectorTests(unittest.TestCase):
    def test_collects_tool_name_status_input_and_content(self):
        collector = ToolEvidenceCollector()
        event = SimpleNamespace(
            tool_use={
                "name": "dw_ventas_por_dimension",
                "input": {"fecha_desde": "2026-10-01"},
            },
            result={
                "status": "success",
                "content": [{"text": '{"venta_neta": 68241622}'}],
            },
            exception=None,
        )

        collector.after_tool_call(event)

        self.assertEqual(len(collector.calls), 1)
        self.assertEqual(collector.calls[0]["name"], "dw_ventas_por_dimension")
        self.assertEqual(collector.calls[0]["status"], "success")
        self.assertEqual(collector.calls[0]["input"]["fecha_desde"], "2026-10-01")


class UnsupportedClaimSanitizationTests(unittest.TestCase):
    def test_removes_only_lines_with_unsupported_claims(self):
        response = (
            "Venta neta: $68.241.622.\n"
            "- Observación inventada: 99,99%.\n"
            "Dato cualitativo respaldado."
        )

        sanitized = remove_unsupported_claim_lines(response, ("99,99%",))

        self.assertEqual(
            sanitized,
            "Venta neta: $68.241.622.\nDato cualitativo respaldado.",
        )

    def test_sanitized_response_can_be_revalidated(self):
        calls = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "success",
                "content": [{"text": '{"venta_neta": 68241622}'}],
            }
        ]
        response = "Venta neta: $68.241.622.\nParticipación estimada: 99,99%."
        first_decision = validate_grounding("Dame las ventas", response, calls)

        sanitized = remove_unsupported_claim_lines(
            response, first_decision.unsupported_claims
        )
        second_decision = validate_grounding("Dame las ventas", sanitized, calls)

        self.assertFalse(first_decision.allowed)
        self.assertEqual(sanitized, "Venta neta: $68.241.622.")
        self.assertTrue(second_decision.allowed)

    def test_removes_inference_about_transactions_without_transaction_evidence(self):
        evidence = [{
            "name": "dw_comparar_ventas",
            "status": "success",
            "content": [{
                "text": '{"venta_neta_actual": 384244957, "venta_neta_anterior": 495126049}'
            }],
        }]
        response = (
            "Venta actual: $384.244.957.\n"
            "- La caída sugiere una reducción en volumen de transacciones."
        )

        decision = validate_grounding("Compara ambos días", response, evidence)
        sanitized = remove_unsupported_claim_lines(
            response, decision.unsupported_claims
        )

        self.assertEqual(decision.reason, "unsupported_qualitative_claims")
        self.assertNotIn("transacciones", sanitized)
        self.assertTrue(
            validate_grounding("Compara ambos días", sanitized, evidence).allowed
        )


class GuardianClarificationTests(unittest.TestCase):
    @patch("grounding._today_bogota", return_value=date(2026, 12, 5))
    def test_accepts_relative_followup_when_tool_used_the_correct_date(self, _today):
        decision = validate_grounding(
            "¿Y las de antes de ayer?",
            "Venta neta: $495.126.049.",
            [
                {
                    "name": "dw_ventas_por_dimension",
                    "status": "success",
                    "input": {
                        "fecha_desde": "2026-12-03",
                        "fecha_hasta": "2026-12-03",
                        "id_co": 1,
                    },
                    "content": [{"text": '{"venta_neta": 495126049}'}],
                }
            ],
        )

        self.assertTrue(decision.allowed)

    @patch("grounding._today_bogota", return_value=date(2026, 12, 5))
    def test_blocks_relative_followup_when_tool_used_the_wrong_date(self, _today):
        decision = validate_grounding(
            "¿Y las de antes de ayer?",
            "Venta neta: $495.126.049.",
            [
                {
                    "name": "dw_ventas_por_dimension",
                    "status": "success",
                    "input": {
                        "fecha_desde": "2026-12-04",
                        "fecha_hasta": "2026-12-04",
                        "id_co": 1,
                    },
                    "content": [{"text": '{"venta_neta": 495126049}'}],
                }
            ],
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "missing_date_tool")

    def test_replaces_date_and_scope_mismatches_with_specific_clarifications(self):
        missing_date = guardian_recovery_response(
            "dame las ventas de ayer",
            GroundingDecision(allowed=False, reason="missing_date_tool"),
        )
        mismatched_scope = guardian_recovery_response(
            "ventas del CO 004",
            GroundingDecision(allowed=False, reason="tool_input_mismatch"),
        )

        self.assertIn("fecha exacta", missing_date)
        self.assertIn("CO", missing_date)
        self.assertIn("no coinciden", mismatched_scope)

    def test_explains_that_no_tool_was_called_when_there_is_no_evidence(self):
        response = guardian_recovery_response(
            "dame las ventas",
            GroundingDecision(allowed=False, reason="missing_successful_tool"),
        )

        self.assertIn("No consulte datos", response)
        self.assertIn("fecha exacta", response)
        self.assertNotEqual(response, GROUNDING_BLOCK_MESSAGE)

    def test_explains_that_the_query_failed_when_every_tool_errored(self):
        decision = validate_grounding(
            "dame las ventas de Biffi",
            "La venta fue $89.847.392.847.",
            [
                {
                    "name": "dw_ventas_por_dimension",
                    "status": "error",
                    "content": [{"text": "TIMEOUT"}],
                }
            ],
        )

        response = guardian_recovery_response("dame las ventas de Biffi", decision)

        self.assertEqual(decision.reason, "missing_successful_tool")
        self.assertEqual(decision.failed_tool_calls, 1)
        self.assertIn("No fue posible consultar", response)
        self.assertNotEqual(response, GROUNDING_BLOCK_MESSAGE)

    def test_explains_how_to_recover_observation_without_current_evidence(self):
        response = guardian_recovery_response(
            "¿Por qué no tienes observaciones?",
            GroundingDecision(allowed=False, reason="missing_successful_tool"),
        )

        self.assertIn("volver a consultar", response)
        self.assertIn("comparar los periodos", response)
        self.assertNotEqual(response, GROUNDING_BLOCK_MESSAGE)


class SanitizationPrecisionTests(unittest.TestCase):
    def test_does_not_delete_lines_that_only_share_digits_with_the_claim(self):
        response = (
            "Periodo: 01/11/2026 al 30/11/2026.\n"
            "- Hubo 2 categorias sin ventas.\n"
            "Venta neta: $2.233.006."
        )

        sanitized = remove_unsupported_claim_lines(response, ("2",))

        self.assertIn("01/11/2026", sanitized)
        self.assertIn("$2.233.006", sanitized)
        self.assertNotIn("2 categorias", sanitized)

    def test_matches_a_claim_written_with_different_spacing(self):
        response = "Venta neta: $ 13.355.085.\nOtra linea."

        sanitized = remove_unsupported_claim_lines(response, ("$13.355.085",))

        self.assertEqual(sanitized, "Otra linea.")

    def test_allows_percentages_rounded_by_the_model(self):
        evidence = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "success",
                "content": [{"text": '{"margen_porcentaje": 31.9912}'}],
            }
        ]

        decision = validate_grounding("Dame el margen", "Margen: 32%.", evidence)

        self.assertTrue(decision.allowed)

    def test_allows_counts_derived_from_the_evidence_lists(self):
        evidence = [
            {
                "name": "dw_clasificaciones",
                "status": "success",
                "content": [
                    {"text": '{"data": [{"id": 11}, {"id": 12}, {"id": 13}, {"id": 14}]}'}
                ],
            }
        ]

        decision = validate_grounding(
            "Cuantas categorias de jugueteria hay?",
            "Hay 4 categorias de jugueteria.",
            evidence,
        )

        self.assertTrue(decision.allowed)

    def test_allows_absence_of_data_statements_about_transactions(self):
        evidence = [
            {
                "name": "dw_ventas_por_clasificacion",
                "status": "success",
                "content": [{"text": '{"total_unidades": 0}'}],
            }
        ]

        decision = validate_grounding(
            "Hubo ventas de PLASTICO?",
            "No hay transacciones registradas en ese periodo para esa tienda: 0 unidades.",
            evidence,
        )

        self.assertTrue(decision.allowed)

    def test_allows_questions_that_mention_transactions(self):
        evidence = [
            {
                "name": "dw_ventas_por_dimension",
                "status": "success",
                "input": {"fecha_desde": "2026-11-01", "fecha_hasta": "2026-11-01"},
                "content": [{"text": '{"unidades": 1206}'}],
            }
        ]

        decision = validate_grounding(
            "Que paso el 01/11/2026?",
            "Se vendieron 1.206 unidades. Deseas capturar transacciones de otro periodo?",
            evidence,
        )

        self.assertTrue(decision.allowed)


if __name__ == "__main__":
    unittest.main()
