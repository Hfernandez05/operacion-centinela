"""Carga de fuentes con tipos explícitos y solo las columnas necesarias.

Decisiones de rendimiento:
- `usecols` descarta columnas sin uso analítico o con riesgo de leakage (ver COLUMNAS_EXCLUIDAS).
- Identificadores y códigos (sociedad, cuenta_contable) se leen como texto: evita perder ceros
  a la izquierda o que '1000' se convierta en número.
"""

from pathlib import Path

import pandas as pd

FMT_FECHA = "%Y-%m-%d"

ESQUEMA: dict[str, dict] = {
    "ordenes_compra": {
        "usecols": ["id_orden", "fecha_orden", "id_proveedor", "id_usuario_solicitante",
                    "moneda", "estado_orden", "sociedad"],
        "dtype": {"id_orden": str, "fecha_orden": str, "id_proveedor": str,
                  "id_usuario_solicitante": str, "moneda": "category",
                  "estado_orden": "category", "sociedad": "category"},
        "fechas": ["fecha_orden"],
    },
    "posiciones_orden": {
        "usecols": ["id_orden", "posicion", "cuenta_contable", "cantidad_pedida",
                    "valor_unitario", "valor_posicion", "fecha_entrega_prevista"],
        "dtype": {"id_orden": str, "posicion": "Int16", "cuenta_contable": "category",
                  "cantidad_pedida": "float64", "valor_unitario": "float64",
                  "valor_posicion": "float64", "fecha_entrega_prevista": str},
        "fechas": ["fecha_entrega_prevista"],
    },
    "recepciones": {
        "usecols": ["id_recepcion", "id_orden", "posicion", "fecha_recepcion", "cantidad_recibida"],
        "dtype": {"id_recepcion": str, "id_orden": str, "posicion": "Int16",
                  "fecha_recepcion": str, "cantidad_recibida": "float64"},
        "fechas": ["fecha_recepcion"],
    },
    "facturas": {
        "usecols": ["id_factura", "id_proveedor", "fecha_documento", "fecha_registro", "moneda",
                    "valor_factura", "estado_factura", "fecha_carga_sistema"],
        "dtype": {"id_factura": str, "id_proveedor": str, "fecha_documento": str,
                  "fecha_registro": str, "moneda": "category", "valor_factura": "float64",
                  "estado_factura": "category", "fecha_carga_sistema": str},
        "fechas": ["fecha_documento", "fecha_registro", "fecha_carga_sistema"],
    },
    "detalle_facturas": {
        "usecols": ["id_factura", "id_orden", "posicion", "valor_linea", "cantidad_facturada"],
        # posicion viene como '10.0' y con vacíos: se lee float y luego se pasa a Int16 nullable.
        "dtype": {"id_factura": str, "id_orden": str, "posicion": "float64",
                  "valor_linea": "float64", "cantidad_facturada": "float64"},
        "fechas": [],
    },
    "movimientos_contables": {
        "usecols": ["id_movimiento", "id_factura", "fecha_contabilizacion", "importe",
                    "tipo_movimiento", "referencia_movimiento"],
        "dtype": {"id_movimiento": str, "id_factura": str, "fecha_contabilizacion": str,
                  "importe": "float64", "tipo_movimiento": "category",
                  "referencia_movimiento": str},
        "fechas": ["fecha_contabilizacion"],
    },
    "incidencias_historicas": {
        "usecols": ["id_orden", "tuvo_incidencia", "tipo_incidencia"],
        "dtype": {"id_orden": str, "tuvo_incidencia": "float64", "tipo_incidencia": "category"},
        "fechas": [],
    },
    "proveedores": {
        "usecols": ["id_proveedor"],
        "dtype": {"id_proveedor": str},
        "fechas": [],
    },
    "usuarios_areas": {
        "usecols": ["id_usuario", "area_nombre"],
        "dtype": {"id_usuario": str, "area_nombre": "category"},
        "fechas": [],
    },
    "catalogo_cuentas": {
        "usecols": ["cuenta_contable", "tipo_cuenta", "admite_recepcion"],
        "dtype": {"cuenta_contable": str, "tipo_cuenta": "category", "admite_recepcion": "int8"},
        "fechas": [],
    },
}

COLUMNAS_EXCLUIDAS = {
    "proveedores.nombre_proveedor": "Sintético, sin valor analítico.",
    "proveedores.pais/segmento/estado/fecha_alta/riesgo_maestro": "Sin poder discriminante en el "
        "histórico (notebook 02); el diccionario advierte que riesgo_maestro no equivale al riesgo del caso.",
    "usuarios_areas.nivel_experiencia/activo": "Sin poder discriminante; 'activo' es una foto actual "
        "sin fecha (posible leakage). area_nombre sí se usa, solo como dimensión de reporte.",
    "posiciones_orden.centro_costo": "No hay maestro que lo asocie a un área o gerencia (pregunta al dueño).",
    "recepciones.estado_recepcion": "Constante ('REGISTRADA').",
    "recepciones.usuario_recepcion": "Solicitante = receptor no discriminó en el histórico (notebook 02).",
    "movimientos_contables.documento_contable": "Relación 1:1 con id_movimiento.",
    "movimientos_contables.cuenta_contable": "Constante (240800, Cuentas por pagar).",
    "movimientos_contables.fecha_extraccion": "Metadato técnico posterior a la contabilización "
        "(10-30 días); no disponible en el momento de decisión.",
    "incidencias_historicas.severidad": "Inconsistente (SIN_INCIDENCIA con severidad MEDIA/ALTA).",
    "incidencias_historicas.estado_gestion": "Posterior al hecho: leakage.",
    "incidencias_historicas.fecha_cierre_incidencia": "Posterior al hecho: leakage.",
}

def leer_tabla(nombre: str, dir_datos: Path) -> pd.DataFrame:
    """Lee una tabla según ESQUEMA. Las fechas inválidas quedan NaT (se reportan en limpieza)."""
    esq = ESQUEMA[nombre]
    df = pd.read_csv(
        dir_datos / f"{nombre}.csv",
        usecols=esq["usecols"],
        dtype=esq["dtype"],
        keep_default_na=True,
        na_values=[""],
    )
    for col in esq["fechas"]:
        df[f"{col}_txt"] = df[col]  # se conserva el texto original para trazabilidad
        df[col] = pd.to_datetime(df[col], format=FMT_FECHA, errors="coerce")
    return df

def cargar_todo(dir_datos: Path) -> dict[str, pd.DataFrame]:
    return {nombre: leer_tabla(nombre, dir_datos) for nombre in ESQUEMA}
