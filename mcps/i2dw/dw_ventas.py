"""Endpoints de ventas (requieren permisos RBAC)."""
from typing import Optional
from i2dw.dw_core import call_api, download_all, REQUEST_TIMEOUT_SLOW


def get_ventas(fecha_desde: str,
               fecha_hasta: str,
               id_co: Optional[int] = None) -> dict:
    """Ventas diarias. Si no se especifica id_co, retorna todos los centros."""
    return call_api("GET",
                    "/ventas/", {
                        "id_co": id_co,
                        "fecha_desde": fecha_desde,
                        "fecha_hasta": fecha_hasta
                    },
                    timeout=REQUEST_TIMEOUT_SLOW)


def _extraer_totales(result: dict) -> dict:
    """Extrae totales de un resultado ya agregado por centro (agrupar_por=co)."""
    import json as _json
    raw = result.get("content", [{}])[0].get("text", "{}")
    try:
        data = _json.loads(raw)
    except (_json.JSONDecodeError, TypeError):
        return {
            "total_neto": 0,
            "total_margen": 0,
            "centros": 0,
            "por_centro": {}
        }

    # Si ya es un resumen agregado, devolverlo directo
    if "total_neto" in data:
        return data

    # Datos agregados por centro desde agrupar_por=co
    if isinstance(data, dict):
        items = data.get("datos", data.get("data", data.get("items", [])))
    elif isinstance(data, list):
        items = data
    else:
        items = []

    neto_total = margen_total = 0.0
    por_centro = {}
    for v in items:
        n = float(v.get("neto", 0) or 0)
        m = float(v.get("margen", 0) or 0)
        neto_total += n
        margen_total += m
        co = str(
            v.get("id_co") or v.get("id_grupo") or v.get("grupo")
            or v.get("id_centro_operacion") or "")
        if co:
            por_centro[co] = {
                "nombre": v.get("co") or v.get("nombre_co") or "",
                "neto": round(n, 2),
                "margen": round(m, 2),
                "margen_pct": round(v.get("margen_porcentaje", 0) or 0, 2)
            }

    return {
        "total_neto": round(neto_total, 2),
        "total_margen": round(margen_total, 2),
        "centros": len(por_centro),
        "por_centro": por_centro
    }


