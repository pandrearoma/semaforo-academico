"""
Tablero de Decisión para Jefes de Programa - ITM
==================================================
Dos vistas por programa y versión del pensum:
- Desempeño: todas las materias del pensum en una malla por nivel con
  semáforo (según si lo más importante es el promedio o la deserción); clic
  en una materia para ver su histórico, grupos, docentes y horarios.
- Programación: cuántos estudiantes llegan a cada asignatura el período
  siguiente y cuántos grupos abrir (ver programacion.py).

Fuentes:
- resumenes/*.parquet          (desempeño por matrícula, precalculado desde
                                comun.desarrollo_curricular; ver resumenes.py)
- cache_pensum.parquet         (plan de estudios oficial, todas las versiones)
- cache_grupo_docente.parquet  (docentes y horarios por grupo)
"""
import io
import os
import re
import unicodedata

import pandas as pd
import plotly.express as px
import streamlit as st

import programacion as pg
# resumenes.py agrega la raíz del proyecto al path (para importar "comun").
from resumenes import (
    RUTA_RESUMENES, construir_resumenes, resumenes_actualizados, version_resumenes,
)

# ==========================================================================
# 1. CONFIGURACIÓN Y RUTAS
# ==========================================================================
st.set_page_config(
    page_title="Tablero Jefe de Programa - ITM",
    page_icon="🚦",
    layout="wide",
    initial_sidebar_state="collapsed",
)

RUTA_TABLERO = os.path.dirname(os.path.abspath(__file__))

RUTA_PENSUM = os.path.join(RUTA_TABLERO, "cache_pensum.parquet")
RUTA_GRUPO_DOCENTE = os.path.join(RUTA_TABLERO, "cache_grupo_docente.parquet")

# Semáforo (ver skill de dataviz: verde/amarillo/rojo del status palette).
# El nombre se usa en la clave de cada tarjeta para colorearla por CSS.
COLORES_SEMAFORO = {
    "verde": "#0ca30c",
    "amarillo": "#fab219",
    "rojo": "#d03b3b",
    "gris": "#c3c2b7",
}

COLUMNAS_SUMA = ["Matriculas", "N_Notas", "Suma_Notas", "N_Aprobadas", "N_Retiro"]


# ==========================================================================
# 2. CRUCE DE PROGRAMAS ENTRE FUENTES
# ==========================================================================
# Desarrollo Curricular y Grupo Docente escriben el programa igual
# ("INGENIERÍA BIOMÉDICA"), y la columna "Pensum" del plan de estudios es
# ese mismo nombre más la versión ("INGENIERÍA BIOMÉDICA 4-0"). Basta con
# ignorar tildes, mayúsculas y espacios. Antes se quitaban también "Maestría
# en", "Tecnología en", "- Virtual"..., lo que mezclaba programas distintos
# (Ingeniería Biomédica con la Maestría en Ingeniería Biomédica).
_VERSION_PENSUM = re.compile(r"\s+(\d+-\d+)\s*$")


def clave_programa(nombre) -> str:
    if pd.isna(nombre):
        return ""
    texto = unicodedata.normalize("NFKD", str(nombre).upper()).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", texto).strip()


def _agregar_clave(df: pd.DataFrame, columna: str) -> pd.DataFrame:
    """Calcula la clave solo para los nombres distintos (unos cientos), no por fila."""
    mapa = {nombre: clave_programa(nombre) for nombre in df[columna].dropna().unique()}
    df["Programa_Clave"] = df[columna].map(mapa).fillna("")
    return df


# ==========================================================================
# 3. CARGA DE DATOS (cacheada)
# ==========================================================================
def asegurar_resumenes() -> str:
    """Regenera los resúmenes si cambiaron los datos o las reglas (tarda
    ~1 min, solo esa vez) y devuelve su versión, que forma parte de la clave
    del caché de las funciones de carga."""
    if not resumenes_actualizados():
        with st.spinner("Actualizando resúmenes de desempeño (≈1 min, solo cuando cambian los datos)..."):
            construir_resumenes()
    return version_resumenes()


def _leer_resumen(nombre: str) -> pd.DataFrame:
    return _agregar_clave(pd.read_parquet(os.path.join(RUTA_RESUMENES, nombre)), "Programa")


@st.cache_data(show_spinner=False)
def cargar_metricas(version: str) -> pd.DataFrame:
    """Sumas y conteos por programa, asignatura y periodo (ver resumenes.py)."""
    return _leer_resumen("metricas_periodo.parquet")


@st.cache_data(show_spinner=False)
def cargar_asignaturas_dc(version: str) -> pd.DataFrame:
    return _leer_resumen("asignaturas_dc.parquet")


@st.cache_data(show_spinner=False)
def cargar_grupos_programa(version: str) -> pd.DataFrame:
    return _leer_resumen("grupos_programa.parquet")


@st.cache_data(show_spinner="Cargando plan de estudios...")
def cargar_pensum() -> pd.DataFrame:
    columnas = [
        "Id_Pensum", "Pensum", "Nombre_Programa", "Codigo_Asignatura", "Nombre_Asignatura",
        "Nivel_Asignatura", "Creditos_Asignatura", "Propedeutica", "Pre_Correquisito",
        "Codigo_Asignatura_Pre_Correquisio", "Asignatura_Pre_Correquisio", "Codigo_Asignatura_Asociada",
    ]
    df = pd.read_parquet(RUTA_PENSUM, columns=columnas)
    # Algunos códigos traen espacios (" 580202001") y no cruzaban con Desarrollo Curricular.
    for columna in ["Codigo_Asignatura", "Codigo_Asignatura_Pre_Correquisio", "Codigo_Asignatura_Asociada"]:
        df[columna] = df[columna].astype("string").str.strip()
    df["Version"] = df["Pensum"].str.extract(_VERSION_PENSUM, expand=False)
    df["Programa_Clave"] = df["Pensum"].str.replace(_VERSION_PENSUM, "", regex=True).map(clave_programa)
    return df


