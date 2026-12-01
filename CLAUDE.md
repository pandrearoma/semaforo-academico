# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Proyecto

Analítica académica del ITM (Instituto Tecnológico Metropolitano): dos tableros Streamlit + scripts de análisis sobre datos institucionales por periodo (año/semestre, 2018–2026). Todo el código, comentarios y UI están en español; mantener ese idioma y el estilo de comentarios que explican el *porqué* de cada regla de datos. No hay tests ni linter.

Los datos crudos, los cachés Parquet y los logs están en `.gitignore` porque contienen información personal de estudiantes y docentes: nunca versionarlos.

## Comandos

Dependencias gestionadas con uv (`pyproject.toml` + `uv.lock`, Python 3.12 fijado por `.python-version`). pandas está limitado a `<3` a propósito: pandas 3 cambia el dtype por defecto del texto y la limpieza de `comun` asume pandas 2; subirlo requiere comparar cifras antes/después. Streamlit reciente: usar `width="stretch"` (no `use_container_width`). uv está en `%USERPROFILE%\.local\bin`; si no está en el PATH de la shell, agregarlo.

```powershell
uv sync                          # crea/actualiza .venv
uv sync --group icfes            # + matplotlib, solo para ICFES (en pausa)
uv add <paquete>                 # nueva dependencia (actualiza pyproject y uv.lock)

# Lanzar ambos tableros (8501 principal, 8502 Docentes y Pensum) y abrir el navegador
.\iniciar_tableros.bat

# Lanzar uno solo
uv run streamlit run "Tablero Principal\app.py" --server.port 8501
uv run streamlit run "Tablero Docentes y Pensum\app.py" --server.port 8502

# Regenerar cachés Parquet del tablero Docentes y Pensum (tras cambiar CSV de Grupo Docente o el Excel de Pensum)
uv run "Tablero Docentes y Pensum\organizar_datos.py"

# Regenerar a mano los resúmenes del tablero Docentes y Pensum (el tablero lo hace solo si hace falta)
uv run "Tablero Docentes y Pensum\resumenes.py"
```

Para comprobar un tablero sin abrir el navegador: `streamlit.testing.v1.AppTest.from_file(<ruta app.py>, default_timeout=900).run()` y revisar `at.exception` (la primera carga del Tablero Principal, ~3M filas, tarda 1–2 min; la del de Docentes, <1 s si los resúmenes están al día).

## Estructura

- `comun/desarrollo_curricular.py` — carga, limpieza y preparación de Desarrollo Curricular, compartida por los dos tableros. Las reglas de datos se cambian **solo aquí**.
- `Tablero Principal/app.py` — tablero general (KPIs, rankings, horarios, deserción).
- `Tablero Docentes y Pensum/` — tablero para jefes de programa con dos vistas: Desempeño (malla por nivel con semáforo y detalle de grupos, docentes y horarios) y Programación (demanda y grupos sugeridos para el período siguiente). Además: `organizar_datos.py`, `resumenes.py` y `programacion.py` (lógica de la programación, sin Streamlit).
- `ICFES (en pausa)/` — proyecto **en pausa**: `limpiar_inscritos.py`, `analisis_icfes_desempeno.py` (requiere `uv sync --group icfes`), sus gráficos y los datos de `Inscritos/`. No modificarlo salvo que se pida; lee el Parquet crudo, sin las reglas de `comun`.
- Raíz: datos crudos (`Desarrollo Curricular/`, `Grupo Docente/`, `Pensum - Plan de estudio.xlsx`), `cache_desarrollo_curricular.parquet`, `iniciar_tableros.bat`, `logs/`.

Los `app.py` están en subcarpetas, así que se agrega la raíz del proyecto a `sys.path` antes de `from comun... import` (en el de Docentes lo hace `resumenes.py`).

## Arquitectura de datos

Fuentes crudas, un archivo por periodo con nombre `... AÑO(SEMESTRE).ext` (el año/semestre se extrae del nombre con `(\d{4})\((\d)\)` cuando falta en el contenido):