def comparar_ventas(fecha_desde_1: str,
                    fecha_hasta_1: str,
                    fecha_desde_2: str,
                    fecha_hasta_2: str,
                    id_co: Optional[int] = None) -> dict:
    """Compara dos periodos de ventas: suma, calcula diferencias y porcentajes de crecimiento.

    Args:
        fecha_desde_1, fecha_hasta_1: Periodo actual (ej: este mes).
        fecha_desde_2, fecha_hasta_2: Periodo anterior a comparar (ej: mes pasado).
        id_co: Opcional, centro de operacion especifico.

    Retorna comparacion lista para responder: totales de cada periodo, diferencia absoluta
    y porcentaje de crecimiento para neto, margen, ticket promedio, y centros reportados.
    Usar para: 'comparame este mes contra el anterior', 'como vamos vs año pasado',
    'crecimos?', 'que porcentaje crecimos?', 'como estuvo junio contra mayo?'.
    """
    import json as _json, logging as _logging
    _logger = _logging.getLogger("dw-ventas")

    # Usar API agregada por centro — devuelve una fila por centro, no datos diarios crudos
    params1 = {
        "agrupar_por": "co",
        "fecha_desde": fecha_desde_1,
        "fecha_hasta": fecha_hasta_1,
        "limit": 100
    }
    params2 = {
        "agrupar_por": "co",
        "fecha_desde": fecha_desde_2,
        "fecha_hasta": fecha_hasta_2,
        "limit": 100
    }
    if id_co:
        params1["id_co"] = id_co
        params2["id_co"] = id_co
    r1 = call_api("GET", "/ventas/", params1, timeout=REQUEST_TIMEOUT_SLOW)
    r2 = call_api("GET", "/ventas/", params2, timeout=REQUEST_TIMEOUT_SLOW)

    # Un error de API no puede convertirse en una comparacion de ceros.
    for _r in (r1, r2):
        if _r.get("status") == "error":
            return _r

    t1 = _extraer_totales(r1)
    t2 = _extraer_totales(r2)

    def _pct(actual: float, anterior: float) -> Optional[float]:
        if anterior and anterior != 0:
            return round(((actual - anterior) / abs(anterior)) * 100, 2)
        return None

    neto_actual = float(t1["total_neto"])
    neto_anterior = float(t2["total_neto"])
    margen_actual = float(t1["total_margen"])
    margen_anterior = float(t2["total_margen"])
    crecimiento_neto_pct = _pct(neto_actual, neto_anterior)
    crecimiento_margen_pct = _pct(margen_actual, margen_anterior)

    # Comparar centro por centro
    por_centro_comp = []
    todos_centros = set(t1.get("por_centro", {}).keys()) | set(
        t2.get("por_centro", {}).keys())
    for co in sorted(todos_centros):
        c1 = t1.get("por_centro", {}).get(co, {
            "neto": 0,
            "margen": 0,
            "margen_pct": 0
        })
        c2 = t2.get("por_centro", {}).get(co, {
            "neto": 0,
            "margen": 0,
            "margen_pct": 0
        })
        por_centro_comp.append({
            "id_centro":
            co,
            "nombre_centro":
            c1.get("nombre") or c2.get("nombre") or "",
            "neto_actual":
            float(c1["neto"]),
            "neto_anterior":
            float(c2["neto"]),
            "diferencia_neta":
            round(float(c1["neto"]) - float(c2["neto"]), 2),
            "crecimiento_pct":
            _pct(float(c1["neto"]), float(c2["neto"])),
            "margen_actual":
            c1["margen"],
            "margen_anterior":
            c2["margen"],
            "margen_pct_actual":
            c1["margen_pct"],
            "margen_pct_anterior":
            c2["margen_pct"],
        })

    # Ordenar: el que mas crecio primero
    por_centro_comp.sort(key=lambda x: x["crecimiento_pct"]
                         if x["crecimiento_pct"] is not None else -999,
                         reverse=True)
    mejor = por_centro_comp[0] if por_centro_comp else None
    peor = por_centro_comp[-1] if por_centro_comp else None

    comparacion = {
        "periodo_actual":
        f"{fecha_desde_1} a {fecha_hasta_1}",
        "periodo_anterior":
        f"{fecha_desde_2} a {fecha_hasta_2}",
        "venta_neta_actual":
        t1["total_neto"],
        "venta_neta_anterior":
        t2["total_neto"],
        "diferencia_neta":
        round(neto_actual - neto_anterior, 2),
        "variacion_neta_absoluta":
        round(abs(neto_actual - neto_anterior), 2),
        "crecimiento_neta_pct":
        crecimiento_neto_pct,
        "variacion_neta_pct_absoluta":
        abs(crecimiento_neto_pct)
        if crecimiento_neto_pct is not None else None,
        "margen_actual":
        t1["total_margen"],
        "margen_anterior":
        t2["total_margen"],
        "diferencia_margen":
        round(margen_actual - margen_anterior, 2),
        "variacion_margen_absoluta":
        round(abs(margen_actual - margen_anterior), 2),
        "crecimiento_margen_pct":
        crecimiento_margen_pct,
        "variacion_margen_pct_absoluta":
        abs(crecimiento_margen_pct)
        if crecimiento_margen_pct is not None else None,
        "ticket_promedio_actual":
        round(t1["total_neto"] /
              t1["centros"], 2) if t1.get("centros", 0) > 0 else 0,
        "ticket_promedio_anterior":
        round(t2["total_neto"] /
              t2["centros"], 2) if t2.get("centros", 0) > 0 else 0,
        "centros_reportados":
        t1.get("centros", 0),
        "mejor_centro":
        mejor,
        "peor_centro":
        peor,
        "comparacion_por_centro":
        por_centro_comp,
    }

    _logger.info(
        "Comparacion generada: actual=%s, anterior=%s, crecimiento=%s%%, mejor=%s, peor=%s",
        t1["total_neto"], t2["total_neto"],
        comparacion["crecimiento_neta_pct"],
        mejor["id_centro"] if mejor else "-",
        peor["id_centro"] if peor else "-")
    return {
        "status": "success",
        "content": [{
            "text": _json.dumps(comparacion, ensure_ascii=False)
        }]
    }


