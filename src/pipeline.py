"""Orquestador: CSV originales -> resultado_priorizacion.csv (+ resúmenes, calidad y controles).

Uso:
    python -m src.pipeline                       # parámetros de src/config.py
    python -m src.pipeline --corte 2026-12-31    # siguiente cierre (ejecución recurrente mensual)
"""

import argparse
import json
import logging
import time
from dataclasses import replace
from pathlib import Path

import pandas as pd

from . import carga, integracion, limpieza, priorizacion, validacion
from .config import CFG, Config

log = logging.getLogger("centinela")


def ejecutar(cfg: Config = CFG, escribir: bool = True) -> dict:
    t0 = time.perf_counter()
    crudo = carga.cargar_todo(cfg.dir_datos)
    filas_fuente = {k: len(v) for k, v in crudo.items()}
    limpio, bit = limpieza.limpiar(crudo)
    tc, ft, pos, tab, sin_orden = integracion.construir(limpio, cfg, bit)
    res = priorizacion.priorizar(tab, cfg)
    por_etapa = priorizacion.resumen_por_etapa(res)
    por_area = priorizacion.resumen_por_area(res)
    ctrl = validacion.controles_integridad(tc, ft, pos, tab, res, por_etapa, cfg)
    val = validacion.validacion_historica(res, limpio["incidencias_historicas"])
    calidad = pd.concat([bit.como_df(), pd.DataFrame(
        [{"tabla": k.split(".")[0], "regla": f"Columna excluida: {k}", "filas_afectadas": 0, "tratamiento": v}
         for k, v in carga.COLUMNAS_EXCLUIDAS.items()])], ignore_index=True)

    resumen = {
        "fecha_corte": str(cfg.fecha_corte.date()),
        "total_filas_fuente": sum(filas_fuente.values()), "filas_fuente": filas_fuente,
        "ordenes_priorizadas": len(res),
        "por_nivel": res.nivel_prioridad.value_counts().to_dict(),
        "por_etapa": res.etapa_control.value_counts().to_dict(),
        "facturas_sin_orden_al_corte": int(len(sin_orden)),
        "controles_ok": int(ctrl.ok.sum()), "controles_total": len(ctrl),
        "segundos": round(time.perf_counter() - t0, 1),
    }
    if escribir:
        out = Path(cfg.dir_salidas); out.mkdir(parents=True, exist_ok=True)
        enc = "utf-8-sig"                      # abre bien en Excel con tildes
        for nombre, df in [("resultado_priorizacion", res), ("resumen_por_etapa", por_etapa),
                           ("resumen_por_area", por_area), ("validacion_historica", val),
                           ("controles", ctrl), ("reporte_calidad", calidad),
                           ("facturas_sin_orden", sin_orden.drop(columns=["id_orden"]))]:
            df.to_csv(out / f"{nombre}.csv", index=False, encoding=enc)
        (out / "resumen.json").write_text(json.dumps(resumen, indent=2, ensure_ascii=False), encoding="utf-8")

    if not ctrl.ok.all():
        raise AssertionError("Controles de integridad fallidos:\n" + ctrl[~ctrl.ok].to_string())
    log.info("OK: %d órdenes, %d/%d controles, %.1fs", len(res), ctrl.ok.sum(), len(ctrl), resumen["segundos"])
    return {"resultado": res, "tabla": tab, "posiciones": pos, "facturas": ft, "controles": ctrl,
            "validacion": val, "por_etapa": por_etapa, "por_area": por_area, "calidad": calidad,
            "sin_orden": sin_orden, "resumen": resumen}


def main() -> None:
    ap = argparse.ArgumentParser(description="Operación Centinela - priorización previa al cierre")
    ap.add_argument("--corte", help="Fecha de corte AAAA-MM-DD (por defecto la de config.py)")
    ap.add_argument("--datos", help="Carpeta de CSV de entrada")
    ap.add_argument("--salidas", help="Carpeta de salida")
    a = ap.parse_args()
    cfg = CFG
    if a.corte: cfg = replace(cfg, fecha_corte=pd.Timestamp(a.corte))
    if a.datos: cfg = replace(cfg, dir_datos=Path(a.datos))
    if a.salidas: cfg = replace(cfg, dir_salidas=Path(a.salidas))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    r = ejecutar(cfg)
    print(json.dumps({k: r["resumen"][k] for k in ["fecha_corte", "total_filas_fuente", "por_nivel", "por_etapa",
                                                   "controles_ok", "controles_total", "segundos"]},
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