- `Desarrollo Curricular/` — una fila por estudiante × grupo × sesión (~2.3M filas). CSV históricos (separador/codificación variables) y Excel desde 2024 (fila en blanco antes del encabezado, encabezados con espacios, `Estado_Matricula` → `Estado`).
- `Grupo Docente/` — CSV de docentes y horarios por grupo.
- `ICFES (en pausa)/Inscritos/` — Excel de admisiones con puntajes ICFES.
- `Pensum - Plan de estudio.xlsx` — plan de estudios oficial.

Flujo y dependencias entre cachés:

1. `comun.desarrollo_curricular.cargar_datos(columnas=None)` construye `cache_desarrollo_curricular.parquet` (unión + limpieza en `_construir_datos_desde_csv`). Se reconstruye solo si algún archivo fuente tiene mtime más nuevo que el caché.
2. Al leer, aplica `_preparar_para_analisis` (exclusión de registros sin clase y de `FACULTADES_EXCLUIDAS`, marca de virtuales, unificación de nombres, cancelación selectiva vs total, anulación de notas que no son calificaciones). Estas reglas van **fuera** del Parquet a propósito, para cambiarlas sin reconstruirlo. Si se pasan `columnas`, se leen además las de `COLUMNAS_PREPARACION`; si un paso nuevo usa otra columna, hay que añadirla ahí.
3. `_huella_preparacion()` hashea el código fuente de las funciones de preparación y sus constantes, y forma parte de la clave de `st.cache_data`. Si se añade una nueva función o constante a la preparación, hay que añadirla a esas listas o los tableros seguirán sirviendo datos viejos. Por lo mismo, no envolver `cargar_datos` en otro `@st.cache_data`.
4. `Tablero Docentes y Pensum/organizar_datos.py` genera `cache_grupo_docente.parquet` y `cache_pensum.parquet` junto al tablero. El tablero cruza las fuentes con `clave_programa` (solo ignora tildes, mayúsculas y espacios): Desarrollo Curricular y Grupo Docente escriben el programa igual, y la columna `Pensum` del plan de estudios es ese nombre + versión (`"INGENIERÍA BIOMÉDICA 4-0"`). **No** quitar prefijos como "Maestría en" o sufijos como "- Virtual": así se mezclaban programas distintos. El Pensum trae todas las versiones de cada programa; el tablero muestra una (`Id_Pensum` mayor = más reciente, por defecto) elegida en un selector.
   - Grupos del detalle: se buscan por código + periodo + número de grupo entre los grupos con estudiantes del programa (`grupos_programa.parquet`), **no** por el programa de Grupo Docente, porque las materias de servicio (Cálculo, Geometría…) las programa la facultad que las dicta. El número de grupo se normaliza sin `.0` en ambas fuentes.