def get_ventas_item(id_item: int,
                    fecha_desde: str,
                    fecha_hasta: str,
                    id_co: Optional[int] = None,
                    agrupar_por: str = "documento",
                    orden: str = "desc",
                    ordenar_por: str = "neto") -> dict:
    """Ventas detalladas de un item. agrupar_por: 'documento', 'co' o 'cliente'.
    Incluye margen, margen_porcentaje y cantidad_inventario (si agrupa por co)."""
    return call_api(
        "GET", "/ventas/item", {
            "id_co": id_co,
            "id_item": id_item,
            "fecha_desde": fecha_desde,
            "fecha_hasta": fecha_hasta,
            "agrupar_por": agrupar_por,
            "orden": orden,
            "ordenar_por": ordenar_por,
        })


def get_ventas_clientes(fecha_desde: str,
                        fecha_hasta: str,
                        id_co: Optional[int] = None,
                        id_cliente: Optional[int] = None,
                        agrupar_por: str = "cliente",
                        orden: str = "desc",
                        ordenar_por: str = "neto",
                        limit: int = 20) -> dict:
    """Ventas agrupadas por cliente o centro. agrupar_por: 'cliente' o 'co'.
    Incluye nombre_co, margen y margen_porcentaje. limit controla cuantos retornar."""
    return call_api(
        "GET", "/ventas/clientes", {
            "fecha_desde": fecha_desde,
            "fecha_hasta": fecha_hasta,
            "id_co": id_co,
            "id_cliente": id_cliente,
            "agrupar_por": agrupar_por,
            "orden": orden,
            "ordenar_por": ordenar_por,
            "limit": limit,
        })


# -- Nuevos modos de ventas --


def buscar_ventas(producto: str,
                  fecha_desde: str,
                  fecha_hasta: str,
                  id_co: Optional[int] = None,
                  limite: int = 20) -> dict:
    """Busca ventas de un producto por nombre. UNA sola llamada a /ventas/productos?q=.
    Ideal para 'cuanto vendio X en el periodo Y?'."""
    import json, logging, unicodedata
    logger = logging.getLogger("dw-ventas")

    # Normalizar: quitar acentos para busqueda tolerante ("presión" -> "presion")
    producto = ''.join(
        c for c in unicodedata.normalize('NFD', producto)
        if unicodedata.category(c) != 'Mn'
    )

    params = {
        "fecha_desde": fecha_desde, "fecha_hasta": fecha_hasta,
        "limit": 200, "ordenar_por": "venta_neta"
    }
    if id_co:
        params["id_co"] = id_co

    # Numerico = id_item. Texto = q (busqueda por nombre en la misma tabla)
    if producto.strip().isdigit():
        params["id_item"] = int(producto)
    else:
        params["q"] = producto

    result = call_api("GET", "/ventas/productos", params, timeout=REQUEST_TIMEOUT_SLOW)
    if result.get("status") == "error":
        return result

    raw = result.get("content", [{}])[0].get("text", "[]")
    try:
        data = json.loads(raw)
        resultados = data if isinstance(data, list) else \
                     data.get("data", data.get("ventas", data.get("items", [])))
    except (json.JSONDecodeError, TypeError):
        resultados = []

    if not resultados:
        return {"status": "success", "content": [{"text": json.dumps({
            "mensaje": f"No se encontraron ventas de '{producto}' en {fecha_desde} a {fecha_hasta}."
        }, ensure_ascii=False)}]}

    # Ya vienen ordenados por venta_neta DESC desde la API
    total_neta = sum(float(r.get("venta_neta", 0) or r.get("neto", 0) or 0)
                     for r in resultados)
    total_und = sum(int(r.get("cant_vendida", 0) or 0) for r in resultados)

    encabezado = (
        f"TOTAL: {len(resultados)} productos de '{producto}' vendieron "
        f"${total_neta:,.0f} ({total_und} unidades) en {fecha_desde} a {fecha_hasta}."
    )

    return {"status": "success", "content": [
        {"text": encabezado},
        {"text": json.dumps({
            "total_venta_neta": round(total_neta, 2),
            "total_unidades": total_und,
            "productos_encontrados": len(resultados),
            "top_productos": resultados[:limite]
        }, ensure_ascii=False)}
    ]}



