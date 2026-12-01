# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Proyecto

Analítica académica del ITM (Instituto Tecnológico Metropolitano): dos tableros Streamlit + scripts de análisis sobre datos institucionales por periodo (año/semestre, 2018–2026). Todo el código, comentarios y UI están en español; mantener ese idioma y el estilo de comentarios que explican el *porqué* de cada regla de datos. No hay tests ni linter.

Los datos crudos, los cachés Parquet y los logs están en `.gitignore` porque contienen información personal de estudiantes y docentes: nunca versionarlos.

## Comandos

Dependencias gestionadas con uv (`pyproject.toml` + `uv.lock`, Python 3.8 fijado por `.python-version`). Las versiones están fijadas porque pandas 2.0.x y numpy 1.24.x son las últimas compatibles con 3.8. uv está en `%USERPROFILE%\.local\bin`; si no está en el PATH de la shell, agregarlo.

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
```

Para comprobar un tablero sin abrir el navegador: `streamlit.testing.v1.AppTest.from_file(<ruta app.py>, default_timeout=900).run()` y revisar `at.exception` (la primera carga de ~2.3M filas tarda 1–2 min).

## Estructura

- `comun/desarrollo_curricular.py` — carga, limpieza y preparación de Desarrollo Curricular, compartida por los dos tableros. Las reglas de datos se cambian **solo aquí**.
- `Tablero Principal/app.py` — tablero general (KPIs, rankings, horarios, deserción).
- `Tablero Docentes y Pensum/` — tablero para jefes de programa (malla por nivel con semáforo y detalle de docentes y horarios) + `organizar_datos.py`.
- `ICFES (en pausa)/` — proyecto **en pausa**: `limpiar_inscritos.py`, `analisis_icfes_desempeno.py` (requiere `uv sync --group icfes`), sus gráficos y los datos de `Inscritos/`. No modificarlo salvo que se pida; lee el Parquet crudo, sin las reglas de `comun`.
- Raíz: datos crudos (`Desarrollo Curricular/`, `Grupo Docente/`, `Pensum - Plan de estudio.xlsx`), `cache_desarrollo_curricular.parquet`, `iniciar_tableros.bat`, `logs/`.

Los `app.py` están en subcarpetas, así que cada uno agrega la raíz del proyecto a `sys.path` antes de `from comun... import`.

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
4. `Tablero Docentes y Pensum/organizar_datos.py` genera `cache_grupo_docente.parquet` y `cache_pensum.parquet` junto al tablero. El tablero cruza las tres fuentes por `normalizar_programa` (quita tildes, prefijos como "TECNOLOGIA EN" y sufijos como "- VIRTUAL").

## Convenciones de datos importantes

- Rendimiento: con ~2.3M filas, las columnas de `COLUMNAS_CATEGORIA` se guardan como `category` (incluidos IDs como `Documento`). Usar `observed=True` en los `groupby`, construir una sola máscara booleana en vez de filtrar en cadena y seleccionar solo las columnas necesarias antes de copiar.
- Una matrícula = `(Documento, Id_Grupo)`. El origen trae una fila por sesión, así que se deduplica por ese par antes de promediar o contar.
- Los rankings usan ajuste bayesiano (`K_BAYESIANO = 30`) en lugar de mínimos de registros (`promedio_bayesiano`, `tasa_cancelacion`).
- Aprobación: `Definitiva >= 3.0`. Deserción: `Categoria_Retencion` en `ESTADOS_RETIRO` (de `comun`; el script ICFES tiene su propia copia).
- Los decimales llegan en formato latino (`,`) y se convierten. El texto literal `"None"` en `Resultado` se convierte en `"Sin Resultado"`.
- En los ejes de periodo de Plotly, usar `update_xaxes(type="category")`; si no, "2023-1" se interpreta como fecha.
- Colores de gráficos: paleta del skill dataviz (ver constantes en `analisis_icfes_desempeno.py` y semáforo en el tablero Docentes y Pensum).
