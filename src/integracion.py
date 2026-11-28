"""Corte temporal y unión de tablas.

Antes de unir dos tablas, se agrega la que tiene más de una fila por llave.
    recepciones y detalle de facturas -> una fila por posición de la orden
    movimientos contables             -> una fila por factura
    posiciones y facturas             -> una fila por orden
Cada merge lleva `validate=` para que pandas avise si una unión duplicaría filas.
"""

import numpy as np
import pandas as pd

from .config import Config
from .limpieza import Bitacora


# ----------------------------------------------------------------------------- corte
def aplicar_corte(t: dict[str, pd.DataFrame], cfg: Config, bit: Bitacora) -> dict[str, pd.DataFrame]:
    corte = cfg.fecha_corte
    ordenes = t["ordenes_compra"]
    recepciones = t["recepciones"]
    facturas = t["facturas"]
    detalle = t["detalle_facturas"]
    movimientos = t["movimientos_contables"]

    # Una orden con fecha inválida se conserva (no se sabe su fecha, pero sí existe).
    ordenes_c = ordenes[(ordenes.fecha_orden <= corte) | ordenes.fecha_orden.isna()]
    recepciones_c = recepciones[recepciones.fecha_recepcion <= corte]
    facturas_c = facturas[facturas.fecha_carga_sistema <= corte]
    detalle_c = detalle[detalle.id_factura.isin(facturas_c.id_factura)]
    movimientos_c = movimientos[(movimientos.fecha_contabilizacion <= corte)
                                & movimientos.id_factura.isin(facturas_c.id_factura)]

    motivo = "Excluidas para no usar información futura al cierre"
    regla = f"Posterior al corte {corte.date()}"
    bit.registrar("ordenes_compra", f"{regla} (fecha_orden)", len(ordenes) - len(ordenes_c), motivo)
    bit.registrar("recepciones", f"{regla} (fecha_recepcion)", len(recepciones) - len(recepciones_c), motivo)
    bit.registrar("facturas", f"{regla} (fecha_carga_sistema)", len(facturas) - len(facturas_c), motivo)
    bit.registrar("detalle_facturas", f"{regla} (factura cargada)", len(detalle) - len(detalle_c), motivo)
    bit.registrar("movimientos_contables", f"{regla} (fecha_contabilizacion y factura cargada)",
                  len(movimientos) - len(movimientos_c), motivo)

    registrada_no_cargada = (facturas.fecha_registro <= corte) & (facturas.fecha_carga_sistema > corte)
    bit.registrar("facturas", "Registrada contablemente al corte pero cargada después",
                  registrada_no_cargada.sum(),
                  "No se considera conocida (criterio: fecha_carga_sistema). Pregunta al dueño funcional")

    t_corte = dict(t)
    t_corte["ordenes_compra"] = ordenes_c
    t_corte["recepciones"] = recepciones_c
    t_corte["facturas"] = facturas_c
    t_corte["detalle_facturas"] = detalle_c
    t_corte["movimientos_contables"] = movimientos_c
    return t_corte