def top_productos(limite: int,
                  fecha_desde: str,
                  fecha_hasta: str,
                  id_co: Optional[int] = None,
                  ordenar_por: str = "cantidad") -> dict:
    """Top N productos con margen calculado de forma deterministica.

    El API entrega venta neta y costo, pero no siempre entrega el margen. Se
    agrega aqui para que el modelo no tenga que calcular ni completar cifras.
    """
    import json as _json

    result = call_api("GET",
                      "/ventas/productos", {
                          "fecha_desde": fecha_desde,
                          "fecha_hasta": fecha_hasta,
                          "id_co": id_co,
                          "ordenar_por": ordenar_por,
                          "limit": limite
                      },
                      timeout=REQUEST_TIMEOUT_SLOW)
    if result.get("status") != "success":
        return result

    raw = result.get("content", [{}])[0].get("text", "[]")
    try:
        data = _json.loads(raw)
        filas = data if isinstance(data, list) else data.get("data", data.get("items", []))
    except (_json.JSONDecodeError, TypeError, AttributeError):
        filas = []

    productos = []
    for fila in filas:
        producto = dict(fila)
        venta_neta = float(fila.get("venta_neta", 0) or 0)
        venta_costo = float(fila.get("venta_costo", fila.get("costo", 0)) or 0)
        margen = fila.get("margen")
        if margen is None:
            margen = venta_neta - venta_costo
        margen = float(margen or 0)

        margen_porcentaje = fila.get("margen_porcentaje")
        if margen_porcentaje is None:
            margen_porcentaje = (margen / venta_neta * 100) if venta_neta else 0

        producto["margen"] = round(margen, 2)
        producto["margen_porcentaje"] = round(float(margen_porcentaje or 0), 2)
        productos.append(producto)

    if not productos:
        return {"status": "success", "content": [
            {"text": f"Sin productos vendidos en {fecha_desde} a {fecha_hasta}."}
        ]}

    encabezado = (
        f"Top {len(productos)} productos [{fecha_desde} a {fecha_hasta}]. "
        "Cifras exactas del API; margen = venta_neta - venta_costo y "
        "margen_porcentaje = margen / venta_neta. Usa estos valores y no los recalcules."
    )
    return {"status": "success", "content": [
        {"text": encabezado},
        {"text": _json.dumps({
            "total_registros": len(productos),
            "productos": productos,
        }, ensure_ascii=False)}
    ]}


