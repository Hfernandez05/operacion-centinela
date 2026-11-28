# Operación Centinela: priorización de operaciones antes del cierre

## 1. Problema y respuesta

**Pregunta:** ¿qué operaciones conviene revisar y por qué?

**Respuesta:** un flujo reproducible en Python va de los 10 CSV (1.320.698 filas) a `salidas/resultado_priorizacion.csv`. El archivo tiene una fila por cada una de las 150.000 órdenes. Cada orden se ubica en una **matriz de riesgo**: la gravedad del hallazgo por el impacto económico dentro de su moneda.

| Nivel | Órdenes | % de órdenes | Dinero en riesgo en COP | Tasa histórica de incidencia |
|---|---|---|---|---|
| **ALTA** | 4.073 | 2,7 % | 1,34 billones (40 %) | 36,8 %  |
| MEDIA | 22.393 | 14,9 % | 1,88 billones (56 %) | 24,0 % |
| BAJA | 46.100 | 30,7 % | 0,16 billones (5 %) | 21,3 % |
| SIN_HALLAZGOS | 77.434 | 51,6 % | 0 | 12,7 % |

La tasa histórica de incidencia viene de comparar cuantas de las órdenes en un nivel sí tuvieron incidencia (tuvo_incidencia = 1 o 0). la etiqueta histórica no se usa para calcular la prioridad, solo para validarla al final. Esa etiqueta no existe para órdenes muy nuevas.

**Dónde se rompe el control y quién revisa** (COP):

| Etapa del proceso | Responsable sugerido | Órdenes (todas las monedas) | Dinero en riesgo COP |
|---|---|---|---|
| Cruce factura–pedido–recepción | Cuentas por pagar y Compras | 17.941 | 3,01 billones (89 %) |
| Registro contable | Contabilidad | 1.853 | 0,37 billones (11 %) |
| Recepción y entregas | Almacén y área solicitante | 52.734 | Compromiso pendiente, no dinero facturado |
| Maestro de proveedores | Datos maestros (Compras) | 38 | Falla de control |

**No hay un área solicitante crítica.** Cada una de las 8 áreas tiene entre el 11 % y el 14 % de las órdenes y una proporción casi igual del dinero en riesgo (ver: `resumen_por_area.csv`). Lo mismo pasa por sociedad, naturaleza de la cuenta y segmento del proveedor (notebook 02, prueba 9). El problema es del proceso, no de un área.

## 2. Arquitectura

```
datos/*.csv ─► carga.py ─► limpieza.py ─► integracion.py ─► priorizacion.py ─► validacion.py ─► salidas/
               tipos y     duplicados,    corte temporal y   hallazgos, matriz,  12 controles +
               usecols     ids, bitácora  agregación por     etapa, explicación  tasa histórica
                                          grano
config.py: corte, tolerancias, hallazgos con su severidad, etapa, responsable y acción
pipeline.py: orquesta y se detiene si algún control falla   ·   notebooks/: 01 inspección → 02 pruebas → 03 resultados
```

| Salida (`salidas/`) | Contenido |
|---|---|
| `resultado_priorizacion.csv` | Las 6 columnas de la plantilla, más ranking, severidad, impacto, etapa, responsable, acción, área solicitante, moneda, monto en riesgo y hallazgos |
| `resumen_por_etapa.csv` / `resumen_por_area.csv` | Órdenes y dinero en riesgo por etapa del control (por moneda) y por área solicitante |
| `validacion_historica.csv` | Tasa de incidencia y tipos de incidencia por nivel |
| `controles.csv` / `reporte_calidad.csv` | Los 12 controles, y la bitácora de limpieza, corte y columnas excluidas |
| `facturas_sin_orden.csv` / `resumen.json` | 942 facturas sin orden al corte; conteos de la corrida |

