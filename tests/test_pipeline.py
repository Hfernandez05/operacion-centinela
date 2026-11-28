
import pandas as pd
import pytest

from src import carga, integracion, limpieza
from src.config import CFG
from src.limpieza import normalizar_id
from src.pipeline import ejecutar
from src.validacion import PLANTILLA


# ---------------------------------------------------------------- limpieza
def test_normalizar_id_quita_espacios_y_vacios():
    s = normalizar_id(pd.Series([" oc00000001", "OC00000002 ", "", None]))
    assert s.tolist()[:2] == ["OC00000001", "OC00000002"]
    assert s.isna().tolist()[2:] == [True, True]


def test_duplicados_exactos_se_eliminan_pero_lineas_de_factura_no(datos_mini):
    t, bit = limpieza.limpiar(carga.cargar_todo(datos_mini))
    assert t["ordenes_compra"].sociedad.astype(str).eq("1000").all()      # códigos se leen como texto
    assert t["recepciones"].id_recepcion.is_unique                      # R2 duplicada eliminada
    assert not t["posiciones_orden"].duplicated(["id_orden", "posicion"]).any()
    assert len(t["detalle_facturas"]) == 8                                # las 2 líneas de F2 se conservan
    assert t["detalle_facturas"].linea_repetida.sum() == 1
    assert "OC00000002" in set(t["ordenes_compra"].id_orden)              # id normalizado
    assert "id_orden vacío" in bit.como_df().regla.str.cat(sep=" ")


# ---------------------------------------------------------------- corte / leakage
def test_corte_excluye_informacion_futura(cfg_mini):
    t, bit = limpieza.limpiar(carga.cargar_todo(cfg_mini.dir_datos))
    tc = integracion.aplicar_corte(t, cfg_mini, bit)
    assert "R4" not in set(tc["recepciones"].id_recepcion)               # recibida 2026-12-15
    assert "F4" not in set(tc["facturas"].id_factura)                    # cargada 2026-12-20
    assert "M4" not in set(tc["movimientos_contables"].id_movimiento)


# ---------------------------------------------------------------- integridad
def test_agregacion_conserva_cantidades(cfg_mini):
    t, bit = limpieza.limpiar(carga.cargar_todo(cfg_mini.dir_datos))
    tc, ft, pos, tab, _ = integracion.construir(t, cfg_mini, bit)
    assert tab.id_orden.is_unique and len(tab) == 7
    assert tab.cantidad_pedida.sum() == 26                                # sin la posición duplicada de OC3
    assert tab.cantidad_recibida.sum() == 17                              # 4+6+5+1+1, sin R2 duplicada ni R4 futura
    assert tab.cantidad_facturada.sum() == 24                             # F6 anulada, F4 futura, F9 sin orden
    assert ((ft.valor_factura - ft.suma_lineas).abs() < 1e-9).all()       # encabezado = suma de líneas


# ---------------------------------------------------------------- hallazgos y matriz
@pytest.fixture()
def mini(cfg_mini):
    r = ejecutar(cfg_mini, escribir=True)
    r["por_orden"] = r["resultado"].set_index("id_orden")
    return r


def test_salida_cumple_plantilla_y_controles(mini):
    assert list(mini["resultado"].columns[:6]) == PLANTILLA
    assert mini["controles"].ok.all(), mini["controles"][~mini["controles"].ok]
    assert mini["resultado"][PLANTILLA].notna().all().all()


def test_hallazgos_esperados(mini):
    po = mini["por_orden"]
    assert po.loc["OC00000001", "nivel_prioridad"] == "SIN_HALLAZGOS" and po.loc["OC00000001", "puntaje_prioridad"] == 0
    o2 = po.loc["OC00000002"]
    assert (o2.razon_principal, o2.severidad) == ("Facturado mayor a lo pedido", 3)
    assert "Se facturaron 3,00 u. más de lo pedido en una o más posiciones (totales de la orden: 5,00 u. pedidas y 8,00 facturadas)" in o2.explicacion_para_negocio
    assert "línea(s) de factura idénticas repetidas" in o2.explicacion_para_negocio
    assert po.loc["OC00000003", "razon_principal"] == "Facturado sin recepción suficiente"
    assert po.loc["OC00000005", "razon_principal"] == "Facturado sin recepción suficiente"
    assert po.loc["OC00000006", "razon_principal"] == "Factura anulada con saldo contable"
    assert po.loc["OC00000007", "razon_principal"] == "Proveedor inexistente en el maestro"


def test_lo_posterior_al_corte_no_cuenta(mini):
    o4 = mini["por_orden"].loc["OC00000004"]           # su recepción y su factura son de diciembre
    assert "facturado" not in o4.hallazgos and "recepcion_vencida" in o4.hallazgos


def test_etapa_y_responsable(mini):
    po = mini["por_orden"]
    assert po.loc["OC00000002", "etapa_control"] == "Cruce factura-pedido-recepción"
    assert po.loc["OC00000006", "responsable_sugerido"] == "Contabilidad"
    assert "Revisa: Contabilidad." in po.loc["OC00000006", "explicacion_para_negocio"]
    e = mini["por_etapa"]
    assert e.ordenes.sum() == (mini["resultado"].severidad > 0).sum()


def test_matriz_coherente(mini, cfg_mini):
    res = mini["resultado"]
    assert res.puntaje_prioridad.is_monotonic_decreasing                  # ordenado por ranking
    con = res[res.severidad > 0]
    assert con.apply(lambda x: x.explicacion_para_negocio.startswith(f"Prioridad {x.nivel_prioridad}"), axis=1).all()
    assert (res.loc[res.nivel_prioridad == "ALTA", "severidad"] == 3).all()
    assert len(pd.read_csv(cfg_mini.dir_salidas / "facturas_sin_orden.csv")) == 1   # F9 aislada


# ---------------------------------------------------------------- datos reales (volumen completo)
@pytest.mark.skipif(not (CFG.dir_datos / "ordenes_compra.csv").exists(), reason="datos completos no disponibles")
def test_datos_reales_volumen_completo():
    r = ejecutar(CFG, escribir=False)
    assert r["controles"].ok.all(), r["controles"][~r["controles"].ok].to_string()
    assert r["resumen"]["total_filas_fuente"] > 1_300_000
    res = r["resultado"]
    assert res.id_orden.is_unique and len(res) == 150_000
    v = r["validacion"].set_index("nivel_prioridad")
    assert v.loc["ALTA", "veces_la_base"] > 1.5                          # ALTA concentra incidencias históricas
    assert v.loc["ALTA", "tasa_incidencia"] > v.loc["SIN_HALLAZGOS", "tasa_incidencia"]
