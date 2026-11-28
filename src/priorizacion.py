"""Priorización con una matriz de riesgo: severidad del hallazgo × impacto económico.

  severidad = la del hallazgo más grave de la orden (3 alta, 2 media, 1 baja; ver config.HALLAZGOS)
  impacto   = tercio (1, 2 o 3) en que cae el monto en riesgo, comparando solo con órdenes de la
              misma moneda (nunca se mezclan monedas)
  puntaje   = ((severidad - 1) * 3 + impacto) / 9 * 100   -> la severidad manda y el monto desempata
  nivel     = ver la función nivel_prioridad

Cada orden queda asignada a la etapa del proceso donde falló el control y a su responsable,
para que negocio sepa qué revisar y quién debe hacerlo.
"""

import numpy as np
import pandas as pd

from .config import HALLAZGOS, RESPONSABLES, Config

IMPACTO_TEXTO = {1: "bajo", 2: "medio", 3: "alto"}


def formato_numero(x: float, decimales: int = 0) -> str:
    """Formato colombiano: 1234567.8 -> '1.234.568' (punto para miles, coma para decimales)."""
    texto = f"{x:,.{decimales}f}"                                        # '1,234,567.80'
    return texto.replace(",", "_").replace(".", ",").replace("_", ".")   # '1.234.567,80'


# ----------------------------------------------------------------------------- hallazgos
def detectar_hallazgos(tab: pd.DataFrame) -> pd.DataFrame:
    """Una columna True/False por hallazgo, en el mismo orden de config.HALLAZGOS."""
    h = pd.DataFrame(index=tab.index)
    h["facturado_mayor_pedido"] = tab.exceso_sobre_pedido > 0
    h["proveedor_fuera_maestro"] = tab.proveedor_fuera_maestro
    h["facturado_mayor_recibido"] = tab.exceso_sobre_recibido > 0
    h["anulada_con_saldo"] = tab.n_anulada_con_saldo > 0
    h["sin_contabilizar"] = tab.n_sin_contabilizar > 0
    h["reversada_sin_recont"] = tab.n_reversada_sin_recont > 0
    h["cerrada_sin_recepcion"] = (tab.estado_orden == "CERRADA") & (tab.n_recepciones == 0)
    h["recepcion_vencida"] = (tab.estado_orden != "CANCELADA") & (tab.pendiente_vencido > 0)
    return h[list(HALLAZGOS)]


def frase(hallazgo: str, x) -> str:
    """Frase con cifras que explica un hallazgo. `x` es la fila de la orden."""
    n = formato_numero
    if hallazgo == "facturado_mayor_pedido":
        return (f"se facturaron {n(x.exceso_sobre_pedido, 2)} u. más de lo pedido en una o más posiciones "
                f"(totales de la orden: {n(x.cantidad_pedida, 2)} u. pedidas y {n(x.cantidad_facturada, 2)} facturadas)")
    if hallazgo == "proveedor_fuera_maestro":
        return f"el proveedor {x.id_proveedor} no existe en el maestro de proveedores"
    if hallazgo == "facturado_mayor_recibido":
        return (f"se facturaron {n(x.exceso_sobre_recibido, 2)} u. que no se han recibido en una o más posiciones "
                f"(totales de la orden: {n(x.cantidad_recibida, 2)} u. recibidas y {n(x.cantidad_facturada, 2)} facturadas)")
    if hallazgo == "anulada_con_saldo":
        return (f"{int(x.n_anulada_con_saldo)} factura(s) anulada(s) siguen contabilizadas por "
                f"{x.moneda} {n(abs(x.valor_anulada_con_saldo))}")
    if hallazgo == "sin_contabilizar":
        return (f"{int(x.n_sin_contabilizar)} factura(s) cargada(s) sin registro contable por "
                f"{x.moneda} {n(x.valor_sin_contabilizar)}")
    if hallazgo == "reversada_sin_recont":
        return (f"{int(x.n_reversada_sin_recont)} factura(s) vigente(s) reversada(s) sin volver a registrar por "
                f"{x.moneda} {n(x.valor_reversada_sin_recont)}")
    if hallazgo == "cerrada_sin_recepcion":
        return "la orden está CERRADA sin ninguna recepción registrada"
    if hallazgo == "recepcion_vencida":
        return (f"{n(x.pendiente_vencido, 2)} u. siguen pendientes de recibir, hasta "
                f"{int(x.dias_atraso_max)} días después de la fecha prevista")
    raise ValueError(f"Hallazgo desconocido: {hallazgo}")