# ----------------------------------------------------------------------------- facturas
def tabla_facturas(t: dict[str, pd.DataFrame], cfg: Config) -> pd.DataFrame:
    """Una fila por factura, con su suma de líneas, su orden y su situación contable."""
    facturas = t["facturas"]
    detalle = t["detalle_facturas"]
    movimientos = t["movimientos_contables"]

    # Suma de las líneas de cada factura
    lineas = detalle.groupby("id_factura", as_index=False).agg(suma_lineas=("valor_linea", "sum"))

    # Orden a la que pertenece cada factura (si una factura tuviera dos órdenes, el merge fallaría)
    orden_de_factura = detalle.dropna(subset=["id_orden"])[["id_factura", "id_orden"]].drop_duplicates()

    # Saldo contable neto de la factura (registro + reverso + recontabilización)
    neto = movimientos.groupby("id_factura", as_index=False).agg(neto_contable=("importe", "sum"))

    # Solo los movimientos de tipo REGISTRO
    registros = movimientos[movimientos.tipo_movimiento == "REGISTRO"]
    registro = registros.groupby("id_factura", as_index=False).agg(
        importe_registro=("importe", "sum"), n_registro=("importe", "count"))

    ft = facturas.merge(lineas, on="id_factura", how="left", validate="1:1")
    ft = ft.merge(orden_de_factura, on="id_factura", how="left", validate="1:1")
    ft = ft.merge(neto, on="id_factura", how="left", validate="1:1")
    ft = ft.merge(registro, on="id_factura", how="left", validate="1:1")
    ft = ft.fillna({"neto_contable": 0, "importe_registro": 0, "n_registro": 0})

    anulada = ft.estado_factura == "ANULADA"
    tiene_saldo = ft.neto_contable.abs() > cfg.tol_saldo_abs
    tiene_registro = ft.n_registro > 0

    ft["anulada_con_saldo"] = anulada & tiene_saldo
    ft["sin_contabilizar"] = ~anulada & ~tiene_registro
    ft["reversada_sin_recont"] = ~anulada & tiene_registro & ~tiene_saldo

    # Dinero involucrado en cada caso (0 si la factura no tiene ese problema)
    ft["valor_anulada_con_saldo"] = ft.neto_contable.where(ft.anulada_con_saldo, 0)
    ft["valor_sin_contabilizar"] = ft.valor_factura.where(ft.sin_contabilizar, 0)
    ft["valor_reversada_sin_recont"] = ft.valor_factura.where(ft.reversada_sin_recont, 0)
    return ft