@st.cache_data(show_spinner="Cargando docentes y horarios...")
def cargar_grupo_docente() -> pd.DataFrame:
    columnas = [
        "Año", "Semestre", "CodigoAsignatura", "DocumentoDocente", "ApellidosDocente",
        "NombreDocente", "CategoriaDocente", "TipoContratacionDocente", "Grupo", "Cupo",
        "Disponible", "Jornada", "SedeGrupo", "BloqueAula", "Dia", "H1", "M1", "H2", "M2",
    ]
    df = pd.read_parquet(RUTA_GRUPO_DOCENTE, columns=columnas)
    df["Grupo"] = df["Grupo"].astype(str).str.strip().str.replace(r"\.0$", "", regex=True)
    df["CodigoAsignatura"] = df["CodigoAsignatura"].astype("string").str.strip()
    return df


# ==========================================================================
# 4. MÉTRICAS POR ASIGNATURA
# ==========================================================================
def _calcular_tasas(df: pd.DataFrame) -> pd.DataFrame:
    """Promedio y tasas a partir de las sumas y conteos ya agregados. Se
    calculan aquí (y no en los resúmenes) para poder sumar varios periodos
    primero: promediar promedios de periodos daría el mismo peso a un
    semestre con 10 matrículas que a uno con 500."""
    notas = df["N_Notas"].where(df["N_Notas"] > 0)
    df["Promedio"] = df["Suma_Notas"] / notas
    df["Tasa_Aprobacion"] = df["N_Aprobadas"] / notas * 100
    df["Tasa_Desercion"] = df["N_Retiro"] / df["Matriculas"].where(df["Matriculas"] > 0) * 100
    return df


def versiones_pensum(df_pensum_programa: pd.DataFrame) -> pd.DataFrame:
    """Una fila por versión del pensum, de la más reciente (mayor Id_Pensum)
    a la más antigua. Si un mismo nombre corresponde a dos programas (ej.
    "Física" y "Física ANT"), la etiqueta lo aclara."""
    versiones = (
        df_pensum_programa[["Id_Pensum", "Version", "Nombre_Programa"]]
        .drop_duplicates("Id_Pensum")
        .sort_values("Id_Pensum", ascending=False)
        .reset_index(drop=True)
    )
    varios_programas = versiones["Nombre_Programa"].nunique() > 1
    versiones["Etiqueta"] = [
        f"{fila.Version}"
        + (f" · {fila.Nombre_Programa}" if varios_programas else "")
        + (" (más reciente)" if i == 0 else "")
        for i, fila in enumerate(versiones.itertuples())
    ]
    return versiones


def _malla_desde_pensum(df_pensum_version: pd.DataFrame) -> pd.DataFrame:
    """Una fila por asignatura de una versión del pensum. El Pensum trae una
    fila por cada combinación asignatura/pre-correquisito, así que se
    deduplica por Codigo_Asignatura."""
    return df_pensum_version.groupby("Codigo_Asignatura").agg(
        Asignatura=("Nombre_Asignatura", "first"),
        Nivel=("Nivel_Asignatura", lambda s: s.mode().iat[0] if not s.mode().empty else None),
        Creditos=("Creditos_Asignatura", "first"),
        Propedeutica=("Propedeutica", "max"),
    ).reset_index()


def calcular_metricas_por_asignatura(
    metricas_filtradas: pd.DataFrame, df_pensum_version: pd.DataFrame,
    asignaturas_dc_programa: pd.DataFrame,
) -> pd.DataFrame:
    """La lista de materias sale de la versión elegida del Pensum; el
    desempeño real se pega por Codigo_Asignatura. Solo si el programa no
    cruza con ningún Pensum se construye la lista desde lo que Desarrollo
    Curricular registró para ese programa, con el nivel más frecuente como
    estimado."""
    metricas = _calcular_tasas(
        metricas_filtradas.groupby("Codigo_Asignatura")[COLUMNAS_SUMA].sum().reset_index()
    )

    if not df_pensum_version.empty:
        resumen = _malla_desde_pensum(df_pensum_version).merge(metricas, on="Codigo_Asignatura", how="left")
        resumen["Nivel_Estimado"] = False
    else:
        nombres = asignaturas_dc_programa.drop_duplicates("Codigo_Asignatura")[
            ["Codigo_Asignatura", "Asignatura", "Nivel"]
        ]
        resumen = metricas.merge(nombres, on="Codigo_Asignatura", how="left")
        resumen["Asignatura"] = resumen["Asignatura"].fillna(resumen["Codigo_Asignatura"])
        resumen["Creditos"] = None
        resumen["Propedeutica"] = 0
        resumen["Nivel_Estimado"] = True

    resumen["Matriculas"] = resumen["Matriculas"].fillna(0).astype(int)
    resumen["Nivel"] = pd.to_numeric(resumen["Nivel"], errors="coerce")
    return resumen