# ----------------------------------------------------------------------------- matriz
def nivel_prioridad(severidad: int, impacto: int) -> str:
    """Matriz de riesgo. Equivale a: ALTA si puntaje >= 85, MEDIA si >= 50, BAJA si > 0."""
    if severidad == 0:
        return "SIN_HALLAZGOS"
    if severidad == 3 and impacto >= 2:
        return "ALTA"
    if severidad == 3 or (severidad == 2 and impacto >= 2):
        return "MEDIA"
    return "BAJA"


def explicar(x) -> str:
    """Texto para negocio. `x` es la fila de la orden con sus hallazgos, nivel y montos."""
    if x.severidad == 0:
        return "No se encontraron diferencias entre pedido, recepción, factura y contabilidad al corte."

    detalle = "; ".join(frase(h, x) for h in x.hallazgos.split("|"))
    detalle = detalle[0].upper() + detalle[1:]          # primera letra en mayúscula

    if x.monto_en_riesgo > 0:
        cierre = f"Monto en riesgo: {x.moneda} {formato_numero(x.monto_en_riesgo)}"
    else:
        cierre = f"Sin dinero facturado en riesgo; valor de referencia: {x.moneda} {formato_numero(x.monto_referencia_impacto)}"

    texto = (f"Prioridad {x.nivel_prioridad} (severidad {x.severidad}/3, impacto {x.impacto}/3). "
             f"Revisa: {x.responsable_sugerido}. {detalle}. "
             f"{cierre} (impacto {IMPACTO_TEXTO[x.impacto]} dentro de las órdenes en {x.moneda}).")
    if x.lineas_repetidas > 0:
        texto += (f" La orden tiene {int(x.lineas_repetidas)} línea(s) de factura idénticas repetidas: "
                  f"validar que no sean doble cobro.")
    return texto


