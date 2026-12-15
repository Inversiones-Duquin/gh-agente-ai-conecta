# Guardián de evidencia del agente

## Objetivo

El guardián evita que Jack entregue cifras de negocio que no estén respaldadas por
una herramienta ejecutada correctamente durante el turno actual.

Es una validación determinística implementada en Python. No utiliza otro modelo de
IA y no modifica los permisos del Data Warehouse.

## Ubicación en el flujo

```text
Usuario
  -> AgentCore Runtime
  -> Haiku 4.5 + herramientas
  -> respuesta candidata del modelo
  -> guardián de evidencia
       -> permitir respuesta
       -> eliminar líneas no respaldadas y volver a validar
       -> bloquear respuesta completa
  -> frontend
```

La validación de evidencia se ejecuta **después** de que el modelo genera la
respuesta. Por esta razón, una solicitud bloqueada en esa etapa ya consumió tokens
y pudo haber ejecutado consultas al DW. La validación no consume tokens
adicionales.

Antes de validar las cifras se aplica una defensa de confidencialidad. Si la
respuesta contiene identificadores internos como nombres de funciones, APIs,
MCP o servicios de AWS, se sustituye por una descripción de capacidades de negocio
sin detalles técnicos. Esta defensa es determinística y no depende de que el modelo
respete el prompt.

En seguimientos como `¿y ayer?` o `¿y antes de ayer?`, el agente conserva el último
CO y los demás filtros explícitos. El runtime resuelve de forma determinística las
fechas relativas simples y comprueba que coincidan con los parámetros enviados a
la herramienta.

## Componentes

### `ToolEvidenceCollector`

Se registra como un hook `AfterToolCallEvent` de Strands. Por cada herramienta
ejecutada almacena una copia de:

```json
{
  "name": "dw_ventas_por_dimension",
  "input": {
    "fecha_desde": "2026-12-04",
    "fecha_hasta": "2026-12-04"
  },
  "status": "success",
  "content": [
    { "text": "{...resultado de la herramienta...}" }
  ]
}
```

El colector se crea de nuevo para cada invocación. Las cifras escritas por el
usuario, recuperadas de memoria o producidas en turnos anteriores no se consideran
evidencia del turno actual.

### `validate_grounding`

Recibe:

1. El mensaje actual del usuario.
2. La respuesta candidata generada por el modelo.
3. Las herramientas capturadas por `ToolEvidenceCollector`.

Retorna un `GroundingDecision` con:

- `allowed`: indica si la respuesta puede enviarse.
- `reason`: motivo técnico del bloqueo.
- `unsupported_claims`: cifras sin respaldo.
- `safe_response`: mensaje seguro que sustituye la respuesta bloqueada.

## Qué se considera evidencia válida

Una llamada sirve como evidencia de datos cuando:

- su estado es `success`; y
- el nombre comienza por `dw_`, o es `search_knowledge_base` o
  `generar_reporte_ventas`.

`fecha_actual` se registra y se usa para validar periodos relativos, pero no es una
fuente suficiente para respaldar cifras financieras.

Las herramientas fallidas, con timeout o estado diferente de `success`, no sirven
como evidencia.

## Afirmaciones detectadas

El guardián analiza la respuesta y extrae:

| Tipo | Ejemplos |
|---|---|
| Moneda | `$42.479.598.727`, `$489.585` |
| Porcentaje | `28,98%`, `31.92%` |
| Cantidad | `581 unidades`, `31 tiendas`, `10 productos` |
| Identificador de centro | `CO 004`, `centro de operación 12` |
| Ausencia de datos | `sin datos`, `sin ventas`, `no se encontraron registros` |

Las respuestas conversacionales que no contienen estas afirmaciones pueden pasar
sin ejecutar herramientas. Por ejemplo, un saludo o una pregunta aclaratoria.

Un identificador de centro aislado también puede responderse desde el contexto
conversacional previamente validado. Por ejemplo,
`CO 001 = GIGANTE DEL HOGAR BAZURTO` no obliga a repetir una consulta. Si la misma
respuesta incluye ventas, margen, porcentajes o cantidades, vuelve a exigirse
evidencia del turno actual.

## Normalización numérica

El parser acepta formatos colombianos e internacionales:

- `42.479.598.727`
- `42,479,598,727`
- `28,98`
- `28.98`

Las abreviaturas monetarias como `$1.2M`, `$50K` o `$2B` se consideran ambiguas y
se bloquean. El modelo debe usar cifras exactas.

## Validaciones

### 1. Existencia de una fuente exitosa

Si la respuesta contiene cifras o afirma que no existen datos, debe existir al
menos una herramienta de evidencia ejecutada correctamente.

### 2. Periodos relativos

