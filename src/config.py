"""Parámetros del pipeline. Todo supuesto de negocio vive aquí para que sea fácil de revisar.
"""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]

# Para cada hallazgo:
#   severidad: 3 alta, 2 media, 1 baja
#   razon:     texto corto para negocio
#   etapa:     etapa del proceso donde falló el control
#   accion:    qué se recomienda hacer
# El orden importa: si una orden tiene varios hallazgos, la razón principal es el primero de esta lista.
HALLAZGOS = {
    "facturado_mayor_pedido": {
        "severidad": 3, "razon": "Facturado mayor a lo pedido", "etapa": "Cruce factura-pedido-recepción",
        "accion": "Retener el pago y pedir nota crédito o soporte al proveedor"},
    "proveedor_fuera_maestro": {
        "severidad": 3, "razon": "Proveedor inexistente en el maestro", "etapa": "Maestro de proveedores",
        "accion": "Validar el proveedor con maestros antes de pagar o contabilizar"},
    "facturado_mayor_recibido": {
        "severidad": 2, "razon": "Facturado sin recepción suficiente", "etapa": "Cruce factura-pedido-recepción",
        "accion": "Confirmar la entrega con el área solicitante antes de pagar"},
    "anulada_con_saldo": {
        "severidad": 2, "razon": "Factura anulada con saldo contable", "etapa": "Registro contable",
        "accion": "Reversar el registro contable de la factura anulada"},
    "sin_contabilizar": {
        "severidad": 2, "razon": "Factura vigente sin contabilizar", "etapa": "Registro contable",
        "accion": "Contabilizar o provisionar la factura antes del cierre"},
    "reversada_sin_recont": {
        "severidad": 2, "razon": "Factura reversada sin recontabilizar", "etapa": "Registro contable",
        "accion": "Verificar si falta volver a registrar la factura"},
    "cerrada_sin_recepcion": {
        "severidad": 2, "razon": "Orden cerrada sin recepciones", "etapa": "Recepción y entregas",
        "accion": "Verificar el cierre de la orden sin evidencia de recepción"},
    "recepcion_vencida": {
        "severidad": 1, "razon": "Recepción vencida más de 30 días", "etapa": "Recepción y entregas",
        "accion": "Hacer seguimiento a la entrega con el proveedor"},
}

# Quién responde por cada etapa del proceso.
RESPONSABLES = {
    "Cruce factura-pedido-recepción": "Cuentas por pagar y Compras",
    "Maestro de proveedores": "Datos maestros (Compras)",
    "Registro contable": "Contabilidad",
    "Recepción y entregas": "Almacén y área solicitante",
}


@dataclass(frozen=True)
class Config:
    dir_datos: Path = RAIZ / "datos"
    dir_salidas: Path = RAIZ / "salidas"

    # --- Corte temporal (para no usar información futura) ------------------------------
    # Cierre de noviembre = última fecha_orden del dataset.
    #   recepciones: fecha_recepcion <= corte
    #   facturas (y su detalle): fecha_carga_sistema <= corte
    #   movimientos: fecha_contabilizacion <= corte
    fecha_corte: pd.Timestamp = pd.Timestamp("2026-11-30")

    # --- Tolerancias ------------------------------------------------------------------
    # cantidad_facturada viene redondeada a 2 decimales, por eso se toleran 0,01 u. por posición.
    tol_cantidad_abs: float = 0.01
    tol_saldo_abs: float = 1.0        # saldo contable que se considera cero (en la moneda)
    tol_suma_rel: float = 1e-9        # margen para comparar sumas muy grandes (redondeo de decimales)
    dias_atraso: int = 30             # recepción pendiente más de N días después de la fecha prevista


CFG = Config()