def ventas_por_dimension(dimension: str,
                         fecha_desde: str,
                         fecha_hasta: str,
                         id_co: Optional[int] = None,
                         limit: int = 20,
                         orden: str = "desc",
                         ordenar_por: str = "neto",
                         filtro: Optional[str] = None) -> dict:
    """Ventas agrupadas por dimension, con filtro opcional en memoria.
    filtro: texto a buscar en los nombres (ej: 'CONGELADOS', 'BAZURTO'). Case-insensitive."""
    import json as _json

    # Pedir suficientes filas para consolidar antes de aplicar el limite visual. Antes
    # se solicitaban solo 20 sedes y el modelo intentaba completar el total faltante.
    api_limit = max(limit, 500)
    api_orden = "asc" if (filtro and orden == "desc") else orden

    result = call_api("GET",
                      "/ventas/", {
                          "agrupar_por": dimension,
                          "fecha_desde": fecha_desde,
                          "fecha_hasta": fecha_hasta,
                          "id_co": id_co,
                          "limit": api_limit,
                          "orden": api_orden,
                          "ordenar_por_agrupado": ordenar_por,
                      },
                      timeout=REQUEST_TIMEOUT_SLOW)

    # Un error de API no puede convertirse en "sin datos".
    if result.get("status") == "error":
        return result

    raw = result.get("content", [{}])[0].get("text", "[]")
    try:
        data = _json.loads(raw)
        filas = data if isinstance(data, list) else data.get("data", data.get("items", []))
    except (_json.JSONDecodeError, TypeError):
        filas = []

    if not filas:
        return {"status": "success", "content": [
            {"text": f"Sin datos para {dimension} en {fecha_desde} a {fecha_hasta}."}
        ]}

    # Construir nombre desde campos dinamicos
    dims = [d.strip() for d in dimension.split(",")]

    items = []
    for f in filas:
        partes = []
        for d in dims:
            val = f.get(d, "") or f.get(f"id_{d}", "") or ""
            val = str(val).strip()
            if val:
                partes.append(val)
        grupo = f.get("grupo", f.get("id_grupo", "")) or ""
        nombre = " / ".join(partes) if partes else str(grupo).strip()

        # Aplicar filtro en memoria (case-insensitive, sin espacios extra)
        if filtro and filtro.strip().lower() not in nombre.lower():
            continue

        items.append({
            "nombre": nombre,
            "venta_neta": round(float(f.get("neto", 0) or 0), 2),
            "subtotal": round(float(f.get("subtotal", 0) or 0), 2),
            "margen": round(float(f.get("margen", 0) or 0), 2),
            "margen_porcentaje": round(float(f.get("margen_porcentaje", 0) or 0), 2),
            "unidades": int(f.get("cant_vendida", 0) or 0),
        })

    if not items:
        # Auto-verificar si el filtro existe en la clasificacion correspondiente
        if filtro:
            # Mapear dimension a tipo de clasificacion
            tipo_map = {
                "categoria": "categorias", "co,categoria": "categorias",
                "ciudad,categoria": "categorias",
                "proveedor": "proveedores", "co,proveedor": "proveedores",
                "marca": "marcas", "co,marca": "marcas",
                "seccion": "secciones", "co,seccion": "secciones",
                "subcategoria": "subcategorias", "co,subcategoria": "subcategorias",
            }
            for dim_key, tipo in tipo_map.items():
                if dim_key in dimension:
                    try:
                        r = call_api("GET", f"/clasificaciones/{tipo}", {"q": filtro}, timeout=10)
                        t = r.get("content", [{}])[0].get("text", "[]")
                        datos = _json.loads(t)
                        if isinstance(datos, dict):
                            datos = datos.get("data", datos.get("items", []))
                        if datos:
                            nombre_clasif = datos[0].get("descripcion", datos[0].get("nombre", ""))
                            return {"status": "success", "content": [
                                {"text": f"'{nombre_clasif}' existe en {tipo} pero NO registro ventas en {fecha_desde} a {fecha_hasta}. Ventas = $0. Es el dato correcto del API — NO uses dw_buscar_ventas."}
                            ]}
                        else:
                            return {"status": "success", "content": [
                                {"text": f"'{filtro}' NO existe en {tipo}. No es una {dimension} valida. Si el usuario pregunto por un producto, usa dw_buscar_ventas."}
                            ]}
                    except Exception:
                        pass
                    break

        return {"status": "success", "content": [
            {"text": f"Sin datos para {dimension} en {fecha_desde} a {fecha_hasta}."}
        ]}

    total_venta_neta = round(sum(item["venta_neta"] for item in items), 2)
    total_subtotal = round(sum(item["subtotal"] for item in items), 2)
    total_margen = round(sum(item["margen"] for item in items), 2)
    total_unidades = sum(item["unidades"] for item in items)
    total_margen_porcentaje = round(
        total_margen / total_subtotal * 100, 2
    ) if total_subtotal else 0

    for item in items:
        item["participacion_venta_porcentaje"] = round(
            item["venta_neta"] / total_venta_neta * 100, 2
        ) if total_venta_neta else 0

    registros = items[:limit]
    totales = {
        "venta_neta": total_venta_neta,
        "margen": total_margen,
        "margen_porcentaje": total_margen_porcentaje,
        "unidades": total_unidades,
    }

    encabezado = (
        f"Resultados para {dimension} (filtro: {filtro}) "
        f"[{fecha_desde} a {fecha_hasta}]. Cifras exactas del API. "
        f"TOTAL CONSOLIDADO: venta_neta=${total_venta_neta:,.2f}, "
        f"margen=${total_margen:,.2f} ({total_margen_porcentaje}%), "
        f"{total_unidades} und, {len(items)} registros. "
        "Usa este total y las participaciones entregadas; no recalcules cifras."
    )
    for i, item in enumerate(registros, 1):
        encabezado += (
            f" | {i}. {item['nombre']}: "
            f"neto=${item['venta_neta']:,.2f}, "
            f"margen=${item['margen']:,.2f} "
            f"({item['margen_porcentaje']}%), "
            f"{item['unidades']} und, "
            f"participacion={item['participacion_venta_porcentaje']}%"
        )

    return {"status": "success", "content": [
        {"text": encabezado},
        {"text": _json.dumps({
            "dimension": dimension,
            "periodo": {"desde": fecha_desde, "hasta": fecha_hasta},
            "totales": totales,
            "total_registros": len(items),
            "registros": registros,
        }, ensure_ascii=False)}
    ]}