def asignar_semaforo(resumen: pd.DataFrame, metrica: str) -> pd.DataFrame:
    """Semáforo relativo: divide las materias del programa/período filtrado
    en terciles según la métrica elegida. Con muy pocas materias (<6) no
    hay suficiente variación para tercilar de forma confiable: se muestra
    gris (neutro) en vez de un color engañoso."""
    resumen = resumen.copy()
    valores = resumen[metrica]

    if valores.notna().sum() < 6:
        resumen["Semaforo"] = "gris"
        return resumen

    try:
        terciles = pd.qcut(valores, 3, labels=["bajo", "medio", "alto"], duplicates="drop")
    except ValueError:
        resumen["Semaforo"] = "gris"
        return resumen

    if metrica == "Promedio":
        mapa = {"bajo": "rojo", "medio": "amarillo", "alto": "verde"}
    else:  # Tasa_Desercion: terciles altos son los peores
        mapa = {"bajo": "verde", "medio": "amarillo", "alto": "rojo"}

    resumen["Semaforo"] = terciles.map(mapa).astype(object)
    resumen.loc[valores.isna(), "Semaforo"] = "gris"
    return resumen


# ==========================================================================
# 5. DETALLE DE UNA ASIGNATURA (histórico, grupos, docentes, horarios)
# ==========================================================================
def _formatear_hora(hora, minuto) -> str:
    if pd.isna(hora) or pd.isna(minuto):
        return "?"
    return f"{int(hora):02d}:{int(minuto):02d}"


