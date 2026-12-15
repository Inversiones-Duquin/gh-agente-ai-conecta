# -*- coding: utf-8 -*-
"""Validación determinista de evidencia para respuestas del agente."""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from strands.hooks import AfterToolCallEvent, HookRegistry


GROUNDING_BLOCK_MESSAGE = (
    "No fue posible validar la información con datos del sistema. "
    "Intenta nuevamente."
)

CAPABILITIES_RESPONSE = (
    "Puedo consultar ventas, márgenes, inventario, productos, clientes, "
    "proveedores y comparar periodos. Los detalles técnicos internos no se exponen."
)

_CURRENCY_RE = re.compile(
    r"\$\s*-?\d(?:[\d.,]*\d)?(?:\s*[kKmMbB])?",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"-?\d(?:[\d.,]*\d)?\s*%")
_QUANTITY_RE = re.compile(
    r"(?P<value>-?\d(?:[\d.,]*\d)?)\s+"
    r"(?P<unit>unidades?|unds?\.?|productos?|clientes?|registros?|"
    r"tiendas?|categor[ií]as?|referencias?|transacciones?)\b",
    re.IGNORECASE,
)
_CENTER_RE = re.compile(
    r"\b(?:centro\s+de\s+operaci[oó]n|CO)\s*(?:n[uú]mero\s*)?(?P<value>0*\d+)\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"(?<![\w])-?\d(?:[\d.,]*\d)?(?![\w])")
_NO_DATA_RE = re.compile(
    r"\b(?:no\s+se\s+encontraron|sin\s+datos|sin\s+ventas|no\s+registr[oó]\s+ventas)\b",
    re.IGNORECASE,
)
_EXPLICIT_DMY_DATE_RE = re.compile(
    r"\b(?P<day>0?[1-9]|[12]\d|3[01])/(?P<month>0?[1-9]|1[0-2])/(?P<year>20\d{2})\b"
)
_EXPLICIT_ISO_DATE_RE = re.compile(
    r"\b(?P<year>20\d{2})-(?P<month>0[1-9]|1[0-2])-(?P<day>0[1-9]|[12]\d|3[01])\b"
)
_RELATIVE_DATE_RE = re.compile(
    r"\b(?:hoy|ayer|anteayer|este\s+mes|mes\s+pasado|[uú]ltimo\s+mes)\b",
    re.IGNORECASE,
)
_PROMPT_CENTER_RE = re.compile(
    r"\b(?:centro\s+de\s+operaci[oó]n|CO|almac[eé]n)\s*(?:n[uú]mero\s*)?(?P<value>0*\d+)\b",
    re.IGNORECASE,
)
_AGGREGATE_RE = re.compile(
    r"\b(?:total(?:es)?|venta\s+neta|costo\s+de\s+venta|margen)\b",
    re.IGNORECASE,
)
# Una negacion de datos no es una inferencia causal sobre una metrica.
_NEGATION_RE = re.compile(
    r"\b(?:no\s+hay|no\s+hubo|no\s+se\s+encontraron|no\s+se\s+registraron|"
    r"no\s+registr[oó]|sin\s+transacciones|sin\s+datos|sin\s+ventas)\b",
    re.IGNORECASE,
)

# Estos identificadores pertenecen a la implementación y nunca deben llegar al
# usuario. El modelo puede verlos para seleccionar herramientas, por lo que se
# aplica una segunda defensa determinista sobre la respuesta final.
_INTERNAL_IMPLEMENTATION_RE = re.compile(
    r"\b(?:dw_[a-z0-9_]+|search_knowledge_base|generar_reporte_ventas|"
    r"fecha_actual|MCP|API|endpoint|AWS|Lambda|JSON|Bedrock)\b",
    re.IGNORECASE,
)
_OBSERVATION_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:observaciones?|hallazgos?|inferencia)\s*:?\s*$",
    re.IGNORECASE,
)
_MARKDOWN_HEADING_RE = re.compile(r"^\s*#{1,6}\s+\S+")
OBSERVATIONS_FALLBACK = (
    "No se identifican patrones con un único periodo o registro; "
    "se requiere una base comparativa."
)

