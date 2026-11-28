"""Reglas de limpieza explícitas.

No se elimina información sin evidencia. Solo se quitan duplicados exactos cuando
se demuestra que inflan cifras (posiciones, recepciones, incidencias, maestro de proveedores).
Las líneas repetidas de detalle_facturas NO se eliminan: el encabezado de la factura
(valor_factura) solo cuadra con la suma de líneas si se conservan; se citan en la explicación.
"""
import pandas as pd


class Bitacora:
    """Lista de reglas de calidad aplicadas: qué tabla, qué regla, cuántas filas y qué se hizo."""

    def __init__(self) -> None:
        self.filas: list[dict] = []

    def registrar(self, tabla: str, regla: str, afectadas: int, tratamiento: str) -> None:
        self.filas.append({"tabla": tabla, "regla": regla, "filas_afectadas": int(afectadas),
                           "tratamiento": tratamiento})

    def como_df(self) -> pd.DataFrame:
        return pd.DataFrame(self.filas, columns=["tabla", "regla", "filas_afectadas", "tratamiento"])


def normalizar_id(s: pd.Series) -> pd.Series:
    """Quita espacios y pasa a mayúsculas. Vacíos -> NA."""
    out = s.astype("string").str.strip().str.upper()
    return out.mask(out == "", pd.NA)


def _ids(df: pd.DataFrame, cols: list[str], tabla: str, bit: Bitacora) -> None:
    for c in cols:
        antes = df[c].astype("string")
        df[c] = normalizar_id(df[c])
        cambiados = int(((antes != df[c]) & antes.notna() & df[c].notna()).sum())
        if cambiados:
            bit.registrar(tabla, f"{c} con espacios/minúsculas", cambiados, "Normalizado (strip + upper)")


def _fechas_invalidas(df: pd.DataFrame, cols: list[str], tabla: str, bit: Bitacora) -> None:
    for c in cols:
        txt = f"{c}_txt"
        malas = df[c].isna() & df[txt].notna()
        if malas.any():
            ej = ", ".join(df.loc[malas, txt].head(3))
            bit.registrar(tabla, f"{c} inválida (ej. {ej})", malas.sum(),
                          "Se deja NaT y se reporta como calidad de dato; no se imputa")
        df.drop(columns=txt, inplace=True)


def _dedup_exactos(df: pd.DataFrame, tabla: str, bit: Bitacora, motivo: str) -> pd.DataFrame:
    dup = df.duplicated()
    if dup.any():
        bit.registrar(tabla, "Filas duplicadas exactas", dup.sum(), motivo)
    return df.loc[~dup].reset_index(drop=True)