# ----------------------------------------------------------------------------- posiciones
def tabla_posiciones(t: dict[str, pd.DataFrame], ft: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """Una fila por posición de la orden: pedido vs. recibido vs. facturado."""
    posiciones = t["posiciones_orden"]
    recepciones = t["recepciones"]
    detalle = t["detalle_facturas"]
    llave = ["id_orden", "posicion"]

    recibido = recepciones.groupby(llave, as_index=False).agg(
        cantidad_recibida=("cantidad_recibida", "sum"), n_recepciones=("id_recepcion", "count"))

    # Solo cuentan como facturadas las líneas de facturas vigentes (no anuladas)
    facturas_vigentes = ft.loc[ft.estado_factura != "ANULADA", "id_factura"]
    lineas_vigentes = detalle[detalle.id_orden.notna() & detalle.id_factura.isin(facturas_vigentes)]
    facturado = lineas_vigentes.groupby(llave, as_index=False).agg(
        cantidad_facturada=("cantidad_facturada", "sum"), valor_facturado=("valor_linea", "sum"))

    cuentas = t["catalogo_cuentas"][["cuenta_contable", "admite_recepcion"]]

    pos = posiciones.merge(recibido, on=llave, how="left", validate="1:1")
    pos = pos.merge(facturado, on=llave, how="left", validate="1:1")
    pos = pos.merge(cuentas, on="cuenta_contable", how="left", validate="m:1")
    pos = pos.fillna({"cantidad_recibida": 0, "n_recepciones": 0, "cantidad_facturada": 0, "valor_facturado": 0})

    pedida = pos.cantidad_pedida
    recibida = pos.cantidad_recibida
    facturada = pos.cantidad_facturada
    tol = cfg.tol_cantidad_abs
    exige_recepcion = pos.admite_recepcion == 1     # el catálogo dice si la cuenta exige recepción

    # Facturado por encima de lo pedido
    exceso_pedido = facturada - pedida
    pos["exceso_sobre_pedido"] = exceso_pedido.where(exceso_pedido > tol, 0)

    # Facturado por encima de lo recibido (solo en cuentas que exigen recepción)
    exceso_recibido = facturada - recibida
    pos["exceso_sobre_recibido"] = exceso_recibido.where((exceso_recibido > tol) & exige_recepcion, 0)

    # Unidades sin respaldo: lo facturado por encima de lo que está pedido Y recibido.
    # Así una misma unidad no se cuenta dos veces (exceso sobre pedido y sobre recibido).
    respaldo = np.minimum(pedida, recibida).where(exige_recepcion, pedida)
    sin_respaldo = facturada - respaldo
    pos["unidades_sin_respaldo"] = sin_respaldo.where(sin_respaldo > tol, 0)

    # Pendiente de recibir con la fecha de entrega vencida hace más de N días
    limite = cfg.fecha_corte - pd.Timedelta(days=cfg.dias_atraso)
    pendiente = pedida - recibida
    vencida = (pendiente > tol) & (pos.fecha_entrega_prevista < limite)
    pos["pendiente_vencido"] = pendiente.where(vencida, 0)
    pos["dias_atraso"] = (cfg.fecha_corte - pos.fecha_entrega_prevista).dt.days.where(vencida, 0)

    pos["valor_sin_respaldo"] = pos.unidades_sin_respaldo * pos.valor_unitario
    pos["valor_pendiente_vencido"] = pos.pendiente_vencido * pos.valor_unitario
    return pos


# ----------------------------------------------------------------------------- orden
def tabla_ordenes(t: dict[str, pd.DataFrame], pos: pd.DataFrame, ft: pd.DataFrame) -> pd.DataFrame:
    """Tabla final de análisis: una fila por orden con todo lo que usan los hallazgos."""
    ordenes = t["ordenes_compra"]

    # 1. Posiciones -> orden
    por_posiciones = pos.groupby("id_orden", as_index=False).agg(
        valor_orden=("valor_posicion", "sum"),
        cantidad_pedida=("cantidad_pedida", "sum"),
        cantidad_recibida=("cantidad_recibida", "sum"),
        cantidad_facturada=("cantidad_facturada", "sum"),
        valor_facturado=("valor_facturado", "sum"),
        n_recepciones=("n_recepciones", "sum"),
        exceso_sobre_pedido=("exceso_sobre_pedido", "sum"),
        exceso_sobre_recibido=("exceso_sobre_recibido", "sum"),
        valor_sin_respaldo=("valor_sin_respaldo", "sum"),
        pendiente_vencido=("pendiente_vencido", "sum"),
        valor_pendiente_vencido=("valor_pendiente_vencido", "sum"),
        dias_atraso_max=("dias_atraso", "max"),
    )

    # 2. Facturas -> orden (cuántas facturas tienen cada problema y por cuánto dinero)
    por_facturas = ft.dropna(subset=["id_orden"]).groupby("id_orden", as_index=False).agg(
        n_anulada_con_saldo=("anulada_con_saldo", "sum"),
        valor_anulada_con_saldo=("valor_anulada_con_saldo", "sum"),
        n_sin_contabilizar=("sin_contabilizar", "sum"),
        valor_sin_contabilizar=("valor_sin_contabilizar", "sum"),
        n_reversada_sin_recont=("reversada_sin_recont", "sum"),
        valor_reversada_sin_recont=("valor_reversada_sin_recont", "sum"),
    )

    # 3. Líneas de factura idénticas repetidas (se conservan y se citan como posible doble cobro)
    repetidas = t["detalle_facturas"].groupby("id_orden", as_index=False).agg(
        lineas_repetidas=("linea_repetida", "sum"))

    # 4. Área del usuario que pidió la orden
    areas = t["usuarios_areas"].rename(columns={"id_usuario": "id_usuario_solicitante",
                                                "area_nombre": "area_solicitante"})

    tab = ordenes.merge(por_posiciones, on="id_orden", how="left", validate="1:1")
    tab = tab.merge(por_facturas, on="id_orden", how="left", validate="1:1")
    tab = tab.merge(repetidas, on="id_orden", how="left", validate="1:1")
    tab = tab.merge(areas, on="id_usuario_solicitante", how="left", validate="m:1")

    # Una orden sin posiciones o sin facturas queda con vacíos en esas columnas: se pasan a 0.
    numericas = list(por_posiciones.columns[1:]) + list(por_facturas.columns[1:]) + ["lineas_repetidas"]
    tab[numericas] = tab[numericas].fillna(0)

    tab["area_solicitante"] = tab.area_solicitante.astype("string").fillna("Sin área")
    tab["proveedor_fuera_maestro"] = ~tab.id_proveedor.isin(t["proveedores"].id_proveedor)
    tab["fecha_orden_invalida"] = tab.fecha_orden.isna()
    return tab


def construir(t: dict[str, pd.DataFrame], cfg: Config, bit: Bitacora):
    t_corte = aplicar_corte(t, cfg, bit)
    ft = tabla_facturas(t_corte, cfg)
    pos = tabla_posiciones(t_corte, ft, cfg)
    tab = tabla_ordenes(t_corte, pos, ft)
    sin_orden = ft[ft.id_orden.isna()]
    return t_corte, ft, pos, tab, sin_orden