_QUALITATIVE_INFERENCE_RULES = (
    (
        re.compile(r"\b(?:transaccionalidad|transacciones?|tr[aá]fico)\b", re.IGNORECASE),
        re.compile(
            r"\b(?:transacciones?|cantidad_transacciones|numero_transacciones|"
            r"num_transacciones|tickets?|tr[aá]fico)\b",
            re.IGNORECASE,
        ),
    ),
    (
        re.compile(r"\bmix(?:\s+de\s+productos?)?\b", re.IGNORECASE),
        re.compile(r"\b(?:id_item|producto|categoria|marca)\b", re.IGNORECASE),
    ),
    (
        re.compile(r"\b(?:unidades?|cantidad(?:es)?\s+vendidas?)\b", re.IGNORECASE),
        re.compile(r"\b(?:unidades?|cant_vendida|cantidad_vendida)\b", re.IGNORECASE),
    ),
)

_GROUNDING_TOOL_NAMES = {
    "search_knowledge_base",
    "generar_reporte_ventas",
}


def sanitize_internal_implementation_terms(response: str) -> str:
    """Sustituye cualquier respuesta que revele detalles técnicos internos."""

    normalized = str(response or "").strip()
    if _INTERNAL_IMPLEMENTATION_RE.search(normalized):
        return CAPABILITIES_RESPONSE
    return normalized


def normalize_empty_observation_section(
    response: str, calls: Iterable[dict[str, Any]] = ()
) -> str:
    """Evita publicar un encabezado de observaciones sin contenido."""

    lines = response.splitlines()
    if not lines:
        return response.strip()

    has_comparison = any(
        str(call.get("name", "")) == "dw_comparar_ventas"
        and str(call.get("status", "")).lower() == "success"
        for call in calls
    )
    fallback = (
        "No se generaron observaciones adicionales con la evidencia consultada."
        if has_comparison
        else OBSERVATIONS_FALLBACK
    )

    normalized: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not _OBSERVATION_HEADING_RE.match(line):
            normalized.append(line)
            index += 1
            continue

        next_index = index + 1
        while next_index < len(lines) and not lines[next_index].strip():
            next_index += 1
        section_is_empty = (
            next_index >= len(lines)
            or bool(_MARKDOWN_HEADING_RE.match(lines[next_index]))
        )
        normalized.append(line)
        if section_is_empty:
            normalized.append(f"- {fallback}")
        index += 1

    return "\n".join(normalized).strip()


@dataclass(frozen=True)
class NumericClaim:
    kind: str
    raw: str
    value: Decimal | None


@dataclass(frozen=True)
class GroundingDecision:
    allowed: bool
    reason: str = ""
    unsupported_claims: tuple[str, ...] = ()
    failed_tool_calls: int = 0
    safe_response: str = GROUNDING_BLOCK_MESSAGE


@dataclass
class ToolEvidenceCollector:
    """Captura usos y resultados de herramientas de una sola invocación."""

    calls: list[dict[str, Any]] = field(default_factory=list)

    def register_hooks(self, registry: HookRegistry, **_: Any) -> None:
        registry.add_callback(AfterToolCallEvent, self.after_tool_call)

    def after_tool_call(self, event: AfterToolCallEvent) -> None:
        tool_use = event.tool_use or {}
        result = event.result or {}
        status = str(result.get("status") or ("error" if event.exception else "unknown"))
        self.calls.append(
            {
                "name": str(tool_use.get("name", "")),
                "input": copy.deepcopy(tool_use.get("input", {})),
                "status": status,
                "content": copy.deepcopy(result.get("content", [])),
            }
        )


def guardian_recovery_response(
    prompt: str, decision: GroundingDecision
) -> str:
    """Convierte fallos corregibles en solicitudes de aclaración útiles."""

    if decision.reason == "missing_date_tool":
        return (
            "No pude confirmar de forma segura la fecha relativa de la consulta. "
            "Indícame la fecha exacta (DD/MM/AAAA) y el CO, o escribe "
            "“todas las tiendas”."
        )
    if decision.reason == "tool_input_mismatch":
        return (
            "La fecha o el centro interpretados no coinciden con tu solicitud. "
            "Confírmame la fecha exacta y el CO que deseas consultar."
        )
    if decision.reason == "missing_successful_tool" and re.search(
        r"\b(?:observaciones?|hallazgos?|an[aá]lisis|comparaci[oó]n|comparar)\b",
        prompt,
        re.IGNORECASE,
    ):
        return (
            "Para darte observaciones cuantitativas necesito volver a consultar "
            "y comparar los periodos con el mismo alcance. Reformula la solicitud "
            "indicando los dos periodos que deseas comparar."
        )
    if decision.reason == "missing_successful_tool":
        if decision.failed_tool_calls > 0:
            return (
                "No fue posible consultar la informacion en este momento. "
                "Intenta nuevamente en unos segundos."
            )
        return (
            "No consulte datos del sistema para esta respuesta. Indicame la "
            "fecha exacta (DD/MM/AAAA) y el centro de operacion para volver a "
            "consultarlo."
        )
    return decision.safe_response