def priorizar(tab: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    tab = tab.copy()
    hallazgos = detectar_hallazgos(tab)

    # 1. Severidad = la del hallazgo más grave. Razón principal = el primer hallazgo activo.
    pesos = pd.Series({k: v["severidad"] for k, v in HALLAZGOS.items()})
    tab["severidad"] = hallazgos.mul(pesos).max(axis=1)
    con_hallazgos = tab.severidad > 0
    principal = hallazgos.idxmax(axis=1)          # idxmax devuelve la primera columna en True
    tab["hallazgos"] = ["|".join(k for k, activo in zip(hallazgos.columns, fila) if activo)
                        for fila in hallazgos.itertuples(index=False)]     # ej. "facturado_mayor_pedido|recepcion_vencida"

    # 2. Monto en riesgo: lo facturado sin respaldo + las diferencias contables.
    tab["monto_en_riesgo"] = (tab.valor_sin_respaldo + tab.valor_anulada_con_saldo.abs()
                              + tab.valor_sin_contabilizar + tab.valor_reversada_sin_recont)
    # Si la orden no tiene dinero facturado en riesgo (p. ej. proveedor fuera del maestro), el impacto
    # se mide con lo pendiente vencido y, si tampoco hay, con el valor total de la orden.
    referencia = tab.valor_pendiente_vencido.where(tab.valor_pendiente_vencido > 0, tab.valor_orden)
    tab["monto_referencia_impacto"] = tab.monto_en_riesgo.where(tab.monto_en_riesgo > 0, referencia)

    # 3. Impacto: posición del monto (0 a 1) entre las órdenes con hallazgos de la misma moneda,
    #    partida en tres tercios. Ej.: percentil 0,2 -> 1 (bajo); 0,5 -> 2 (medio); 0,9 -> 3 (alto).
    con = tab[con_hallazgos]
    percentil = con.monto_referencia_impacto.groupby(con.moneda, observed=True).rank(method="first", pct=True)
    tab["percentil_moneda"] = percentil.reindex(tab.index, fill_value=0.0)
    tab["impacto"] = np.ceil(tab.percentil_moneda * 3).astype(int)

    # 4. Puntaje y nivel
    tab["puntaje_prioridad"] = (100 * ((tab.severidad - 1) * 3 + tab.impacto) / 9).round(1).where(con_hallazgos, 0.0)
    tab["nivel_prioridad"] = [nivel_prioridad(s, i) for s, i in zip(tab.severidad, tab.impacto)]

    # 5. Razón, etapa, responsable y acción (según el hallazgo principal)
    razon = {k: v["razon"] for k, v in HALLAZGOS.items()}
    etapa = {k: v["etapa"] for k, v in HALLAZGOS.items()}
    accion = {k: v["accion"] for k, v in HALLAZGOS.items()}
    tab["razon_principal"] = principal.map(razon).where(con_hallazgos, "Sin hallazgos")
    tab["etapa_control"] = principal.map(etapa).where(con_hallazgos, "Sin hallazgos")
    tab["responsable_sugerido"] = tab.etapa_control.map(RESPONSABLES).fillna("-")
    tab["accion_sugerida"] = principal.map(accion).where(con_hallazgos, "Sin acción; seguimiento normal")

    # 6. Explicación para negocio (una por orden)
    tab["explicacion_para_negocio"] = [explicar(x) for x in tab.itertuples()]

    # 7. Salida: primero las 6 columnas de la plantilla, luego las de gestión y trazabilidad
    res = pd.DataFrame({
        "id_orden": tab.id_orden.astype(str),
        "puntaje_prioridad": tab.puntaje_prioridad,
        "nivel_prioridad": tab.nivel_prioridad,
        "razon_principal": tab.razon_principal,
        "explicacion_para_negocio": tab.explicacion_para_negocio,
        "fecha_generacion": pd.Timestamp.now().strftime("%Y-%m-%d"),
        "severidad": tab.severidad,
        "impacto": tab.impacto,
        "etapa_control": tab.etapa_control,
        "responsable_sugerido": tab.responsable_sugerido,
        "accion_sugerida": tab.accion_sugerida,
        "area_solicitante": tab.area_solicitante.astype(str),
        "moneda": tab.moneda.astype(str),
        "monto_en_riesgo": tab.monto_en_riesgo.round(2),
        "monto_referencia_impacto": tab.monto_referencia_impacto.round(2),
        "percentil_moneda": tab.percentil_moneda.round(4),
        "hallazgos": tab.hallazgos,
        "estado_orden": tab.estado_orden.astype(str),
        "sociedad": tab.sociedad.astype(str),
        "id_proveedor": tab.id_proveedor.astype(str),
        "fecha_orden_invalida": tab.fecha_orden_invalida,
        "fecha_corte": cfg.fecha_corte.strftime("%Y-%m-%d"),
    })
    # Ranking: mayor puntaje primero; a igual puntaje, mayor monto relativo dentro de su moneda.
    res = res.sort_values(["puntaje_prioridad", "percentil_moneda", "id_orden"],
                          ascending=[False, False, True]).reset_index(drop=True)
    res.insert(6, "ranking", range(1, len(res) + 1))
    return res


# ----------------------------------------------------------------------------- resúmenes
def resumen_por_etapa(res: pd.DataFrame) -> pd.DataFrame:
    """Órdenes y dinero en riesgo por etapa del proceso, siempre dentro de cada moneda."""
    x = res[res.severidad > 0].copy()
    x["es_alta"] = x.nivel_prioridad == "ALTA"
    x["es_media"] = x.nivel_prioridad == "MEDIA"
    g = x.groupby(["moneda", "etapa_control", "responsable_sugerido"], as_index=False).agg(
        ordenes=("id_orden", "count"),
        ordenes_alta=("es_alta", "sum"),
        ordenes_media=("es_media", "sum"),
        monto_en_riesgo=("monto_en_riesgo", "sum"))
    total_moneda = g.groupby("moneda").monto_en_riesgo.transform("sum")
    g["pct_monto_moneda"] = (100 * g.monto_en_riesgo / total_moneda).round(1)
    g["monto_en_riesgo"] = g.monto_en_riesgo.round(2)
    return g.sort_values(["moneda", "monto_en_riesgo"], ascending=[True, False]).reset_index(drop=True)


def resumen_por_area(res: pd.DataFrame) -> pd.DataFrame:
    """Por área solicitante: participación en órdenes, en ALTA y en dinero en riesgo (solo COP)."""
    x = res.copy()
    x["es_alta"] = x.nivel_prioridad == "ALTA"
    x["es_alta_o_media"] = x.nivel_prioridad.isin(["ALTA", "MEDIA"])
    x["riesgo_cop"] = x.monto_en_riesgo.where(x.moneda == "COP", 0.0)
    g = x.groupby("area_solicitante", as_index=False).agg(
        ordenes=("id_orden", "count"),
        ordenes_alta=("es_alta", "sum"),
        pct_alta_media=("es_alta_o_media", "mean"),
        riesgo_cop=("riesgo_cop", "sum"))
    g["pct_ordenes"] = (100 * g.ordenes / g.ordenes.sum()).round(1)
    g["pct_alta_media"] = (100 * g.pct_alta_media).round(1)
    g["pct_riesgo_cop"] = (100 * g.riesgo_cop / g.riesgo_cop.sum()).round(1)
    g["riesgo_cop"] = g.riesgo_cop.round(0)
    return g.sort_values("pct_riesgo_cop", ascending=False).reset_index(drop=True)