- Solo se cargan las columnas necesarias (`usecols`).
- Los códigos se leen como texto y los campos de baja cardinalidad como `category`.
- Los importes van en `float64`.
- Las agregaciones son vectorizadas, y cada `merge` declara `validate=` para fallar ante una cardinalidad inesperada.

## 3. Granularidad

| Grano | Tablas | Tratamiento |
|---|---|---|
| Línea / recepción / movimiento | `detalle_facturas`, `recepciones`, `movimientos_contables` | Se agregan **antes** de cruzar |
| Posición (`id_orden` + `posicion`) | `posiciones_orden` ← recepciones y detalle agregados |  Pedido, recibido y facturado |
| Factura | `facturas` ← movimientos agregados  | Cada factura apunta a una sola orden  |
| **Orden** | Tabla analítica final | Una fila por `id_orden` |

Un JOIN directo inflaría la cantidad pedida en un 30 % (notebook 02, prueba 1).

## 4. Supuestos y decisiones (`src/config.py` evidencia en notebooks 01 y 02)

1. **Corte 2026-11-30**, la última `fecha_orden`. Cada tabla se filtra por su propia fecha de disponibilidad:
   - recepciones por `fecha_recepcion`: se excluyen 52.602;
   - facturas por `fecha_carga_sistema`: se excluyen 15.881, junto con su detalle las acompaña;
   - movimientos por `fecha_contabilizacion`.
2. **Leakage:** no se leen `estado_gestion`, `fecha_cierre_incidencia`, `severidad` ni `fecha_extraccion`.
3. **Duplicados exactos eliminados:** posiciones (250), recepciones (300), incidencias (500) y proveedores (1). Si se conservaran, inflarían cantidades.
4. **Líneas de factura repetidas (18.243) conservadas.** Las 75.000 facturas cuadran con sus líneas solo si se conservan; si se eliminan, se descuadran 16.550. Se toman como posible doble cobro.
5. **Ids** con `strip` + `upper`. El `id_orden` vacío no se imputa.La fecha imposible (`2026-13-05`) queda nula y la orden se conserva.
6. **Tolerancias:**
   - 0,01 u. en cantidades: la cantidad facturada viene redondeada a 2 decimales y el desvío implícito es como mucho 0,005;
   - 1 unidad monetaria en saldos contables;
   - relativa de 1e-9 en los controles de suma.
7. **Monedas:** nunca se suman. El impacto se define con el tercil del monto dentro de cada moneda.
8. **Pedido, recibido y facturado** solo en cuentas con `admite_recepcion = 1`; en las demás, facturado contra pedido.
9. **Campos `estado_*`:** están sin fecha. Se asume que reflejan el estado al corte.

## 5. Método: matriz de riesgo

| Severidad | Hallazgos | Etapa |
|---|---|---|
| **3** | Facturado mayor a lo pedido · Proveedor fuera del maestro | Cruce · Maestro |
| **2** | Facturado sin recepción suficiente | Cruce |
| **2** | Anulada con saldo · Reversada sin recontabilizar · Sin contabilizar | Registro contable |
| **2** | Orden cerrada sin recepciones | Recepción |
| **1** | Recepción pendiente > 30 días | Recepción |

**Descartados por no discriminar en el histórico:** cancelada con movimiento, solicitante = receptor, proveedor bloqueado, riesgo_maestro alto y tasa de incidencia del proveedor (notebook 02, prueba 7).

**Cálculo de la prioridad:**
- **Impacto** = tercil (1–3), dentro de la moneda, del **monto en riesgo**: unidades facturadas por encima del menor entre pedido y recibido × precio, más las diferencias contables. Si el hallazgo no es monetario, se usa el valor pendiente o el de la orden.
- **`puntaje_prioridad`** = ((severidad − 1) × 3 + impacto) / 9 × 100.
- **Nivel:** ALTA ≥ 85 (severidad 3 con impacto ≥ 2), MEDIA ≥ 50, BAJA > 0.
- La severidad manda. La matriz simétrica se probó y llevaba 14.258 órdenes a ALTA, con una tasa de incidencia menor (notebook 02, prueba 8).