def _today_bogota() -> date:
    return datetime.now(ZoneInfo("America/Bogota")).date()


def _expected_relative_date(prompt: str) -> str | None:
    """Resuelve fechas relativas simples sin depender del modelo."""

    normalized = re.sub(r"\s+", " ", prompt.lower())
    if re.search(r"\b(?:antes de ayer|anteayer)\b", normalized):
        days = 2
    elif re.search(r"\bayer\b", normalized):
        days = 1
    elif re.search(r"\bhoy\b", normalized):
        days = 0
    else:
        return None
    return (_today_bogota() - timedelta(days=days)).isoformat()


def _is_grounding_tool(name: str) -> bool:
    return name.startswith("dw_") or name in _GROUNDING_TOOL_NAMES


def _successful_evidence_calls(calls: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        call
        for call in calls
        if str(call.get("status", "")).lower() == "success"
        and _is_grounding_tool(str(call.get("name", "")))
    ]


def _parse_number(raw: str) -> Decimal | None:
    value = raw.strip().replace("\u00a0", "").replace(" ", "")
    value = value.replace("$", "").replace("%", "")

    # Las abreviaturas monetarias son ambiguas en formato colombiano ($1.252M).
    # Se bloquean para obligar al modelo a usar el valor exacto de la herramienta.
    if value and value[-1:].lower() in {"k", "m", "b"}:
        return None

    value = re.sub(r"[^0-9,.-]", "", value)
    if not value or value in {"-", ".", ","}:
        return None

    sign = "-" if value.startswith("-") else ""
    value = value.lstrip("-")

    if "," in value and "." in value:
        decimal_separator = "," if value.rfind(",") > value.rfind(".") else "."
        thousands_separator = "." if decimal_separator == "," else ","
        value = value.replace(thousands_separator, "")
        value = value.replace(decimal_separator, ".")
    elif "," in value or "." in value:
        separator = "," if "," in value else "."
        parts = value.split(separator)
        if len(parts) > 2 and all(len(part) == 3 for part in parts[1:]):
            value = "".join(parts)
        elif len(parts) == 2 and len(parts[1]) == 3:
            value = "".join(parts)
        elif len(parts) == 2:
            value = "".join(parts[:-1]) + "." + parts[-1]
        else:
            value = "".join(parts[:-1]) + "." + parts[-1]

    try:
        return Decimal(sign + value)
    except InvalidOperation:
        return None


def _extract_claims(response: str) -> list[NumericClaim]:
    claims: list[NumericClaim] = []
    occupied: list[tuple[int, int]] = []

    for kind, pattern in (("currency", _CURRENCY_RE), ("percentage", _PERCENT_RE)):
        for match in pattern.finditer(response):
            raw = match.group(0).strip()
            claims.append(NumericClaim(kind, raw, _parse_number(raw)))
            occupied.append(match.span())

    for match in _QUANTITY_RE.finditer(response):
        prefix = response[max(0, match.start() - 8) : match.start()].lower()
        if re.search(r"\btop\s*$", prefix):
            continue
        if any(start <= match.start() < end for start, end in occupied):
            continue
        raw = match.group("value")
        claims.append(NumericClaim("quantity", raw, _parse_number(raw)))

    for match in _CENTER_RE.finditer(response):
        raw = match.group("value")
        claims.append(NumericClaim("identifier", raw, _parse_number(raw)))

    # Mantener el orden de aparición y evitar validar dos veces el mismo valor textual.
    unique: list[NumericClaim] = []
    seen: set[tuple[str, str]] = set()
    for claim in claims:
        key = (claim.kind, claim.raw)
        if key not in seen:
            seen.add(key)
            unique.append(claim)
    return unique


def _collect_list_lengths(value: Any, acc: list[Decimal]) -> None:
    """Acumula la longitud de cada lista presente en la evidencia."""
    if isinstance(value, list):
        acc.append(Decimal(len(value)))
        for item in value:
            _collect_list_lengths(item, acc)
    elif isinstance(value, dict):
        for item in value.values():
            _collect_list_lengths(item, acc)