Si el usuario usa `hoy`, `ayer`, `anteayer` o `antes de ayer`, la fecha debe quedar
respaldada de una de estas dos formas:

1. el agente ejecuta `fecha_actual`; o
2. el runtime calcula la fecha en la zona `America/Bogota` y confirma que coincide
   con `fecha_desde`/`fecha_hasta` de la herramienta.

Para periodos relativos más amplios, como `este mes`, `mes pasado` o `último mes`,
se mantiene el requisito de ejecutar `fecha_actual`.

### 3. Fechas explícitas

Una fecha indicada por el usuario en formato `DD/MM/AAAA` o `AAAA-MM-DD` debe
aparecer normalizada en los parámetros de la herramienta utilizada.

Ejemplo: si el usuario solicita `01/10/2026`, una consulta ejecutada para
`02/10/2026` se bloquea aunque devuelva una cifra válida.

### 4. Centro de operación explícito

Si el usuario indica un identificador como `CO 004`, el valor `id_co` de la
herramienta debe coincidir, ignorando ceros a la izquierda.

La validación actual aplica a identificadores numéricos explícitos. Los nombres de
sedes, como `Bazurto`, dependen de la resolución realizada por las herramientas y
de los permisos del API.

### 5. Ruta de herramienta

Una respuesta consolidada no puede respaldarse únicamente con
`dw_get_ventas`, porque esa herramienta devuelve filas diarias crudas. Para
totales y rankings debe utilizarse `dw_ventas_por_dimension`.

Como medida preventiva adicional, `dw_get_ventas` ya no forma parte de las
herramientas expuestas al modelo. La regla permanece en el guardián como defensa
en profundidad.

### 6. Coincidencia de cifras

Cada cifra de la respuesta se busca dentro de la evidencia serializada de las
herramientas exitosas del turno.

| Tipo | Tolerancia |
|---|---:|
| Moneda | ± 0,51 |
| Porcentaje | ± 0,02 |
| Cantidad | coincidencia exacta |
| Identificador | coincidencia exacta |

Para porcentajes también se acepta que la herramienta entregue una fracción; por
ejemplo, `0.2898` puede respaldar `28,98%`.

La tolerancia monetaria permite presentar valores redondeados al peso sin aceptar
diferencias materiales.

## Decisiones posibles

| Motivo | Significado | Acción |
|---|---|---|
| Sin motivo | Todas las validaciones pasaron | Publicar |
| `missing_successful_tool` | No existe una fuente de datos exitosa en el turno actual | Bloquear; para análisis, solicitar una comparación explícita |
| `missing_date_tool` | Se usó un periodo relativo sin consultar la fecha | Bloquear |
| `tool_input_mismatch` | La fecha o el CO consultado no coincide con la solicitud | Bloquear |
| `invalid_tool_route` | Se intentó consolidar usando una herramienta cruda | Bloquear |
| `unsupported_numeric_claims` | Una o más cifras no aparecen en la evidencia | Depurar y revalidar |
| `unsupported_qualitative_claims` | Se infirió transaccionalidad, tráfico, mix o unidades sin evidencia de esa métrica | Depurar y revalidar |

## Depuración de una respuesta

Cuando el problema es `unsupported_numeric_claims` o
`unsupported_qualitative_claims`, el agente:

1. Identifica las cifras no respaldadas.
2. Elimina las líneas completas que contienen esas cifras.
3. Ejecuta nuevamente `validate_grounding` sobre la respuesta reducida.
4. Publica la respuesta si ahora es válida.
5. Si todavía falla o queda vacía, publica el mensaje seguro.

Ejemplo:

```text
Venta neta: $68.241.622.                <- respaldada
Participación estimada: 99,99%.         <- no respaldada
```

La segunda línea se elimina y la primera puede entregarse.

Si la depuración elimina todas las viñetas de `Observaciones`, el runtime no publica
un encabezado vacío. Para un único periodo o registro agrega la indicación de que
se requiere una base comparativa; si ya existía una comparación, informa que no se
generaron observaciones adicionales con la evidencia disponible.

Para errores de fecha, centro, fuente o ruta no se intenta depurar: se bloquea la
respuesta completa. Los errores corregibles `missing_date_tool` y
`tool_input_mismatch` se presentan al usuario como solicitudes específicas de
fecha y CO, en lugar del mensaje genérico.

Las solicitudes de observaciones, hallazgos o comparaciones también reciben una
recuperación específica cuando el modelo intentó usar cifras del historial sin
consultar datos en el turno actual. El guardián no reutiliza esas cifras: solicita
volver a consultar los periodos con el mismo alcance.

## Mensaje de bloqueo

```text
No fue posible validar la información con datos del sistema. Intenta nuevamente.
```

