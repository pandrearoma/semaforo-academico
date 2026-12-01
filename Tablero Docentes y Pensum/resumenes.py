"""
Resúmenes precalculados de Desarrollo Curricular para el Tablero Docentes y
Pensum.

El tablero solo necesita cifras por programa, asignatura y periodo (y por
docente en el detalle), pero leer los ~3M de filas preparadas tardaba ~30 s
y ocupaba mucha RAM en cada arranque. Este módulo calcula esas cifras una
vez con DuckDB y las guarda en Parquet pequeños dentro de "resumenes/".
El tablero los regenera solo cuando cambian los datos de origen, las reglas
de preparación de comun o este archivo (ver resumenes_actualizados).

Ejecución manual (opcional; el tablero lo hace solo si hace falta):
    uv run "Tablero Docentes y Pensum/resumenes.py"
"""
import glob
import hashlib
import json
import os
import sys
import time

import duckdb

RUTA_TABLERO = os.path.dirname(os.path.abspath(__file__))
RUTA_PROYECTO = os.path.dirname(RUTA_TABLERO)
if RUTA_PROYECTO not in sys.path:
    sys.path.insert(0, RUTA_PROYECTO)

from comun.desarrollo_curricular import (  # noqa: E402
    ESTADOS_RETIRO, PATRONES_ARCHIVOS, RUTA_CACHE_PARQUET, RUTA_CARPETA,
    construir_datos_preparados, huella_preparacion,
)

RUTA_RESUMENES = os.path.join(RUTA_TABLERO, "resumenes")
RUTA_META = os.path.join(RUTA_RESUMENES, "meta.json")

# Clasificación del resultado de UNA matrícula (columna "Resultado"), para
# contar aprobados/reprobados/cancelados por grupo. Es más preciso que
# Categoria_Retencion para esto porque ese campo resume la situación del
# estudiante en todo el programa, no el resultado de esta materia puntual.
RESULTADOS_APROBADO = ["Aprobó", "Habilitó y Aprobó"]
RESULTADOS_REPROBADO = ["Reprobó", "Reprobó Inasistencia", "Habilitó y Reprobó"]
RESULTADOS_CANCELADO = ["Canceló"]

COLUMNAS_ORIGEN = [
    "Año", "Semestre", "Programa", "Codigo_Asignatura", "Asignatura", "Nivel",
    "Definitiva", "Categoria_Retencion", "Resultado", "Documento", "Id_Grupo", "Grupo",
]


def _lista_sql(valores) -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in sorted(valores))


# Una fila por matrícula (estudiante + grupo): el origen trae una fila por
# sesión, así que una materia de dos días a la semana contaba doble en
# matrículas, promedios y tasas. La nota, el resultado y el estado son los
# mismos en todas las sesiones de una matrícula.
SQL_BASE = """
CREATE TEMP TABLE base AS
SELECT
    CAST(Programa AS VARCHAR)           AS Programa,
    -- Algunos códigos traen espacios (" 580304002"); el Pensum se limpia igual.
    trim(CAST(Codigo_Asignatura AS VARCHAR)) AS Codigo_Asignatura,
    CAST("Año" AS VARCHAR)              AS Anio,
    CAST(Semestre AS VARCHAR)           AS Semestre,
    CAST(Documento AS VARCHAR)          AS Documento,
    CAST(Id_Grupo AS VARCHAR)           AS Id_Grupo,
    -- Número de grupo como en Grupo Docente ("101", no "101.0")
    regexp_replace(trim(CAST(Grupo AS VARCHAR)), '\\.0$', '') AS Grupo,
    CAST(Asignatura AS VARCHAR)         AS Asignatura,
    CAST(Nivel AS VARCHAR)              AS Nivel,
    CAST(Resultado AS VARCHAR)          AS Resultado,
    CASE WHEN isnan(Definitiva) THEN NULL ELSE Definitiva END AS Definitiva,
    CAST(Categoria_Retencion AS VARCHAR) IN ({retiro}) AS Es_Retiro
FROM datos
WHERE Programa IS NOT NULL AND Codigo_Asignatura IS NOT NULL;

CREATE TEMP TABLE matriculas AS
SELECT
    Programa, Codigo_Asignatura, Anio, Semestre, Documento, Id_Grupo,
    max(Definitiva)   AS Nota,
    bool_or(Es_Retiro) AS Es_Retiro
FROM base
GROUP BY ALL;
"""

# Sumas y conteos (no promedios) para que el tablero pueda agregar varios
# periodos sumando: promedio = suma_notas / n_notas, etc.
SQL_METRICAS = """
SELECT
    Programa, Codigo_Asignatura, Anio, Semestre,
    CAST(count(*) AS BIGINT)                AS Matriculas,
    CAST(count(Nota) AS BIGINT)             AS N_Notas,
    sum(Nota)                    AS Suma_Notas,
    CAST(count_if(Nota >= 3.0) AS BIGINT)   AS N_Aprobadas,
    CAST(count_if(Es_Retiro) AS BIGINT)     AS N_Retiro
FROM matriculas
GROUP BY ALL
"""

# Nombre y nivel más frecuentes con que Desarrollo Curricular registró cada
# asignatura en cada programa. Se usan solo cuando el programa no cruza con
# ningún Pensum (la lista oficial de materias sale del Pensum).
SQL_ASIGNATURAS = """
SELECT
    Programa, Codigo_Asignatura,
    mode(Asignatura) AS Asignatura,
    mode(Nivel)      AS Nivel
FROM base
GROUP BY ALL
"""