def _evidence_numbers(calls: Iterable[dict[str, Any]]) -> list[Decimal]:
    all_calls = list(calls)
    evidence_text = json.dumps(all_calls, ensure_ascii=False, default=str)
    numbers: list[Decimal] = []
    for match in _NUMBER_RE.finditer(evidence_text):
        value = _parse_number(match.group(0))
        if value is not None:
            numbers.append(value)

    # Los conteos de elementos ("4 categorias", "30 productos") son cifras
    # derivadas de la evidencia, no invenciones del modelo.
    lengths: list[Decimal] = []
    for call in all_calls:
        content = call.get("content") or []
        if not isinstance(content, list):
            continue
        for block in content:
            text = block.get("text") if isinstance(block, dict) else None
            if not isinstance(text, str):
                continue
            try:
                payload = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                continue
            _collect_list_lengths(payload, lengths)
    numbers.extend(lengths)
    return numbers


def _decimals_written(raw: str) -> int:
    """Decimales que escribio el modelo, para tolerar su redondeo."""
    match = re.search(r"\d(?:[\d.,]*\d)?", raw)
    if not match:
        return 0
    text = match.group(0)
    for separator in (",", "."):
        if separator in text:
            return len(text.rsplit(separator, 1)[-1])
    return 0


def _claim_tolerance(claim: NumericClaim) -> Decimal | None:
    if claim.kind == "currency":
        return Decimal("0.51")
    if claim.kind == "percentage":
        decimals = _decimals_written(claim.raw)
        return max(Decimal("0.02"), (Decimal(10) ** -decimals) / 2)
    if claim.kind == "quantity" and claim.value is not None:
        # El modelo redondea unidades: un conteo entero admite +-0.5.
        if claim.value == claim.value.to_integral_value():
            return Decimal("0.5")
    return None


def _claim_is_supported(claim: NumericClaim, evidence: Iterable[Decimal]) -> bool:
    if claim.value is None:
        return False

    tolerance = _claim_tolerance(claim)
    for candidate in evidence:
        difference = abs(candidate - claim.value)
        if tolerance is not None and difference <= tolerance:
            return True
        if claim.kind == "percentage" and tolerance is not None:
            if abs(candidate * Decimal("100") - claim.value) <= tolerance:
                return True
        if claim.kind in {"quantity", "identifier"} and difference == 0:
            return True
    return False


def _unsupported_qualitative_lines(
    response: str, calls: Iterable[dict[str, Any]]
) -> tuple[str, ...]:
    """Detecta inferencias sobre métricas que las herramientas no entregaron."""

    evidence_text = json.dumps(list(calls), ensure_ascii=False, default=str)
    unsupported: list[str] = []
    for line in response.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # Ni una pregunta ni una negacion de datos son inferencias causales.
        if stripped.endswith("?"):
            continue
        if _NEGATION_RE.search(stripped):
            continue
        for claim_pattern, evidence_pattern in _QUALITATIVE_INFERENCE_RULES:
            if claim_pattern.search(stripped) and not evidence_pattern.search(evidence_text):
                unsupported.append(stripped)
                break
    return tuple(unsupported)


def _claim_regex(claim: str) -> re.Pattern[str]:
    """Patron laxo: tolera espacios entre los caracteres del claim.

    Asi un claim extraido como "$13.355.085" encuentra su linea aunque el modelo
    la haya escrito como "$ 13.355.085".
    """
    body = r"\s*".join(re.escape(ch) for ch in claim if not ch.isspace())
    return re.compile(body)


def _line_contains_claim(line: str, pattern: re.Pattern[str]) -> bool:
    """True si la linea contiene el claim sin ser parte de un numero mayor.

    Evita que un claim corto como "2" borre lineas con fechas ("2026") o con
    cifras mayores ("$2.233.006"), y que "99,99%" deje de matchear por el punto
    final de la oracion.
    """
    for match in pattern.finditer(line):
        start, end = match.span()
        before = line[start - 1] if start > 0 else ""
        after = line[end] if end < len(line) else ""
        if before.isdigit():
            continue
        if before in ".," and start > 1 and line[start - 2].isdigit():
            continue
        if after.isdigit():
            continue
        if after in ".," and end + 1 < len(line) and line[end + 1].isdigit():
            continue
        return True
    return False


def remove_unsupported_claim_lines(
    response: str, unsupported_claims: Iterable[str]
) -> str:
    """Elimina líneas completas que contienen cifras no respaldadas.

    Se conserva el resto de la respuesta para no reemplazar una consulta útil por
    un error genérico cuando solo una observación secundaria fue calculada por el
    modelo. La respuesta resultante debe validarse nuevamente antes de enviarse.
    """

    unsupported = tuple(
        claim.strip() for claim in unsupported_claims if str(claim).strip()
    )
    if not unsupported:
        return response.strip()

    patterns = tuple(_claim_regex(claim) for claim in unsupported)
    kept_lines = [
        line
        for line in response.splitlines()
        if not any(_line_contains_claim(line, pattern) for pattern in patterns)
    ]
    return "\n".join(kept_lines).strip()


