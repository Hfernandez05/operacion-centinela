"""Mini-dataset sintético con casos conocidos para probar reglas de punta a punta.

Corte de prueba: 2026-11-30.
  OC00000001  caso limpio: pedido 10, recibido 4+6, facturado 10 -> Sin alertas
  OC00000002  id con espacio/minúscula en órdenes; pedido 5, facturado 8 en 2 líneas idénticas
              de 4 (línea repetida legítima en encabezado) -> Facturado mayor a lo pedido
  OC00000003  factura sin recepción y entrega vencida -> Facturado sin recepción suficiente
  OC00000004  recepción y factura posteriores al corte -> no deben contarse (anti-leakage)
  OC00000005  orden CANCELADA con factura y sin recepción -> Facturado sin recepción suficiente
  OC00000006  factura ANULADA que sigue contabilizada
  OC00000007  proveedor PX que no existe en el maestro
  F9          factura sin id_orden en el detalle
Además: recepción duplicada exacta (OC1) y posición duplicada exacta (OC3) que deben eliminarse.
"""

from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from src.config import CFG


def _w(d: Path, nombre: str, filas: list[dict]) -> None:
    pd.DataFrame(filas).to_csv(d / f"{nombre}.csv", index=False)


@pytest.fixture()
def datos_mini(tmp_path: Path) -> Path:
    d = tmp_path / "datos"; d.mkdir()
    _w(d, "catalogo_cuentas", [
        {"cuenta_contable": "510100", "nombre_cuenta": "Servicios", "tipo_cuenta": "GASTO", "naturaleza": "SERVICIO", "admite_recepcion": 1},
        {"cuenta_contable": "240800", "nombre_cuenta": "CxP", "tipo_cuenta": "PASIVO", "naturaleza": "OTRO", "admite_recepcion": 0}])
    _w(d, "proveedores", [
        {"id_proveedor": "P1", "nombre_proveedor": "X", "pais": "CO", "segmento": "PYME", "fecha_alta": "2020-01-01", "estado": "ACTIVO", "riesgo_maestro": "BAJO"}])
    _w(d, "usuarios_areas", [
        {"id_usuario": u, "area_id": "A1", "area_nombre": "Fin", "nivel_experiencia": "EXPERTO", "activo": 1} for u in ["U1", "U2"]])
    o = lambda i, est="CERRADA", oid=None, prov="P1": {"id_orden": oid or f"OC0000000{i}", "fecha_orden": "2026-06-01", "id_proveedor": prov,
                                             "id_usuario_solicitante": "U1", "moneda": "COP", "estado_orden": est, "sociedad": "1000"}
    _w(d, "ordenes_compra", [o(1), o(2, oid=" oc00000002"), o(3), o(4), o(5, "CANCELADA"), o(6), o(7, prov="PX")])
    pos = lambda i, q, fe="2026-07-01": {"id_orden": f"OC0000000{i}", "posicion": 10, "cuenta_contable": "510100",
                                          "cantidad_pedida": q, "valor_unitario": 100.0, "valor_posicion": q * 100.0,
                                          "centro_costo": "CC1", "fecha_entrega_prevista": fe}
    _w(d, "posiciones_orden", [pos(1, 10), pos(2, 5), pos(3, 4), pos(3, 4), pos(4, 3), pos(5, 2), pos(6, 1), pos(7, 1)])
    rec = lambda rid, i, q, f: {"id_recepcion": rid, "id_orden": f"OC0000000{i}", "posicion": 10, "fecha_recepcion": f,
                                "cantidad_recibida": q, "usuario_recepcion": "U2", "estado_recepcion": "REGISTRADA"}
    _w(d, "recepciones", [rec("R1", 1, 4, "2026-06-10"), rec("R2", 1, 6, "2026-06-20"), rec("R2", 1, 6, "2026-06-20"),
                          rec("R3", 2, 5, "2026-06-10"), rec("R4", 4, 3, "2026-12-15"), rec("R5", 6, 1, "2026-06-10"), rec("R7", 7, 1, "2026-06-10")])
    fac = lambda fid, v, carga="2026-07-05", est="REGISTRADA": {
        "id_factura": fid, "id_proveedor": "P1", "fecha_documento": "2026-07-01", "fecha_registro": "2026-07-03", "moneda": "COP",
        "valor_factura": v, "estado_factura": est, "fecha_carga_sistema": carga}
    _w(d, "facturas", [fac("F1", 1000), fac("F2", 800), fac("F3", 400), fac("F4", 300, carga="2026-12-20"),
                       fac("F5", 200), fac("F6", 100, est="ANULADA"), fac("F9", 50)])
    lin = lambda fid, i, v, q: {"id_factura": fid, "id_orden": f"OC0000000{i}" if i else "", "posicion": 10.0 if i else "",
                                "valor_linea": v, "cantidad_facturada": q}
    _w(d, "detalle_facturas", [lin("F1", 1, 1000, 10), lin("F2", 2, 400, 4), lin("F2", 2, 400, 4), lin("F3", 3, 400, 4),
                               lin("F4", 4, 300, 3), lin("F5", 5, 200, 2), lin("F6", 6, 100, 1), lin("F9", None, 50, 1)])
    mov = lambda mid, fid, imp, tipo="REGISTRO", ref="", fc="2026-07-03": {
        "id_movimiento": mid, "documento_contable": "D" + mid, "id_factura": fid, "fecha_contabilizacion": fc,
        "cuenta_contable": "240800", "importe": imp, "tipo_movimiento": tipo, "referencia_movimiento": ref, "fecha_extraccion": "2027-01-01"}
    _w(d, "movimientos_contables", [mov("M1", "F1", 1000), mov("M2", "F2", 800), mov("M3", "F3", 400),
                                    mov("M4", "F4", 300, fc="2026-12-21"), mov("M5", "F5", 200), mov("M6", "F6", 100),
                                    mov("M9", "F9", 50)])
    _w(d, "incidencias_historicas", [
        {"id_orden": f"OC0000000{i}", "tuvo_incidencia": float(i in (2, 3)), "tipo_incidencia": "SIN_INCIDENCIA" if i not in (2, 3) else "SOBREFACTURACION",
         "severidad": "BAJA", "estado_gestion": "NO_APLICA", "fecha_cierre_incidencia": ""} for i in range(1, 8)])
    return d


@pytest.fixture()
def cfg_mini(datos_mini: Path, tmp_path: Path):
    return replace(CFG, dir_datos=datos_mini, dir_salidas=tmp_path / "salidas", fecha_corte=pd.Timestamp("2026-11-30"))