# Grupos en los que se matricularon estudiantes de cada programa, con sus
# resultados. El detalle del tablero busca los grupos por aquí (y no por el
# programa que figura en Grupo Docente) porque las materias de servicio,
# como Cálculo o Geometría, las programa la facultad que las dicta y no el
# programa del estudiante.
SQL_GRUPOS = """
WITH por_matricula AS (
    SELECT
        Programa, Codigo_Asignatura, Anio, Semestre, Grupo, Documento, Id_Grupo,
        any_value(Resultado) AS Resultado
    FROM base
    WHERE Grupo IS NOT NULL
    GROUP BY ALL
)
SELECT
    Programa, Codigo_Asignatura, Anio, Semestre, Grupo,
    CAST(count(*) AS BIGINT)                             AS Estudiantes,
    CAST(count_if(Resultado IN ({aprobado})) AS BIGINT)  AS Aprobaron,
    CAST(count_if(Resultado IN ({reprobado})) AS BIGINT) AS Reprobaron,
    CAST(count_if(Resultado IN ({cancelado})) AS BIGINT) AS Cancelaron
FROM por_matricula
GROUP BY ALL
"""


# Historial académico por estudiante, para la programación académica (ver
# programacion.py). Se lee del caché Parquet COMPLETO y no de los datos
# preparados: la preparación excluye los registros de grupo 0, que son
# reconocimientos (homologación, transferencia, cambio de pensum...) y
# cuentan como materias aprobadas para los prerrequisitos.
SQL_HISTORIAL = """
SELECT
    CAST(Programa AS VARCHAR)                 AS Programa,
    CAST(Documento AS VARCHAR)                AS Documento,
    trim(CAST(Codigo_Asignatura AS VARCHAR))  AS Codigo_Asignatura,
    CAST("Año" AS VARCHAR)                    AS Anio,
    CAST(Semestre AS VARCHAR)                 AS Semestre,
    bool_or(CAST(Resultado AS VARCHAR) IN ({aprobado}))         AS Aprobo,
    bool_and(coalesce(CAST(Resultado AS VARCHAR), '') = 'Canceló') AS Cancelada,
    -- Grupo 0 = reconocimiento (no ocupa cupo en un grupo); se registra en
    -- el período en que se reconoce, p. ej. al pasar de una tecnología a la
    -- ingeniería por ciclo propedéutico.
    bool_and(trim(CAST(Grupo AS VARCHAR)) IN ('0', '0.0'))      AS Reconocida
FROM read_parquet('{ruta}')
WHERE Programa IS NOT NULL AND Documento IS NOT NULL AND Codigo_Asignatura IS NOT NULL
GROUP BY ALL
"""


def _rutas_origen() -> list:
    rutas = [RUTA_CACHE_PARQUET]
    for patron in PATRONES_ARCHIVOS:
        rutas.extend(glob.glob(os.path.join(RUTA_CARPETA, patron)))
    return [r for r in rutas if os.path.exists(r)]


def _version_actual() -> str:
    """Cambia si cambian las reglas de preparación de comun o este archivo
    (por ejemplo, una consulta SQL)."""
    with open(os.path.abspath(__file__), "rb") as archivo:
        codigo = archivo.read()
    return hashlib.md5(codigo + huella_preparacion().encode()).hexdigest()


def resumenes_actualizados() -> bool:
    """True si los resúmenes existen, se generaron con el código actual y
    son más nuevos que todos los datos de origen."""
    if not os.path.exists(RUTA_META):
        return False
    with open(RUTA_META, encoding="utf-8") as archivo:
        meta = json.load(archivo)
    if meta.get("version") != _version_actual():
        return False
    return all(os.path.getmtime(ruta) <= meta["generado"] for ruta in _rutas_origen())


def version_resumenes() -> str:
    """Identificador de la generación actual, para usarlo como clave de
    st.cache_data al leer los resúmenes."""
    with open(RUTA_META, encoding="utf-8") as archivo:
        meta = json.load(archivo)
    return f"{meta['version']}-{meta['generado']}"


def construir_resumenes() -> None:
    inicio = time.time()
    datos = construir_datos_preparados(COLUMNAS_ORIGEN)  # noqa: F841 (lo lee DuckDB por nombre)
    os.makedirs(RUTA_RESUMENES, exist_ok=True)

    conexion = duckdb.connect()
    conexion.execute(SQL_BASE.format(retiro=_lista_sql(ESTADOS_RETIRO)))
    del datos  # DuckDB ya copió lo necesario a "base"

    salidas = {
        "metricas_periodo.parquet": SQL_METRICAS,
        "asignaturas_dc.parquet": SQL_ASIGNATURAS,
        "grupos_programa.parquet": SQL_GRUPOS.format(
            aprobado=_lista_sql(RESULTADOS_APROBADO),
            reprobado=_lista_sql(RESULTADOS_REPROBADO),
            cancelado=_lista_sql(RESULTADOS_CANCELADO),
        ),
        # construir_datos_preparados ya dejó el caché Parquet al día.
        "historial.parquet": SQL_HISTORIAL.format(
            aprobado=_lista_sql(RESULTADOS_APROBADO),
            ruta=RUTA_CACHE_PARQUET.replace("\\", "/"),
        ),
    }
    for nombre, consulta in salidas.items():
        ruta = os.path.join(RUTA_RESUMENES, nombre).replace("\\", "/")
        conexion.execute(f"COPY ({consulta}) TO '{ruta}' (FORMAT parquet)")
    conexion.close()

    # El meta se escribe al final: si el proceso se interrumpe a mitad, los
    # resúmenes quedan marcados como desactualizados y se regeneran.
    with open(RUTA_META, "w", encoding="utf-8") as archivo:
        json.dump({"version": _version_actual(), "generado": time.time()}, archivo)
    print(f"Resúmenes generados en {time.time() - inicio:.0f} s: {RUTA_RESUMENES}")


if __name__ == "__main__":
    construir_resumenes()