**Explicación:**
- `razon_principal` es el hallazgo más grave.
- `etapa_control` y `responsable_sugerido` salen de ese hallazgo.
- `explicacion_para_negocio` lista todos los hallazgos con sus cifras, por ejemplo: «Prioridad ALTA (severidad 3/3, impacto 3/3). Revisa: Cuentas por pagar y Compras. Se facturaron 4,90 u. más de lo pedido en una o más posiciones (totales de la orden: 54,00 u. pedidas y 53,90 facturadas)… Monto en riesgo: USD 2.182.613».

## 6. Controles y validación

- **12 controles** (`validacion.py`), verifican:
  - id único y universo completo; plantilla sin nulos; posiciones sin inflar;
  - cantidades y valores por moneda conservados entre la fuente, la posición y la orden;
  - factura = suma de sus líneas, REGISTRO = factura, reversos opuestos;
  - misma moneda en factura y orden, una orden por factura;
  - coherencia entre matriz de riesgo, nivel y explicación;
  - resumen por etapa = total.
- **Validación histórica:** ALTA tiene 2,1 veces la tasa base y concentra la SOBREFACTURACIÓN (29 % de sus órdenes). SIN_HALLAZGOS queda en 0,7 veces. REGISTRO_TARDÍO no se explica con los datos disponibles.
- **10 pruebas `pytest`:** un mini-dataset de casos conocidos (id sucio, duplicados, líneas repetidas, eventos posteriores al corte, anulada con saldo, proveedor inexistente, factura sin orden) más una prueba sobre el volumen completo.

## 7. Ejecución

```bash
pip install -r requirements.txt
# copiar los 10 CSV en datos/
python -m src.pipeline                      # corte 2026-11-30
python -m src.pipeline --corte 2026-12-31   # siguiente cierre
python -m pytest -q
jupyter notebook notebooks/                 # inspección, pruebas y resultados (ya ejecutados)
```

**Presentación:** `Operacion_Centinela.pdf` (5 diapositivas). 

## 8. Preguntas para el dueño funcional

1. ¿Quién responde por cada etapa (Compras, Cuentas por pagar, Contabilidad, Almacén)? ¿La revisión va a ellos o al área solicitante?
2. ¿Hay un maestro de los centros de costo por gerencia o línea de negocio, para ver el riesgo con más sentido que el área del solicitante?
3. ¿Cuántas órdenes puede revisar cada equipo por cierre? ¿Hay una tasa de cambio oficial de cierre?
4. ¿Qué fecha hace "conocida" una factura? Hay facturas registradas antes del corte pero cargadas después.
5. ¿Cómo se define REGISTRO_TARDÍO? ¿Las líneas de factura idénticas son entregas legítimas o dobles cobros?
6. ¿Una orden cerrada sin recepción puede ser legítima? ¿El plazo de 30 días es aceptado?
8. ¿Qué es el proveedor P9999999? ¿Hay historial con fecha de los estados?

## 9. Limitaciones y siguiente incremento

**Limitaciones:**
- La severidad es de negocio y está contrastada con el histórico.
- El tercil depende de la distribución de cada cierre.
- Los estados no tienen fecha asociada..

**Siguiente incremento:**
1. Corrida mensual cambiando la fecha de corte.
2. Tablas en Parquet y cargas incrementales.
3. Tasa de cambio oficial para comparar todas las monedas en COP.
4. Recalibrar la severidad con las revisiones confirmadas por cada responsable.

## 10. Uso de IA

Se usó Claude (Anthropic) como asistente para:
- redactar código src, la presentación y la documentación.

Cómo se validó:
- cada decisión se probó con los datos completos (notebooks 01 y 02);
- los resultados pasan 12 controles  y 10 pruebas;