5. El tablero Docentes y Pensum **no** carga las ~3M filas: `resumenes.py` usa `comun.construir_datos_preparados` (sin caché de Streamlit) y DuckDB para dejar en `resumenes/` sumas y conteos por matrícula (programa × asignatura × periodo, y por grupo). Guarda sumas, no promedios, para poder agregar varios periodos. `meta.json` guarda una versión (hash de `resumenes.py` + huella de preparación) y la hora de generación; el tablero los regenera solo si cambia la versión o algún dato de origen es más nuevo. Las cifras nuevas que necesite el tablero deben agregarse como consulta en `resumenes.py`. Los códigos de asignatura se limpian con `trim` (algunos traen espacios, igual que en el Pensum).
6. Programación académica (`programacion.py`): `historial.parquet` (un registro por estudiante × asignatura × periodo, con `Aprobo`/`Cancelada`/`Reconocida`) se genera desde el caché Parquet **completo**, no desde los datos preparados, porque los reconocimientos de grupo 0 (homologación, transferencia, cambio de pensum…) cuentan como aprobadas. Se registran en el período en que se reconocen, así que **no** deben contarse como matrículas que ocupan grupo (ni en repitentes, tasas o ingresos). El tablero lo lee filtrado por programa con DuckDB. Reglas:
   - Activos = matriculados (no reconocidos) del programa en el semestre base que no cancelaron todo.
   - "Llegan" a una asignatura = completan todos sus prerrequisitos (`Pre_Correquisito == "Prerrequisito"`; los correquisitos no se exigen) gracias al semestre base, suponiendo que aprueban lo que cursan, y no la han aprobado. "Pendientes" = ya los cumplían antes y no la han visto (solo informativo; sumarlos empeora la estimación).
   - Estimación ajustada (por defecto en el tablero; el método "todos aprueban" queda con un interruptor): demanda = `Llegan_Ajustado` (cada estudiante pesa el producto de las tasas de aprobación de los prerrequisitos que cursa en el semestre base; tasas de los 4 períodos anteriores, mínimo 20 matrículas) + `Repiten` (inscritos en el semestre base × (1 − tasa)) + `Ingresan` (estudiantes nuevos en el programa que la cursaron en el semestre base: en ingenierías, sobre todo quienes vienen de las tecnologías).
   - Una asignatura se estima por prerrequisitos solo si los tiene en la **versión más reciente** que la incluye; si no (primer nivel, entrada al ciclo de ingeniería, versión nueva que los quitó), demanda = matriculados del programa en el semestre base.
   - `Codigo_Asignatura_Asociada` sirve para dos cosas: opciones de una electiva y equivalencias entre versiones (CDX14 ↔ CDO14). Ambas cuentan como cumplir la asignatura del pensum.
   - Cada estudiante se evalúa con **su** versión del pensum (`version_por_estudiante`: primero las asignaturas exclusivas de cada versión, con los códigos tal como se cursaron, sin aplicar equivalencias). Sin esto, en programas con varias versiones la demanda se duplicaba.
   - Validación (2024-2→2025-1 y 2025-1→2025-2, 9 programas, todas las asignaturas menos electivas): error absoluto por asignatura de 35-77 % con "todos aprueban" + referencia del año anterior → 13-59 % con la estimación ajustada + referencia del semestre base. El semestre base predijo mejor que el mismo semestre del año anterior porque los programas cambian rápido. Antes de cambiar el modelo, repetir esta comparación.

Interfaz del tablero Docentes y Pensum: la malla debe caber en una pantalla de portátil con escala de Windows (probado a 1093×614 px CSS, es decir 1366×768 al 125 %). Por eso no hay barra lateral (filtros en una fila arriba), el encabezado es compacto y las columnas de nivel se fuerzan a una fila con CSS sobre `.st-key-malla` (si no, Streamlit las apila). Cada tarjeta es un `st.button` nativo dentro de `st.container(key="tarjeta-<color>-...")`, coloreado por CSS sobre la clase `st-key-...`; los nombres se muestran en minúscula (`nombre_corto`) para no partir palabras. Tras cambios visuales, verificar con una captura a ese tamaño (Playwright con `channel="chrome"`, temporal vía `uv run --no-project --with playwright`).

## Convenciones de datos importantes

- Rendimiento: con ~2.3M filas, las columnas de `COLUMNAS_CATEGORIA` se guardan como `category` (incluidos IDs como `Documento`). Usar `observed=True` en los `groupby`, construir una sola máscara booleana en vez de filtrar en cadena y seleccionar solo las columnas necesarias antes de copiar.
- Una matrícula = `(Documento, Id_Grupo)`. El origen trae una fila por sesión, así que se deduplica por ese par antes de promediar o contar.
- Los rankings usan ajuste bayesiano (`K_BAYESIANO = 30`) en lugar de mínimos de registros (`promedio_bayesiano`, `tasa_cancelacion`).
- Aprobación: `Definitiva >= 3.0`. Deserción: `Categoria_Retencion` en `ESTADOS_RETIRO` (de `comun`; el script ICFES tiene su propia copia).
- Los decimales llegan en formato latino (`,`) y se convierten. El texto literal `"None"` en `Resultado` se convierte en `"Sin Resultado"`.
- En los ejes de periodo de Plotly, usar `update_xaxes(type="category")`; si no, "2023-1" se interpreta como fecha.
- Colores de gráficos: paleta del skill dataviz (ver constantes en `analisis_icfes_desempeno.py` y semáforo en el tablero Docentes y Pensum).