def limpiar(t: dict[str, pd.DataFrame]) -> tuple[dict[str, pd.DataFrame], Bitacora]:
    bit = Bitacora()
    t = {k: v.copy() for k, v in t.items()}

    # --- Maestros ------------------------------------------------------------------------
    prov = t["proveedores"]
    _ids(prov, ["id_proveedor"], "proveedores", bit)
    prov = _dedup_exactos(prov, "proveedores", bit, "Eliminadas (mismo proveedor repetido)")
    assert prov.id_proveedor.is_unique, "proveedores: PK duplicada con atributos distintos"
    t["proveedores"] = prov

    usu = t["usuarios_areas"]
    _ids(usu, ["id_usuario"], "usuarios_areas", bit)
    usu = usu.drop_duplicates()
    assert usu.id_usuario.is_unique, "usuarios_areas: un usuario con dos áreas"
    t["usuarios_areas"] = usu

    cat = t["catalogo_cuentas"]
    cat["cuenta_contable"] = cat.cuenta_contable.str.strip()
    t["catalogo_cuentas"] = cat

    # --- Órdenes -------------------------------------------------------------------------
    o = t["ordenes_compra"]
    _ids(o, ["id_orden", "id_proveedor", "id_usuario_solicitante"], "ordenes_compra", bit)
    _fechas_invalidas(o, ["fecha_orden"], "ordenes_compra", bit)
    o["sociedad"] = o.sociedad.astype("string").str.strip().astype("category")
    assert o.id_orden.is_unique, "ordenes_compra: id_orden duplicado tras normalizar"
    sin_maestro = ~o.id_proveedor.isin(prov.id_proveedor)
    if sin_maestro.any():
        bit.registrar("ordenes_compra", "id_proveedor inexistente en maestro "
                      f"({', '.join(o.loc[sin_maestro, 'id_proveedor'].unique()[:3])})",
                      sin_maestro.sum(), "Se conserva la orden; es un hallazgo de severidad 3")
    t["ordenes_compra"] = o

    # --- Posiciones ----------------------------------------------------------------------
    p = t["posiciones_orden"]
    _ids(p, ["id_orden"], "posiciones_orden", bit)
    _fechas_invalidas(p, ["fecha_entrega_prevista"], "posiciones_orden", bit)
    p = _dedup_exactos(p, "posiciones_orden", bit,
                       "Eliminadas: misma (id_orden, posicion) repetida duplicaría valor y cantidad pedida")
    assert not p.duplicated(["id_orden", "posicion"]).any(), "posiciones: PK compuesta duplicada"
    t["posiciones_orden"] = p

    # --- Recepciones ---------------------------------------------------------------------
    r = t["recepciones"]
    _ids(r, ["id_recepcion", "id_orden"], "recepciones", bit)
    _fechas_invalidas(r, ["fecha_recepcion"], "recepciones", bit)
    r = _dedup_exactos(r, "recepciones", bit,
                       "Eliminadas: mismo id_recepcion cargado dos veces (inflaría lo recibido)")
    assert r.id_recepcion.is_unique, "recepciones: id_recepcion duplicado con datos distintos"
    neg = r.cantidad_recibida <= 0
    if neg.any():
        bit.registrar("recepciones", "cantidad_recibida <= 0", neg.sum(),
                      "Se conserva (podría ser devolución); se reporta como calidad de dato")
    t["recepciones"] = r

    # --- Facturas ------------------------------------------------------------------------
    f = t["facturas"]
    _ids(f, ["id_factura", "id_proveedor"], "facturas", bit)
    _fechas_invalidas(f, ["fecha_documento", "fecha_registro", "fecha_carga_sistema"], "facturas", bit)
    assert f.id_factura.is_unique
    t["facturas"] = f

    d = t["detalle_facturas"]
    _ids(d, ["id_factura", "id_orden"], "detalle_facturas", bit)
    d["posicion"] = d.posicion.round().astype("Int16")
    vacias = d.id_orden.isna()
    if vacias.any():
        bit.registrar("detalle_facturas", "id_orden vacío", vacias.sum(),
                      f"No se imputa orden. Se aíslan en salidas/facturas_sin_orden.csv "
                      f"({d.loc[vacias, 'id_factura'].nunique()} facturas completas)")
    rep = d.duplicated(keep="first")
    if rep.any():
        bit.registrar("detalle_facturas", "Líneas idénticas repetidas dentro de la factura", rep.sum(),
                      "Se CONSERVAN: valor_factura = suma de líneas incluyéndolas. Se citan en la explicación")
    d["linea_repetida"] = rep
    t["detalle_facturas"] = d

    m = t["movimientos_contables"]
    _ids(m, ["id_movimiento", "id_factura", "referencia_movimiento"], "movimientos_contables", bit)
    _fechas_invalidas(m, ["fecha_contabilizacion"], "movimientos_contables", bit)
    assert m.id_movimiento.is_unique
    t["movimientos_contables"] = m

    # --- Incidencias (solo validación) --------------------------------------------------
    i = t["incidencias_historicas"]
    _ids(i, ["id_orden"], "incidencias_historicas", bit)
    i = _dedup_exactos(i, "incidencias_historicas", bit, "Eliminadas (misma etiqueta repetida)")
    nulas = i.tuvo_incidencia.isna()
    if nulas.any():
        bit.registrar("incidencias_historicas", "tuvo_incidencia nulo", nulas.sum(),
                      "Excluida de la validación (no se imputa la etiqueta)")
    i = i.loc[~nulas]
    assert i.id_orden.is_unique, "incidencias: etiquetas contradictorias para la misma orden"
    t["incidencias_historicas"] = i.reset_index(drop=True)

    # --- Integridad referencial (informativa) ---------------------------------------------
    ids_o = set(o.id_orden)
    for tabla, df in [("posiciones_orden", p), ("recepciones", r), ("detalle_facturas", d),
                      ("incidencias_historicas", i)]:
        hu = df.id_orden.notna() & ~df.id_orden.isin(ids_o)
        bit.registrar(tabla, "id_orden sin cruce con ordenes_compra (tras normalizar)", hu.sum(),
                      "Control: debe ser 0" if not hu.any() else "Se excluyen del análisis por orden")
    llaves_posicion = p[["id_orden", "posicion"]]
    for tabla, df in [("recepciones", r), ("detalle_facturas", d.dropna(subset=["id_orden"]))]:
        cruce = df[["id_orden", "posicion"]].merge(llaves_posicion, how="left", indicator=True)
        huerfanas = (cruce["_merge"] == "left_only").sum()      # filas sin posición correspondiente
        bit.registrar(tabla, "(id_orden, posicion) sin cruce con posiciones_orden", huerfanas,
                      "Control: debe ser 0")
    hu = ~f.id_proveedor.isin(prov.id_proveedor)
    bit.registrar("facturas", "id_proveedor inexistente en maestro", hu.sum(), "Se marca vía la orden asociada")
    return t, bit