def ventas_por_clasificacion(dimension: str,
                              fecha_desde: str,
                              fecha_hasta: str,
                              filtro: str,
                              id_co: Optional[int] = None,
                              limit: int = 30,
                              orden: str = "desc",
                              ordenar_por: str = "venta_neta") -> dict:
    """Ventas de productos filtrados por clasificacion (marca, categoria, subcategoria, seccion).
    Una sola llamada con limit=500 — el endpoint devuelve todo, no requiere paginacion.
    El ENCABEZADO contiene el TOTAL real de TODOS los productos. USA ESE valor, no recalcules.
    USA para: 'cuanto vendio la marca X?', 'productos de la categoria Y?', 'marca Disney?'.
    dimension: 'marca', 'categoria', 'subcategoria' o 'seccion'.
    filtro: nombre exacto de la clasificacion (ej: 'GH DISNEY', 'CONGELADOS').
    limit: cuantos productos top incluir en el JSON de respuesta (default 30)."""
    import json as _json, logging as _logging
    _logger = _logging.getLogger("dw-ventas")

    dims_validas = {"marca", "categoria", "subcategoria", "seccion"}
    if dimension not in dims_validas:
        return {"status": "error", "content": [
            {"text": f"Dimension '{dimension}' no soportada. Usa: {', '.join(dims_validas)}."}
        ]}

    # Medido el 2026-12-09: el API ignora agrupar_por en este endpoint (mismo tiempo,
    # mismo tamano y mismas filas con y sin el parametro), asi que no se envia.
    result = call_api("GET", "/ventas/por-clasificacion", {
        dimension: filtro,
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
        "id_co": id_co,
        "orden": "desc",
        "ordenar_por": ordenar_por,
    }, timeout=REQUEST_TIMEOUT_SLOW)

    # Un 524 o un timeout no pueden convertirse en "sin ventas".
    if result.get("status") == "error":
        return result

    raw = result.get("content", [{}])[0].get("text", "[]")
    try:
        data = _json.loads(raw)
        filas = data if isinstance(data, list) else data.get("data", data.get("items", []))
    except (_json.JSONDecodeError, TypeError):
        filas = []

    if not filas:
        # Verificar si la clasificacion existe
        tipo_map = {"marca": "marcas", "categoria": "categorias",
                    "subcategoria": "subcategorias", "seccion": "secciones"}
        tipo = tipo_map.get(dimension, "marcas")
        try:
            r = call_api("GET", f"/clasificaciones/{tipo}", {"q": filtro}, timeout=10)
            t = r.get("content", [{}])[0].get("text", "[]")
            datos = _json.loads(t)
            if isinstance(datos, dict):
                datos = datos.get("data", datos.get("items", []))
            if datos:
                nombre_clasif = datos[0].get("descripcion", datos[0].get("nombre", ""))
                return {"status": "success", "content": [
                    {"text": f"'{nombre_clasif}' existe en {tipo} pero NO registro ventas en {fecha_desde} a {fecha_hasta}. Ventas = $0."}
                ]}
        except Exception:
            pass
        return {"status": "success", "content": [
            {"text": f"'{filtro}' sin ventas en {dimension} [{fecha_desde} a {fecha_hasta}]."}
        ]}

    # Procesar todas las filas — el endpoint ya devuelve todo (no hay paginacion)
    items = []
    total_neto = 0.0
    total_und = 0
    total_costo = 0.0
    total_margen = 0.0
    total_inv = 0
    for f in filas:
        items.append({
            "producto": (f.get("descripcion_item") or f.get("producto") or "").strip(),
            "referencia": (f.get("referencia") or "").strip(),
            "marca": f.get("marca", ""),
            "categoria": f.get("categoria", ""),
            "subcategoria": f.get("subcategoria", ""),
            "seccion": f.get("seccion", ""),
            "proveedor": f.get("proveedor", ""),
            "tienda": f.get("punto_de_venta", ""),
            "ciudad": f.get("ciudad", ""),
            "venta_neta": f.get("venta_neta", 0),
            "margen": f.get("margen", 0),
            "margen_porcentaje": f.get("margen_porcentaje", 0),
            "costo": f.get("venta_costo", 0),
            "unidades": int(f.get("cant_vendida", 0) or 0),
            "inventario": int(f.get("cantidad_inv", 0) or 0),
        })
        total_neto += float(f.get("venta_neta", 0) or 0)
        total_und += int(f.get("cant_vendida", 0) or 0)
        total_costo += float(f.get("venta_costo", 0) or 0)
        total_margen += float(f.get("margen", 0) or 0)
        total_inv += int(f.get("cantidad_inv", 0) or 0)

    encabezado = (
        f"{dimension.upper()} '{filtro}' [{fecha_desde} a {fecha_hasta}]. "
        f"TOTAL: ${total_neto:,.0f} neto | ${total_margen:,.0f} margen | "
        f"{total_und} und | {total_inv} inv | {len(items)} productos."
    )

    # Solo top 20 productos al modelo — el total ya esta en el encabezado
    top_productos = items[:20]

    return {"status": "success", "content": [
        {"text": encabezado},
        {"text": _json.dumps({
            "totales": {
                "venta_neta": round(total_neto, 2),
                "margen": round(total_margen, 2),
                "costo": round(total_costo, 2),
                "unidades": total_und,
                "inventario": total_inv,
                "total_productos": len(items),
            },
            "filtro": filtro,
            "dimension": dimension,
            "periodo": f"{fecha_desde} a {fecha_hasta}",
            "productos": top_productos,
        }, ensure_ascii=False)}
    ]}