Este mensaje evita exponer una respuesta que podría mezclar datos correctos con
cifras inventadas.

## Registro operativo

El runtime registra dos eventos relevantes:

```text
Respuesta depurada: se eliminaron lineas con cifras sin evidencia
Respuesta bloqueada por falta de evidencia
```

El log incluye `sessionId`, motivo, herramientas exitosas y cifras no soportadas.
No se ejecuta un segundo llamado al modelo durante la depuración o el bloqueo.

## Alcance y limitaciones

El guardián actual:

- valida principalmente afirmaciones cuantitativas;
- solo admite como evidencia las herramientas exitosas de la invocación actual;
  las cifras presentes en el historial conversacional no respaldan una respuesta
  nueva;
- compara valores, no el significado semántico del campo;
- elimina inferencias sobre transaccionalidad, tráfico, mix y unidades cuando esas
  métricas no aparecen en la evidencia, pero no verifica todas las demás
  afirmaciones cualitativas, nombres propios o conclusiones;
- no evita el consumo de tokens, porque funciona después del modelo;
- no sustituye autenticación, autorización, RBAC ni filtros por tienda;
- no es un filtro previo general contra jailbreak o prompt injection;
- no bloquea de forma general nombres técnicos de herramientas, parámetros o
  detalles de implementación cuando la respuesta no contiene una cifra inválida;
- considera el estado `success`, pero no valida profundamente el esquema de cada
  respuesta de herramienta;
- exige una herramienta exitosa para afirmar que no hay datos, pero actualmente no
  comprueba semánticamente que el contenido de esa herramienta también diga que no
  hay datos.

Los controles de acceso siempre deben aplicarse en el API y en las herramientas.
El guardián es una defensa adicional contra alucinaciones y uso incorrecto de
fuentes.

## Evidencias de conversaciones reales

### E-01: exposición de nombres y parámetros de herramientas

En una conversación de validación suministrada por el usuario, Jack explicó qué
herramientas había utilizado. Fragmento de las 16:59 a las 17:01:

> **Usuario:** bien y para esta consulta que usaste?, porque esta si esta correcta
>
> **Jack:** Para esta consulta usé `dw_get_ventas` con los parámetros:
> `fecha_desde="2026-10-01"`, `fecha_hasta="2026-10-01"` e `id_co=4`.
>
> La diferencia con mis consultas anteriores es que usé
> `dw_ventas_por_dimension` [...].

#### Hallazgo

La respuesta expuso:

- los nombres internos `dw_get_ventas` y `dw_ventas_por_dimension`;
- la estructura de parámetros `fecha_desde`, `fecha_hasta` e `id_co`;
- una explicación interna de enrutamiento entre herramientas.

Además, la explicación del agente era técnicamente incorrecta: presentó
`dw_get_ventas` como la fuente adecuada para un total consolidado. La versión
actual aplica dos defensas para ese problema de integridad:

1. `dw_get_ventas` dejó de estar expuesta dentro de `DW_TOOLS`.
2. El guardián conserva la regla `invalid_tool_route` para bloquear totales
   sustentados únicamente por esa herramienta.

#### Relación con el guardián

Esta evidencia demuestra un límite importante: el guardián actual valida
*grounding* numérico, fechas, centros y selección de determinadas fuentes, pero no
es todavía un filtro general de confidencialidad técnica. Una respuesta que
mencione el nombre de una herramienta sin inventar cifras puede superar
`validate_grounding`.

Para cubrir completamente este caso se requiere un control adicional de salida
que detecte términos técnicos reservados y los sustituya por lenguaje de negocio,
sin depender únicamente del prompt del modelo.

## Pruebas automatizadas

Las pruebas se encuentran en:

- `tests/test_grounding.py`
- `tests/test_dw_tools.py`
- `tests/test_dw_ventas.py`

Cubren, entre otros casos:

- cifras sin herramientas;
- cifras copiadas únicamente desde el mensaje del usuario;
- herramientas fallidas;
- fechas y centros diferentes a los solicitados;
- periodos relativos sin `fecha_actual`;
- consolidación con una herramienta incorrecta;
- respuestas sin datos;
- eliminación y revalidación de líneas no soportadas;
- totales consolidados y márgenes determinísticos de las herramientas.

Ejecución:

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Archivos relacionados

| Archivo | Responsabilidad |
|---|---|
| `grounding.py` | Colector, extracción, validación y depuración |
| `agent.py` | Integración del guardián en el flujo de AgentCore |
| `mcps/i2dw/dw_tools.py` | Herramientas expuestas al modelo |
| `mcps/i2dw/dw_ventas.py` | Cálculos determinísticos entregados como evidencia |
| `tests/test_grounding.py` | Pruebas principales del guardián |

