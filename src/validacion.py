"""Controles de integridad (si alguno falla, la corrida se detiene) y validación contra el histórico."""

import pandas as pd

from .config import Config
from .priorizacion import nivel_prioridad

PLANTILLA = ["id_orden", "puntaje_prioridad", "nivel_prioridad", "razon_principal",
             "explicacion_para_negocio", "fecha_generacion"]


def iguales(a: float, b: float, cfg: Config) -> bool:
    """Compara dos sumas con un margen mínimo (los totales en COP son tan grandes que los
    decimales pueden diferir por redondeo)."""
    return abs(a - b) <= cfg.tol_suma_rel * max(1.0, abs(a))


def controles_integridad(tc: dict, ft: pd.DataFrame, pos: pd.DataFrame, tab: pd.DataFrame,
                         res: pd.DataFrame, por_etapa: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    ordenes = tc["ordenes_compra"]
    posiciones = tc["posiciones_orden"]
    recepciones = tc["recepciones"]
    detalle = tc["detalle_facturas"]
    movimientos = tc["movimientos_contables"]

    facturas_vigentes = ft.loc[ft.estado_factura != "ANULADA", "id_factura"]
    lineas_vigentes = detalle[detalle.id_orden.notna() & detalle.id_factura.isin(facturas_vigentes)]
    moneda_de_orden = ordenes.set_index("id_orden").moneda.astype(str)

    filas = []

    def control(nombre: str, ok: bool, detalle_txt: str = "") -> None:
        filas.append({"control": nombre, "ok": bool(ok), "detalle": detalle_txt})

    # 01-02. Una fila por orden y plantilla completa
    control("01 id_orden único y universo completo",
            res.id_orden.is_unique and len(res) == len(ordenes) == len(tab), f"{len(res)} órdenes")
    control("02 plantilla: 6 columnas en orden y sin nulos",
            list(res.columns[:6]) == PLANTILLA and res[PLANTILLA].notna().all().all())

    # 03. Agregar antes de unir: una fila por posición
    control("03 posiciones sin inflar",
            len(pos) == len(posiciones) and not pos.duplicated(["id_orden", "posicion"]).any(),
            f"{len(pos)} posiciones")

    # 04. Las cantidades no cambian al pasar de la fuente a la posición y a la orden
    ok_pedida = iguales(posiciones.cantidad_pedida.sum(), tab.cantidad_pedida.sum(), cfg)
    ok_recibida = (iguales(recepciones.cantidad_recibida.sum(), pos.cantidad_recibida.sum(), cfg)
                   and iguales(pos.cantidad_recibida.sum(), tab.cantidad_recibida.sum(), cfg))
    ok_facturada = (iguales(lineas_vigentes.cantidad_facturada.sum(), pos.cantidad_facturada.sum(), cfg)
                    and iguales(pos.cantidad_facturada.sum(), tab.cantidad_facturada.sum(), cfg))
    control("04 cantidades pedida/recibida/facturada conservadas", ok_pedida and ok_recibida and ok_facturada)

    # 05. Los valores tampoco cambian, revisados moneda por moneda (nunca se suman monedas distintas)
    ok_valores = True
    for moneda in tab.moneda.astype(str).unique():
        pos_moneda = posiciones[posiciones.id_orden.map(moneda_de_orden) == moneda]
        lin_moneda = lineas_vigentes[lineas_vigentes.id_orden.map(moneda_de_orden) == moneda]
        tab_moneda = tab[tab.moneda.astype(str) == moneda]
        ok_valores = (ok_valores
                      and iguales(pos_moneda.valor_posicion.sum(), tab_moneda.valor_orden.sum(), cfg)
                      and iguales(lin_moneda.valor_linea.sum(), tab_moneda.valor_facturado.sum(), cfg))
    control("05 valor pedido y facturado conservados por moneda", ok_valores)

    # 06-08. Conciliaciones de documentos
    control("06 factura = suma de sus líneas",
            ((ft.valor_factura - ft.suma_lineas).abs() <= cfg.tol_saldo_abs).all())
    con_registro = ft[ft.n_registro > 0]
    control("07 importe REGISTRO = valor de la factura",
            ((con_registro.importe_registro - con_registro.valor_factura).abs() <= cfg.tol_saldo_abs).all())
    importe_de = movimientos.set_index("id_movimiento").importe
    con_referencia = movimientos[movimientos.referencia_movimiento.notna()]
    importe_referenciado = con_referencia.referencia_movimiento.map(importe_de)   # vacío si no está al corte
    diferencia = (con_referencia.importe + importe_referenciado).dropna()
    control("08 reverso y recontabilización = -importe referenciado",
            (diferencia.abs() <= cfg.tol_saldo_abs).all(),
            f"{len(con_referencia)} movimientos con referencia")

    # 09-10. Factura y orden
    con_orden = ft.dropna(subset=["id_orden"])
    control("09 moneda de la factura = moneda de la orden",
            (con_orden.moneda.astype(str) == con_orden.id_orden.map(moneda_de_orden)).all())
    ordenes_por_factura = detalle.dropna(subset=["id_orden"]).groupby("id_factura").id_orden.nunique()
    control("10 una sola orden por factura", (ordenes_por_factura <= 1).all())

    # 11. El nivel sale de la matriz y la explicación lo menciona
    nivel_esperado = [nivel_prioridad(s, i) for s, i in zip(res.severidad, res.impacto)]
    cita_nivel = [texto.startswith(f"Prioridad {nivel}")
                  for texto, nivel, sev in zip(res.explicacion_para_negocio, res.nivel_prioridad, res.severidad)
                  if sev > 0]
    control("11 nivel = matriz de riesgo y la explicación cita el nivel",
            list(res.nivel_prioridad) == nivel_esperado and all(cita_nivel))

    # 12. El resumen por etapa suma lo mismo que el detalle
    total_detalle = res.groupby("moneda").monto_en_riesgo.sum()
    total_resumen = por_etapa.groupby("moneda").monto_en_riesgo.sum()
    control("12 resumen por etapa = total del monto en riesgo por moneda",
            all(iguales(total_detalle[m], total_resumen[m], cfg) for m in total_resumen.index))

    return pd.DataFrame(filas)


def validacion_historica(res: pd.DataFrame, incidencias: pd.DataFrame) -> pd.DataFrame:
    """Tasa de incidencia histórica (ene-sep) por nivel. La etiqueta NO participa en el cálculo."""
    x = res[["id_orden", "nivel_prioridad"]].merge(incidencias, on="id_orden", how="inner", validate="1:1")
    x["tipo_incidencia"] = x.tipo_incidencia.astype(str)
    tasa_base = x.tuvo_incidencia.mean()

    g = x.groupby("nivel_prioridad").agg(ordenes_con_etiqueta=("id_orden", "count"),
                                         tasa_incidencia=("tuvo_incidencia", "mean"))
    # % de órdenes de cada nivel por tipo de incidencia (ej. pct_SOBREFACTURACION)
    tipos = pd.crosstab(x.nivel_prioridad, x.tipo_incidencia, normalize="index")
    tipos = tipos.drop(columns="SIN_INCIDENCIA", errors="ignore")
    for tipo in tipos.columns:
        g[f"pct_{tipo}"] = (100 * tipos[tipo]).round(1)
    g["veces_la_base"] = (g.tasa_incidencia / tasa_base).round(2)
    g["tasa_incidencia"] = (100 * g.tasa_incidencia).round(1)

    orden = [nivel for nivel in ["ALTA", "MEDIA", "BAJA", "SIN_HALLAZGOS"] if nivel in g.index]
    g = g.loc[orden].reset_index()
    total = pd.DataFrame([{"nivel_prioridad": "TOTAL (base)", "ordenes_con_etiqueta": len(x),
                           "tasa_incidencia": round(100 * tasa_base, 1), "veces_la_base": 1.0}])
    return pd.concat([g, total], ignore_index=True)