def _ordenar_periodos(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(
        _anio=pd.to_numeric(df["Anio"], errors="coerce"),
        _sem=pd.to_numeric(df["Semestre"], errors="coerce"),
    ).sort_values(["_anio", "_sem"]).drop(columns=["_anio", "_sem"])


def _tabla_grupos(grupos_programa: pd.DataFrame, horarios: pd.DataFrame) -> pd.DataFrame:
    """Una fila por grupo y docente: los grupos con estudiantes del programa
    (de grupos_programa) con su docente y horario (de Grupo Docente). Grupo
    Docente trae una fila por día de clase; aquí se unen en una sola."""
    horarios = horarios.copy()
    horarios["Docente"] = (
        horarios["NombreDocente"].fillna("").astype(str).str.strip() + " " +
        horarios["ApellidosDocente"].fillna("").astype(str).str.strip()
    ).str.strip().replace("", "Sin asignar")
    horarios["Horario"] = [
        f"{dia} {_formatear_hora(h1, m1)}-{_formatear_hora(h2, m2)}" if pd.notna(dia) else "Sin horario"
        for dia, h1, m1, h2, m2 in horarios[["Dia", "H1", "M1", "H2", "M2"]].itertuples(index=False)
    ]
    # Días en orden de la semana al unirlos ("LUNES ... · MIÉRCOLES ...")
    horarios["_orden_dia"] = horarios["Dia"].map(
        {dia: i for i, dia in enumerate(["LUNES", "MARTES", "MIÉRCOLES", "JUEVES", "VIERNES", "SÁBADO", "DOMINGO"])}
    )
    horarios = horarios.sort_values(["_orden_dia", "H1"])
    horarios["BloqueAula"] = horarios["BloqueAula"].astype("string").str.strip()
    por_docente = horarios.groupby(["Grupo", "Docente"], dropna=False).agg(
        Categoria=("CategoriaDocente", "first"),
        Contratacion=("TipoContratacionDocente", "first"),
        Horario=("Horario", lambda s: " · ".join(dict.fromkeys(s))),
        Aula=("BloqueAula", lambda s: " · ".join(dict.fromkeys(s.dropna()))),
        Jornada=("Jornada", "first"),
        Sede=("SedeGrupo", "first"),
        Cupo=("Cupo", "first"),
        Disponible=("Disponible", "first"),
    ).reset_index()

    tabla = grupos_programa.merge(por_docente, on="Grupo", how="left")
    tabla["Docente"] = tabla["Docente"].fillna("Sin información en Grupo Docente")
    tabla = tabla.assign(_num=pd.to_numeric(tabla["Grupo"], errors="coerce")).sort_values(["_num", "Grupo"])
    return tabla[[
        "Grupo", "Docente", "Horario", "Aula", "Jornada", "Sede", "Categoria", "Contratacion",
        "Cupo", "Disponible", "Estudiantes", "Aprobaron", "Reprobaron", "Cancelaron",
    ]].rename(columns={
        "Categoria": "Categoría docente", "Contratacion": "Contratación",
        "Estudiantes": "Estudiantes del programa",
    })


@st.dialog("Detalle de la asignatura", width="large")
def mostrar_detalle_asignatura(codigo: str, nombre: str, clave: str,
                                año: str, semestre: str, periodo_elegido: bool,
                                df_metricas: pd.DataFrame, df_grupos: pd.DataFrame,
                                df_grupo_docente: pd.DataFrame):
    st.subheader(nombre)
    st.caption(f"Código: {codigo}")

    # --- Histórico de desempeño (todos los períodos, no solo el filtrado) ---
    historico = df_metricas[
        (df_metricas["Codigo_Asignatura"] == codigo) & (df_metricas["Programa_Clave"] == clave)
    ]

    if not historico.empty:
        serie = historico.groupby(["Anio", "Semestre"])[COLUMNAS_SUMA].sum().reset_index()
        serie = _calcular_tasas(_ordenar_periodos(serie))
        serie["Periodo"] = serie["Anio"] + "-" + serie["Semestre"]

        col1, col2 = st.columns(2)
        with col1:
            fig1 = px.line(serie, x="Periodo", y="Promedio", markers=True, title="Promedio histórico")
            fig1.update_traces(line_color="#256abf")
            fig1.update_layout(yaxis_range=[0, 5], height=260, margin=dict(t=40, b=20))
            # Eje categórico: si no, plotly lee "2023-1" como fecha.
            fig1.update_xaxes(type="category")
            st.plotly_chart(fig1, width="stretch")
        with col2:
            fig2 = px.line(serie, x="Periodo", y="Tasa_Desercion", markers=True, title="Deserción histórica (%)",
                           labels={"Tasa_Desercion": "Deserción (%)"})
            fig2.update_traces(line_color="#d03b3b")
            fig2.update_layout(height=260, margin=dict(t=40, b=20))
            fig2.update_xaxes(type="category")
            st.plotly_chart(fig2, width="stretch")
    else:
        st.info("No hay historial de desempeño para esta asignatura en este programa.")

    st.divider()

    # --- Grupos con estudiantes del programa en el período ---
    st.markdown(f"**Grupos con estudiantes del programa — {año}-{semestre}**")
    if not periodo_elegido:
        st.caption(
            "Se muestra el último periodo con registros. Para ver otro, elige año y "
            "semestre en los filtros."
        )

    grupos_programa = (
        df_grupos[
            (df_grupos["Codigo_Asignatura"] == codigo)
            & (df_grupos["Programa_Clave"] == clave)
            & (df_grupos["Anio"] == año)
            & (df_grupos["Semestre"] == semestre)
        ]
        .groupby("Grupo")[["Estudiantes", "Aprobaron", "Reprobaron", "Cancelaron"]].sum()
        .reset_index()
    )
    if grupos_programa.empty:
        st.info("Ningún estudiante del programa cursó esta asignatura en el período seleccionado.")
        return

    # Por código y grupo, sin filtrar por programa: las materias de servicio
    # las programa la facultad que las dicta (ver SQL_GRUPOS en resumenes.py).
    horarios = df_grupo_docente[
        (df_grupo_docente["CodigoAsignatura"] == codigo)
        & (df_grupo_docente["Año"] == año)
        & (df_grupo_docente["Semestre"] == semestre)
        & (df_grupo_docente["Grupo"].isin(grupos_programa["Grupo"]))
    ]

    st.dataframe(_tabla_grupos(grupos_programa, horarios), width="stretch", hide_index=True)
    st.caption(
        "Estudiantes, aprobados, reprobados y cancelados cuentan solo a los estudiantes de "
        "este programa en cada grupo (cada uno una vez). Cupo y disponibles son del grupo completo."
    )


# ==========================================================================
# 6. ESTILO (vista compacta para que la malla quepa en una pantalla)
# ==========================================================================
# Cada materia es un botón nativo de Streamlit dentro de un contenedor con
# clave "tarjeta-<color>-...". Streamlit agrega la clase "st-key-<clave>" al
# contenedor, así que el color del semáforo se aplica por CSS sin HTML
# propio y el botón sigue siendo clicable y accesible por teclado.
# La malla va dentro de un contenedor "malla" cuyas columnas se fuerzan a
# quedar en una sola fila: en pantallas de portátil con escala de Windows
# al 125-150 %, Streamlit apilaba los niveles uno debajo del otro.
_CSS = """
<style>
[data-testid="stMainBlockContainer"] { padding-top: 1.25rem; padding-bottom: 1rem; }
/* La barra superior de Streamlit solo tiene botones a la derecha: se hace
   transparente y sin clics para que no tape las etiquetas de los filtros. */
[data-testid="stHeader"] { background: transparent; pointer-events: none; }
[data-testid="stToolbar"] { pointer-events: auto; }
[data-testid="stMetricValue"] { font-size: 1.3rem; }
[data-testid="stMetricLabel"] p { font-size: 0.75rem; }
.st-key-malla [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 0.35rem; }
.st-key-malla [data-testid="stColumn"] { min-width: 0 !important; flex: 1 1 0 !important; width: auto !important; }
.st-key-malla [data-testid="stVerticalBlock"] { gap: 0.3rem; }
.st-key-malla [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
.st-key-malla [data-testid="stMarkdownContainer"] p { font-size: 0.78rem; margin: 0; line-height: 1.6; white-space: nowrap; }
[class*="st-key-tarjeta-"] button {
    min-height: 0;
    padding: 0.25rem 0.4rem;
    border-left-width: 5px;
    border-radius: 5px;
    justify-content: flex-start;
    align-items: flex-start;
}
[class*="st-key-tarjeta-"] button > div { width: 100%; justify-content: flex-start; }
/* Prefijo .st-key-malla: más específico que la regla de los encabezados de nivel */
.st-key-malla [class*="st-key-tarjeta-"] button p {
    width: 100%;
    text-align: left;
    font-size: 0.7rem;
    line-height: 1.2;
    white-space: normal;
    overflow-wrap: break-word;
    /* Primera línea: métrica; luego hasta 3 líneas del nombre (completo en el tooltip) */
    display: -webkit-box;
    -webkit-line-clamp: 4;
    -webkit-box-orient: vertical;
    overflow: hidden;
}
""" + "".join(
    f"""
[class*="st-key-tarjeta-{nombre}"] button {{
    border-left-color: {color};
    background: color-mix(in srgb, {color} 12%, transparent);
}}
[class*="st-key-tarjeta-{nombre}"] button:hover {{
    background: color-mix(in srgb, {color} 22%, transparent);
    border-color: {color};
}}"""
    for nombre, color in COLORES_SEMAFORO.items()
) + "\n</style>"


_ROMANOS = {"I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"}


def nombre_corto(nombre: str) -> str:
    """'INTRODUCCIÓN A LA FORMACIÓN PROFESIONAL' -> 'Introducción a la
    formación profesional'. En minúscula los nombres ocupan bastante menos
    ancho, y en la malla (hasta 10 niveles en una pantalla de portátil)
    eso evita partir las palabras por la mitad. Se respetan los números
    romanos (Inglés III) y las siglas con punto (S.I.)."""
    palabras = []
    for i, palabra in enumerate(str(nombre).split()):
        if palabra.upper() in _ROMANOS or "." in palabra:
            palabras.append(palabra.upper())
        else:
            palabras.append(palabra.capitalize() if i == 0 else palabra.lower())
    return " ".join(palabras)


def _texto_metrica(valor, metrica: str) -> str:
    if pd.isna(valor):
        return "s/d"
    return f"{valor:.2f}" if metrica == "Promedio" else f"{valor:.0f}%"


def _ayuda_tarjeta(fila) -> str:
    partes = [
        f"**{fila['Asignatura']}** ({fila['Codigo_Asignatura']})",
        f"Promedio: {_texto_metrica(fila['Promedio'], 'Promedio')}",
        f"Aprobación: {_texto_metrica(fila['Tasa_Aprobacion'], 'Tasa')}",
        f"Deserción: {_texto_metrica(fila['Tasa_Desercion'], 'Tasa')}",
        f"Matrículas: {fila['Matriculas']:,}",
    ]
    if pd.notna(fila.get("Creditos")):
        partes.append(f"Créditos: {int(fila['Creditos'])}")
    if fila.get("Propedeutica") == 1:
        partes.append("Propedéutica")
    if fila["Nivel_Estimado"]:
        partes.append("Nivel estimado (programa sin Pensum)")
    return "  \n".join(partes)


# ==========================================================================
# 7. VISTA: DESEMPEÑO (malla con semáforo)
# ==========================================================================
def mostrar_desempeno(clave: str, df_pensum_version: pd.DataFrame, columnas_filtro: list):
    col_año, col_semestre, col_prioridad = columnas_filtro
    metricas_programa = df_metricas[df_metricas["Programa_Clave"] == clave]

    with col_año:
        años_disponibles = ["Todos"] + sorted(metricas_programa["Anio"].dropna().unique(), reverse=True)
        año_seleccionado = st.selectbox("Año", años_disponibles)

    if año_seleccionado != "Todos":
        metricas_periodo_base = metricas_programa[metricas_programa["Anio"] == año_seleccionado]
    else:
        metricas_periodo_base = metricas_programa

    with col_semestre:
        semestres_disponibles = ["Todos"] + sorted(metricas_periodo_base["Semestre"].dropna().unique())
        semestre_seleccionado = st.selectbox("Semestre", semestres_disponibles)

    with col_prioridad:
        metrica_prioridad = st.radio(
            "Rojo = peor tercio según", options=["Promedio", "Tasa_Desercion"], horizontal=True,
            format_func=lambda m: "Promedio" if m == "Promedio" else "Deserción",
            help="Semáforo relativo dentro del programa y período: 🔴 peor tercio, 🟡 tercio medio, "
                 "🟢 mejor tercio, ⚪ muestra insuficiente para comparar.",
        )

    metricas_filtradas = metricas_periodo_base
    if semestre_seleccionado != "Todos":
        metricas_filtradas = metricas_filtradas[metricas_filtradas["Semestre"] == semestre_seleccionado]

    if metricas_filtradas.empty:
        st.warning("No hay registros de Desarrollo Curricular para este programa/período.")
        return

    resumen = calcular_metricas_por_asignatura(
        metricas_filtradas, df_pensum_version,
        df_asignaturas_dc[df_asignaturas_dc["Programa_Clave"] == clave],
    )
    resumen = asignar_semaforo(resumen, metrica_prioridad)

    # Periodo del detalle: el elegido, o el último con registros si es "Todos".
    periodo_elegido = año_seleccionado != "Todos" and semestre_seleccionado != "Todos"
    periodos = _ordenar_periodos(metricas_filtradas[["Anio", "Semestre"]].drop_duplicates())
    año_detalle, semestre_detalle = periodos.iloc[-1]["Anio"], periodos.iloc[-1]["Semestre"]

    # --- Título e indicadores en una sola fila ---
    col_titulo, col1, col2, col3, col4 = st.columns([3, 1, 1, 1, 1.3], vertical_alignment="center")
    col_titulo.markdown("#### 🚦 Tablero Jefe de Programa")
    col1.metric("Materias", len(resumen))
    col2.metric("Promedio general", f"{resumen['Promedio'].mean():.2f}" if resumen["Promedio"].notna().any() else "—",
                help="Promedio de los promedios de cada materia (todas pesan igual).")
    col3.metric("Deserción prom.", f"{resumen['Tasa_Desercion'].mean():.1f}%",
                help="Promedio de la deserción de cada materia (todas pesan igual).")
    col4.metric("Matrículas", f"{int(resumen['Matriculas'].sum()):,}",
                help="Cada estudiante cuenta una vez por grupo.")

    st.caption(
        "Cada tarjeta: **métrica** · matrículas. Pasa el cursor para ver todas sus cifras; "
        "haz clic para ver el histórico, los grupos y los docentes."
        + ("  \n~ = nivel estimado (el programa no tiene pensum)." if resumen["Nivel_Estimado"].any() else "")
    )

    # --- Malla por nivel ---
    resumen_con_nivel = resumen[resumen["Nivel"].notna()]
    resumen_sin_nivel = resumen[resumen["Nivel"].isna()]
    niveles = sorted(resumen_con_nivel["Nivel"].unique())

    if niveles:
        with st.container(key="malla"):
            for columna, nivel in zip(st.columns(len(niveles)), niveles):
                with columna:
                    materias_nivel = resumen_con_nivel[resumen_con_nivel["Nivel"] == nivel].sort_values("Asignatura")
                    propedeutico = (materias_nivel["Propedeutica"] == 1).mean() >= 0.5
                    st.markdown(f"**Nivel {int(nivel)}**{' · proped.' if propedeutico else ''} · {len(materias_nivel)}")
                    for fila in materias_nivel.to_dict("records"):
                        prefijo = "~ " if fila["Nivel_Estimado"] else ""
                        etiqueta = (
                            f"**{_texto_metrica(fila[metrica_prioridad], metrica_prioridad)}**"
                            f" · {fila['Matriculas']:,}  \n{prefijo}{nombre_corto(fila['Asignatura'])}"
                        )
                        codigo = fila["Codigo_Asignatura"]
                        with st.container(key=f"tarjeta-{fila['Semaforo']}-{codigo}-{int(nivel)}"):
                            if st.button(etiqueta, key=f"btn_{codigo}_{int(nivel)}",
                                         help=_ayuda_tarjeta(fila), width="stretch"):
                                mostrar_detalle_asignatura(
                                    codigo, fila["Asignatura"], clave, año_detalle, semestre_detalle,
                                    periodo_elegido, df_metricas, df_grupos, df_grupo_docente,
                                )
    else:
        st.info("No hay materias con nivel identificado para mostrar en la malla.")

    if not resumen_sin_nivel.empty:
        with st.expander(f"Materias sin nivel identificado ({len(resumen_sin_nivel)})"):
            st.dataframe(
                resumen_sin_nivel[["Codigo_Asignatura", "Asignatura", "Promedio", "Tasa_Desercion", "Matriculas"]],
                width="stretch", hide_index=True,
            )


# ==========================================================================
# 8. VISTA: PROGRAMACIÓN ACADÉMICA DEL PERÍODO SIGUIENTE
# ==========================================================================
@st.cache_data(show_spinner="Calculando cuántos estudiantes llegan a cada asignatura...")
def calcular_demanda(version: str, clave: str, anio_base: str, semestre_base: str) -> tuple:
    """Ver programacion.estimar_demanda. `version` (de los resúmenes) solo
    forma parte de la clave del caché."""
    programas = df_metricas.loc[df_metricas["Programa_Clave"] == clave, "Programa"].unique().tolist()
    historial = pg.leer_historial(os.path.join(RUTA_RESUMENES, "historial.parquet"), programas)
    return pg.estimar_demanda(historial, df_pensum[df_pensum["Programa_Clave"] == clave],
                              anio_base, semestre_base)


def _materias_todas_las_versiones(df_pensum_programa: pd.DataFrame, id_pensum) -> pd.DataFrame:
    """Una fila por asignatura de cualquier versión del pensum del programa.
    El nombre, nivel y prerrequisitos salen de la versión elegida si la
    asignatura está en ella; si no, de la versión más reciente que la tenga
    (los estudiantes de versiones anteriores también hay que programarlos)."""
    df = df_pensum_programa.assign(_elegida=df_pensum_programa["Id_Pensum"] == id_pensum)
    df = df.sort_values(["_elegida", "Id_Pensum"], ascending=False)
    origen = df.drop_duplicates("Codigo_Asignatura")[["Codigo_Asignatura", "Id_Pensum", "Version"]]

    filas = df.merge(origen[["Codigo_Asignatura", "Id_Pensum"]], on=["Codigo_Asignatura", "Id_Pensum"])
    prerrequisitos = (
        filas[filas["Pre_Correquisito"] == "Prerrequisito"]
        .dropna(subset=["Asignatura_Pre_Correquisio"])
        .groupby("Codigo_Asignatura")["Asignatura_Pre_Correquisio"]
        .agg(lambda s: ", ".join(nombre_corto(n) for n in dict.fromkeys(s)))
        .rename("Prerrequisitos")
    )
    materias = filas.groupby("Codigo_Asignatura").agg(
        Asignatura=("Nombre_Asignatura", "first"),
        Nivel=("Nivel_Asignatura", "first"),
    ).join(prerrequisitos).reset_index()
    return materias.merge(origen, on="Codigo_Asignatura")


def _grupos_base(clave: str, anio: str, semestre: str) -> pd.Series:
    """Grupos que tuvieron estudiantes del programa, por asignatura, en un período."""
    return df_grupos[
        (df_grupos["Programa_Clave"] == clave) & (df_grupos["Anio"] == anio)
        & (df_grupos["Semestre"] == semestre)
    ].groupby("Codigo_Asignatura")["Grupo"].nunique().rename("Grupos_Base")


def _cupo_historico(anio: str, semestre: str) -> pd.Series:
    """Cupo típico (mediana) de los grupos de cada asignatura en un período."""
    grupos = df_grupo_docente[
        (df_grupo_docente["Año"] == anio) & (df_grupo_docente["Semestre"] == semestre)
        & (df_grupo_docente["Cupo"] > 0)
    ].drop_duplicates(["CodigoAsignatura", "Grupo"])
    return grupos.groupby("CodigoAsignatura")["Cupo"].median().rename("Cupo_Historico")


def _excel(plan: pd.DataFrame, titulo: str) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as escritor:
        plan.to_excel(escritor, index=False, sheet_name="Programación", startrow=2)
        hoja = escritor.sheets["Programación"]
        hoja["A1"] = titulo
        for columna in hoja.columns:
            ancho = max(len(str(celda.value or "")) for celda in columna[2:])
            hoja.column_dimensions[columna[0].column_letter].width = min(max(ancho + 2, 8), 60)
    return buffer.getvalue()


def _texto_entero(valores) -> list:
    """Enteros como texto y "—" donde no aplica (asignaturas sin
    prerrequisitos); st.dataframe mostraría "None"."""
    return [str(int(v)) if pd.notna(v) else "—" for v in valores]


def mostrar_programacion(clave: str, df_pensum_programa: pd.DataFrame, id_pensum, columnas_filtro: list):
    col_base, col_cupo, col_opciones = columnas_filtro

    if df_pensum_programa.empty:
        st.info("Este programa no tiene plan de estudios (Pensum), así que no se conocen los "
                "prerrequisitos de sus asignaturas y no se puede estimar la programación.")
        return

    periodos = _ordenar_periodos(
        df_metricas.loc[df_metricas["Programa_Clave"] == clave, ["Anio", "Semestre"]].drop_duplicates()
    )
    opciones_base = [f"{a}-{s}" for a, s in periodos.itertuples(index=False)][::-1]
    with col_base:
        base = st.selectbox(
            "Base", opciones_base,
            help="Semestre cuyos matriculados se usan para estimar el siguiente. Por defecto, "
                 "el último con datos.",
        )
    anio_base, semestre_base = base.split("-")
    anio_obj, semestre_obj = pg.periodo_siguiente(anio_base, semestre_base)

    with col_cupo:
        cupo_general = st.number_input("Cupo", min_value=5, max_value=200, value=40, step=5,
                                       help="Cupo por grupo para las materias sin cupo histórico "
                                            "(o para todas, si se apaga «Cupo histórico»).")
    with col_opciones:
        ajustada = st.toggle(
            "Estimación ajustada", value=True,
            help="Encendido: cada estudiante que llega pesa según la tasa histórica de aprobación de "
                 "los prerrequisitos que cursa, y se suman quienes repiten la asignatura y los "
                 "estudiantes nuevos en el programa (p. ej. los que vienen de las tecnologías). "
                 "Apagado: se supone que todos aprueban todo. Contrastada con semestres anteriores, "
                 "la ajustada se acerca bastante más a lo que ocurrió.",
        )
        usar_cupo_historico = st.toggle(
            "Cupo histórico", value=True,
            help=f"Usa la mediana del cupo de los grupos de cada asignatura en {base}; "
                 "si no hubo grupos, el cupo indicado.",
        )

    demanda, activos = calcular_demanda(version, clave, anio_base, semestre_base)

    plan = (
        _materias_todas_las_versiones(df_pensum_programa, id_pensum)
        .merge(demanda, on="Codigo_Asignatura", how="left")
        .join(_grupos_base(clave, anio_base, semestre_base), on="Codigo_Asignatura")
        .join(_cupo_historico(anio_base, semestre_base), on="Codigo_Asignatura")
    )
    tiene_prerrequisito = plan["Llegan"].notna()
    for columna in ["Matriculados_Base", "Grupos_Base", "Repiten"]:
        plan[columna] = plan[columna].fillna(0).astype(int)

    if ajustada:
        plan["Demanda"] = (plan["Llegan_Ajustado"] + plan["Repiten"] + plan["Ingresan"]).astype(float)
    else:
        plan["Demanda"] = plan["Llegan"].astype(float)
    # Sin prerrequisitos en la versión vigente (primer nivel, entrada al ciclo
    # de ingeniería, electivas libres...): lo matriculado en el semestre base.
    plan.loc[~tiene_prerrequisito, "Demanda"] = plan.loc[~tiene_prerrequisito, "Matriculados_Base"]
    plan["Demanda"] = plan["Demanda"].fillna(0).round().astype(int)
    plan["Calculo"] = "Prerrequisitos"
    plan.loc[~tiene_prerrequisito, "Calculo"] = f"Sin prerrequisito: matriculados {base}"

    plan["Cupo"] = plan["Cupo_Historico"] if usar_cupo_historico else float("nan")
    plan["Cupo"] = plan["Cupo"].fillna(cupo_general).round().astype(int)
    plan["Grupos"] = [pg.grupos_sugeridos(d, c) for d, c in zip(plan["Demanda"], plan["Cupo"])]

    # Las asignaturas de versiones anteriores solo se listan si alguien las necesita.
    plan = plan[(plan["Id_Pensum"] == id_pensum) | (plan["Demanda"] > 0)]
    plan = plan.sort_values(["Nivel", "Asignatura"])
    plan["Asignatura"] = plan["Asignatura"].map(nombre_corto)
    plan["Version"] = plan["Version"].where(plan["Id_Pensum"] != id_pensum, "elegida")
    plan["Prerrequisitos"] = plan["Prerrequisitos"].fillna("—")
    for columna in ["Llegan", "Llegan_Ajustado", "Pendientes", "Ingresan"]:
        plan[columna] = _texto_entero(plan[columna])
    # Sin prerrequisitos la demanda ya incluye a los repitentes (matriculados del semestre base).
    plan["Repiten"] = plan["Repiten"].astype(str).where(tiene_prerrequisito.loc[plan.index], "—")

    # --- Título e indicadores ---
    col_titulo, col1, col2, col3 = st.columns([3, 1.2, 1.2, 1.2], vertical_alignment="center")
    col_titulo.markdown(f"#### 🗓️ Programación académica {anio_obj}-{semestre_obj}")
    col1.metric("Estudiantes activos", f"{activos:,}",
                help=f"Estudiantes del programa matriculados en {base} que no cancelaron todo.")
    col2.metric("Materias a programar", int((plan["Grupos"] > 0).sum()))
    col3.metric("Grupos sugeridos", f"{int(plan['Grupos'].sum()):,}")

    if ajustada:
        st.caption(
            f"**Demanda** = estudiantes que llegan (ponderados por la probabilidad de aprobar los "
            f"prerrequisitos que cursan en {base}) + quienes repiten + estudiantes nuevos en el programa. "
            f"Sin prerrequisitos: matriculados en {base}. Contrastada con semestres anteriores, el error "
            "típico por asignatura es de 15-40 %; es una guía para decidir, no una cifra exacta."
        )
        columnas_estimacion = {
            "Llegan_Ajustado": "Llegan", "Repiten": "Repiten", "Ingresan": "Ingresan",
        }
    else:
        st.caption(
            f"Supuesto: todos los estudiantes activos aprueban lo que cursaron en {base}. **Llegan** = "
            "quienes con eso completan los prerrequisitos y aún no han visto la asignatura. "
            "Este supuesto suele sobreestimar la demanda (no todos aprueban ni continúan)."
        )
        columnas_estimacion = {"Llegan": "Llegan", "Pendientes": "Pendientes"}

    # Lo que decide el jefe (demanda, cupo, grupos) va primero; el contexto después.
    columnas = {
        "Nivel": "Nivel", "Asignatura": "Asignatura", **columnas_estimacion,
        "Demanda": "Demanda", "Cupo": "Cupo", "Grupos": "Grupos sugeridos",
        "Matriculados_Base": f"Matr. {base}", "Grupos_Base": f"Grupos {base}",
        "Prerrequisitos": "Prerrequisitos", "Calculo": "Cálculo",
        "Codigo_Asignatura": "Código", "Version": "Versión pensum",
    }
    tabla = plan[list(columnas)].rename(columns=columnas)
    ayudas = {
        "Llegan": "Completan los prerrequisitos gracias al semestre base"
                  + (" (ponderado por la probabilidad de aprobarlos)." if ajustada else "."),
        "Repiten": "Cursan la asignatura en el semestre base y, según su tasa histórica de "
                   "aprobación, no la aprobarán.",
        "Ingresan": "Estudiantes nuevos en el programa que la cursaron en el semestre base "
                    "(en las ingenierías, sobre todo quienes vienen de las tecnologías).",
        "Pendientes": "Ya cumplían los prerrequisitos antes del semestre base y no la han visto.",
    }
    st.dataframe(
        tabla, hide_index=True, width="stretch", height=380,
        column_config={
            **{nombre: st.column_config.TextColumn(help=ayudas[nombre]) for nombre in columnas_estimacion.values()},
            "Grupos sugeridos": st.column_config.NumberColumn(help="Demanda ÷ cupo, redondeado hacia arriba."),
            "Asignatura": st.column_config.TextColumn(pinned=True),
            f"Grupos {base}": st.column_config.NumberColumn(
                help="Grupos que tuvieron al menos un estudiante del programa. En materias de servicio "
                     "los grupos se comparten con otros programas, así que suelen ser más que los sugeridos."),
            "Prerrequisitos": st.column_config.TextColumn(width="medium"),
        },
    )
    st.download_button(
        "⬇️ Descargar programación (Excel)",
        data=_excel(tabla, f"Programación académica {anio_obj}-{semestre_obj} — {nombres_programa[clave]} "
                           f"(base {base}, estimación {'ajustada' if ajustada else 'todos aprueban'})"),
        file_name=f"programacion_{clave.replace(' ', '_').lower()}_{anio_obj}-{semestre_obj}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# ==========================================================================
# 9. INTERFAZ
# ==========================================================================
st.markdown(_CSS, unsafe_allow_html=True)

try:
    version = asegurar_resumenes()
    df_metricas = cargar_metricas(version)
    df_asignaturas_dc = cargar_asignaturas_dc(version)
    df_grupos = cargar_grupos_programa(version)
    df_pensum = cargar_pensum()
    df_grupo_docente = cargar_grupo_docente()
except FileNotFoundError as error:
    st.error(f"⚠️ No se encontró un archivo necesario: {error}")
    st.stop()

# Nombre a mostrar por programa: el más usado entre sus variantes de escritura.
nombres_programa = (
    df_metricas.groupby(["Programa_Clave", "Programa"])["Matriculas"].sum()
    .reset_index().sort_values("Matriculas", ascending=False)
    .drop_duplicates("Programa_Clave").set_index("Programa_Clave")["Programa"]
)

VISTAS = {"desempeno": "Desempeño", "programacion": "Programación"}

# --- Filtros (arriba, en una fila, para dejar todo el ancho al contenido) ---
col_vista, col_programa, col_pensum, *columnas_filtro = st.columns([1.3, 2.4, 1.6, 1.15, 0.9, 2.2])

with col_vista:
    vista = st.radio("Vista", list(VISTAS), format_func=VISTAS.get, key="vista")

with col_programa:
    clave = st.selectbox(
        "Programa", sorted(nombres_programa.index, key=lambda c: nombres_programa[c]),
        format_func=lambda c: nombres_programa[c],
    )

df_pensum_programa = df_pensum[df_pensum["Programa_Clave"] == clave]
id_pensum = None
with col_pensum:
    if df_pensum_programa.empty:
        st.selectbox("Versión del pensum", ["Sin pensum"], disabled=True,
                     help="El programa no tiene plan de estudios: el nivel de cada materia "
                          "se estima con el historial de Desarrollo Curricular.")
    else:
        versiones = versiones_pensum(df_pensum_programa)
        id_pensum = st.selectbox(
            "Versión del pensum", versiones["Id_Pensum"].tolist(),
            format_func=lambda i: versiones.set_index("Id_Pensum").at[i, "Etiqueta"],
            key=f"pensum_{clave}",
            help="Las materias que se muestran salen de esta versión del plan de estudios.",
        )
df_pensum_version = df_pensum_programa[df_pensum_programa["Id_Pensum"] == id_pensum]

if vista == "desempeno":
    mostrar_desempeno(clave, df_pensum_version, columnas_filtro)
else:
    mostrar_programacion(clave, df_pensum_programa, id_pensum, columnas_filtro)