def _explicit_dates(prompt: str) -> tuple[str, ...]:
    dates: list[str] = []
    for pattern in (_EXPLICIT_DMY_DATE_RE, _EXPLICIT_ISO_DATE_RE):
        for match in pattern.finditer(prompt):
            normalized = (
                f"{match.group('year')}-{int(match.group('month')):02d}-"
                f"{int(match.group('day')):02d}"
            )
            if normalized not in dates:
                dates.append(normalized)
    return tuple(dates)


def _normalized_center(value: Any) -> str:
    digits = re.sub(r"\D", "", str(value))
    return digits.lstrip("0") or "0"


def _validate_tool_selection(
    prompt: str,
    response: str,
    claims: list[NumericClaim],
    calls: list[dict[str, Any]],
    successful_calls: list[dict[str, Any]],
) -> str | None:
    quantitative_claim = any(
        claim.kind in {"currency", "percentage", "quantity"} for claim in claims
    )
    if not quantitative_claim:
        return None

    inputs_text = json.dumps(
        [call.get("input", {}) for call in successful_calls],
        ensure_ascii=False,
        default=str,
    )

    if _RELATIVE_DATE_RE.search(prompt):
        has_date_tool = any(
            call.get("name") == "fecha_actual"
            and str(call.get("status", "")).lower() == "success"
            for call in calls
        )
        expected_date = _expected_relative_date(prompt)
        has_deterministic_date = bool(
            expected_date and expected_date in inputs_text
        )
        if not has_date_tool and not has_deterministic_date:
            return "missing_date_tool"
    dates = _explicit_dates(prompt)
    if dates and any(date not in inputs_text for date in dates):
        return "tool_input_mismatch"

    center_match = _PROMPT_CENTER_RE.search(prompt)
    if center_match:
        requested_center = _normalized_center(center_match.group("value"))
        used_centers = {
            _normalized_center(call.get("input", {}).get("id_co"))
            for call in successful_calls
            if call.get("input", {}).get("id_co") is not None
        }
        if requested_center not in used_centers:
            return "tool_input_mismatch"

    if _AGGREGATE_RE.search(prompt + "\n" + response):
        data_tool_names = {
            str(call.get("name", ""))
            for call in successful_calls
            if str(call.get("name", "")).startswith("dw_")
        }
        if data_tool_names == {"dw_get_ventas"}:
            return "invalid_tool_route"

    return None


def validate_grounding(
    prompt: str,
    response: str,
    calls: Iterable[dict[str, Any]],
) -> GroundingDecision:
    """Bloquea afirmaciones cuantitativas sin evidencia exitosa del turno actual."""

    all_calls = list(calls)
    claims = _extract_claims(response)
    asserts_no_data = bool(_NO_DATA_RE.search(response))
    requires_data_evidence = any(
        claim.kind in {"currency", "percentage", "quantity"}
        for claim in claims
    )

    # Un identificador aislado (por ejemplo, "CO 001 = BAZURTO") puede provenir
    # del contexto conversacional ya validado. Si la respuesta también incluye
    # cifras de negocio, el identificador vuelve a validarse contra la evidencia.
    if not requires_data_evidence and not asserts_no_data:
        return GroundingDecision(allowed=True)

    successful_calls = _successful_evidence_calls(all_calls)
    if not successful_calls:
        failed = sum(
            1
            for call in all_calls
            if str(call.get("status", "")).lower() != "success"
        )
        return GroundingDecision(
            allowed=False,
            reason="missing_successful_tool",
            failed_tool_calls=failed,
        )

    selection_error = _validate_tool_selection(
        prompt,
        response,
        claims,
        all_calls,
        successful_calls,
    )
    if selection_error:
        return GroundingDecision(allowed=False, reason=selection_error)

    unsupported_qualitative = _unsupported_qualitative_lines(
        response, successful_calls
    )
    if unsupported_qualitative:
        return GroundingDecision(
            allowed=False,
            reason="unsupported_qualitative_claims",
            unsupported_claims=unsupported_qualitative,
        )

    evidence = _evidence_numbers(successful_calls)
    unsupported = tuple(
        claim.raw for claim in claims if not _claim_is_supported(claim, evidence)
    )
    if unsupported:
        return GroundingDecision(
            allowed=False,
            reason="unsupported_numeric_claims",
            unsupported_claims=unsupported,
        )

    return GroundingDecision(allowed=True)