def ventas_por_medio_pago(fecha_desde: str,
                          fecha_hasta: str,
                          id_co: Optional[int] = None,
                          orden: str = "desc",
                          ordenar_por: str = "neto") -> dict:
    """Ventas agrupadas por medio de pago. Una sola llamada.
    ordenar_por: 'neto', 'cantidad'. orden: 'asc' o 'desc'."""
    return call_api("GET",
                    "/ventas/mpagos", {
                        "fecha_desde": fecha_desde,
                        "fecha_hasta": fecha_hasta,
                        "id_co": id_co,
                        "orden": orden,
                        "ordenar_por": ordenar_por,
                    },
                    timeout=REQUEST_TIMEOUT_SLOW)


def ticket_promedio(fecha_desde: str,
                    fecha_hasta: str,
                    id_co: Optional[int] = None) -> dict:
    """Ticket promedio diario."""
    return call_api("GET",
                    "/ventas/", {
                        "modo": "ticket",
                        "fecha_desde": fecha_desde,
                        "fecha_hasta": fecha_hasta,
                        "id_co": id_co
                    },
                    timeout=REQUEST_TIMEOUT_SLOW)


def rotacion_inventario(fecha_desde: str,
                        fecha_hasta: str,
                        id_co: Optional[int] = None,
                        limite: int = 20) -> dict:
    """Ranking de productos por unidades vendidas (rotacion = cantidad)."""
    return call_api("GET",
                    "/ventas/productos", {
                        "fecha_desde": fecha_desde,
                        "fecha_hasta": fecha_hasta,
                        "id_co": id_co,
                        "ordenar_por": "cantidad",
                        "limit": limite
                    },
                    timeout=REQUEST_TIMEOUT_SLOW)


def inventario_dias(fecha_desde: str,
                    fecha_hasta: str,
                    id_co: Optional[int] = None,
                    limite: int = 50) -> dict:
    """Dias de inventario por producto (rotacion financiera)."""
    return call_api("GET",
                    "/ventas/", {
                        "modo": "rotacion",
                        "fecha_desde": fecha_desde,
                        "fecha_hasta": fecha_hasta,
                        "id_co": id_co,
                        "limit": limite
                    },
                    timeout=REQUEST_TIMEOUT_SLOW)


# -- Endpoints optimizados: 1 llamada, resultado directo, sin calculos --



def comparar_productos(fecha_desde: str,
                       fecha_hasta: str,
                       comparar_con: str,
                       limite: int = 10) -> dict:
    """Productos que crecieron y cayeron entre dos periodos."""
    import json as _json, logging as _logging
    _logger = _logging.getLogger("dw-ventas")

    result = call_api("GET",
                      "/ventas/productos", {
                          "fecha_desde": fecha_desde,
                          "fecha_hasta": fecha_hasta,
                          "comparar_con": comparar_con,
                          "limit": 200
                      },
                      timeout=REQUEST_TIMEOUT_SLOW)

    raw = result.get("content", [{}])[0].get("text", "{}")
    try:
        data = _json.loads(raw)
    except (_json.JSONDecodeError, TypeError):
        return {
            "status": "error",
            "content": [{
                "text": "No se pudo procesar la comparacion."
            }]
        }

    if "data" in data:
        data = data["data"]
    actual = data.get("periodo_actual", {}).get("ventas", [])
    anterior = data.get("periodo_anterior", {}).get("ventas", [])

    if not actual and not anterior:
        return {
            "status":
            "success",
            "content": [{
                "text":
                _json.dumps(
                    {"mensaje": "Sin datos para el periodo solicitado."},
                    ensure_ascii=False)
            }]
        }

    # Indexar periodo anterior por id_item
    ant_idx = {}
    for p in anterior:
        pid = str(p.get("id_item", ""))
        if pid:
            ant_idx[pid] = float(p.get("venta_neta", 0) or 0)

    # Clasificar productos
    crecieron, cayeron, nuevos, desaparecidos = [], [], [], []
    for p in actual:
        pid = str(p.get("id_item", ""))
        neto_actual = float(p.get("venta_neta", 0) or 0)
        neto_anterior = ant_idx.pop(pid, 0)  # pop para trackear los que quedan

        item = {
            "id_item": pid,
            "referencia": p.get("referencia", ""),
            "descripcion": p.get("descripcion_item", ""),
            "neto_actual": round(neto_actual, 2),
            "neto_anterior": round(neto_anterior, 2),
        }

        if neto_anterior > 0 and neto_actual > 0:
            var_pct = round(
                ((neto_actual - neto_anterior) / neto_anterior) * 100, 2)
            item["variacion_pct"] = var_pct
            if var_pct > 0:
                crecieron.append(item)
            elif var_pct < 0:
                cayeron.append(item)
        elif neto_anterior == 0 and neto_actual > 0:
            nuevos.append(item)
        # productos con neto_actual == 0 no aparecen (sin ventas en periodo actual)

    # Productos que estaban en anterior pero no en actual
    for pid, neto_ant in ant_idx.items():
        if neto_ant > 0:
            desaparecidos.append({
                "id_item": pid,
                "neto_anterior": round(neto_ant, 2),
                "neto_actual": 0,
            })

    crecieron.sort(key=lambda x: x["variacion_pct"], reverse=True)
    cayeron.sort(key=lambda x: x["variacion_pct"])

    _logger.info(
        "Comparacion: %d crecieron, %d cayeron, %d nuevos, %d desaparecidos",
        len(crecieron), len(cayeron), len(nuevos), len(desaparecidos))

    return {
        "status":
        "success",
        "content": [{
            "text":
            _json.dumps(
                {
                    "periodo_actual": f"{fecha_desde} a {fecha_hasta}",
                    "periodo_anterior": comparar_con,
                    "productos_que_crecieron": crecieron[:limite],
                    "productos_que_cayeron": cayeron[:limite],
                    "productos_nuevos": nuevos[:limite],
                    "productos_desaparecidos": desaparecidos[:limite],
                },
                ensure_ascii=False)
        }]
    }
