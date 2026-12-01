"""
Tablero de Decisión para Jefes de Programa - ITM
==================================================
Filtra por programa (y opcionalmente año/semestre), muestra todas las
materias del programa en una cuadrícula por nivel con semáforo (según si
lo más importante es el promedio o la deserción) y permite hacer clic en
una materia para ver docentes y horarios.

Fuentes:
- comun.desarrollo_curricular  (desempeño real por matrícula, con las mismas
                                reglas de limpieza que el Tablero Principal)
- cache_pensum.parquet         (plan de estudios oficial)
- cache_grupo_docente.parquet  (docentes y horarios por grupo)
"""
import os
import re
import sys
import unicodedata

import pandas as pd
import plotly.express as px
import streamlit as st

# Streamlit solo agrega al path la carpeta de este script; la raíz del
# proyecto se agrega para poder importar el módulo compartido "comun".
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comun.desarrollo_curricular import ESTADOS_RETIRO, cargar_datos  # noqa: E402

# ==========================================================================
# 1. CONFIGURACIÓN Y RUTAS
# ==========================================================================
st.set_page_config(
    page_title="Tablero Jefe de Programa - ITM",
    page_icon="🚦",
    layout="wide",
    initial_sidebar_state="expanded",
)

RUTA_TABLERO = os.path.dirname(os.path.abspath(__file__))

RUTA_PENSUM = os.path.join(RUTA_TABLERO, "cache_pensum.parquet")
RUTA_GRUPO_DOCENTE = os.path.join(RUTA_TABLERO, "cache_grupo_docente.parquet")

# Clasificación del resultado de UNA matrícula (columna "Resultado"), para
# contar aprobados/reprobados/cancelados por docente. Es más preciso que
# Categoria_Retencion para esto porque ese campo resume la situación del
# estudiante en todo el programa, no el resultado de esta materia puntual.
RESULTADOS_APROBADO = {"Aprobó", "Habilitó y Aprobó"}
RESULTADOS_REPROBADO = {"Reprobó", "Reprobó Inasistencia", "Habilitó y Reprobó"}
RESULTADOS_CANCELADO = {"Canceló"}

# Semáforo (ver skill de dataviz: verde/amarillo/rojo del status palette)
COLOR_VERDE = "#0ca30c"
COLOR_AMARILLO = "#fab219"
COLOR_ROJO = "#d03b3b"
COLOR_GRIS = "#c3c2b7"


# ==========================================================================
# 2. NORMALIZACIÓN DE NOMBRES DE PROGRAMA (para cruzar las 3 fuentes)
# ==========================================================================
_PREFIJOS_PROGRAMA = re.compile(
    r"^(TECNOLOGIA EN |TECNOLOGIA |INGENIERIA EN |ESPECIALIZACION TECNOLOGICA EN |"
    r"ESPECIALIZACION EN |ESPECIALIZACION |MAESTRIA EN |MAESTRIA |DOCTORADO EN )"
)
_SUFIJOS_PROGRAMA = re.compile(
    r"\s*-\s*(VIRTUAL|PRESENCIAL|DUAL VIRTUAL|CICLO COMPLEMENTARIO)\s*$"
)


def normalizar_programa(nombre) -> str:
    """Uppercase, sin tildes, sin el prefijo del nivel de formación ('Tecnología
    en', 'Ingeniería en', ...) ni el sufijo de modalidad ('- Virtual'), para
    poder cruzar el mismo programa entre Desarrollo Curricular, Pensum y
    Grupo Docente aunque cada fuente lo escriba distinto."""
    if pd.isna(nombre):
        return ""
    texto = str(nombre).upper().strip()
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    texto = _SUFIJOS_PROGRAMA.sub("", texto)
    texto = _PREFIJOS_PROGRAMA.sub("", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto


# ==========================================================================
# 3. CARGA DE DATOS (cacheada)
# ==========================================================================
def cargar_desarrollo() -> pd.DataFrame:
    # Sin @st.cache_data propio: cargar_datos ya está cacheado y se invalida
    # cuando cambian las reglas de preparación; un segundo caché encima
    # seguiría devolviendo datos viejos en ese caso.
    columnas = [
        "Año", "Semestre", "Programa", "Facultad_Grupo", "Asignatura",
        "Codigo_Asignatura", "Nivel", "Definitiva", "Categoria_Retencion",
        "Resultado", "Documento", "Documento_Docente",
    ]
    df = cargar_datos(columnas)
    # "Programa" es categórica: .map normaliza solo los nombres distintos
    # (unos cientos) en vez de los millones de filas.
    df["Programa_Norm"] = df["Programa"].map(normalizar_programa).astype(str)
    return df


@st.cache_data(show_spinner="Cargando plan de estudios...")
def cargar_pensum() -> pd.DataFrame:
    columnas = [
        "Nombre_Programa", "Codigo_Asignatura", "Nombre_Asignatura",
        "Nivel_Asignatura", "Creditos_Asignatura", "Habilitable",
        "Codigo_Asignatura_Pre_Correquisio", "Asignatura_Pre_Correquisio",
    ]
    df = pd.read_parquet(RUTA_PENSUM, columns=columnas)
    df["Programa_Norm"] = df["Nombre_Programa"].apply(normalizar_programa)
    return df


@st.cache_data(show_spinner="Cargando docentes y horarios...")
def cargar_grupo_docente() -> pd.DataFrame:
    columnas = [
        "Año", "Semestre", "Programa", "CodigoAsignatura", "Asignatura",
        "DocumentoDocente", "ApellidosDocente", "NombreDocente", "CategoriaDocente",
        "TipoContratacionDocente", "Grupo", "Cupo", "Disponible", "Jornada",
        "SedeGrupo", "BloqueAula", "Dia", "H1", "M1", "H2", "M2",
    ]
    df = pd.read_parquet(RUTA_GRUPO_DOCENTE, columns=columnas)
    df["Programa_Norm"] = df["Programa"].apply(normalizar_programa)
    return df


# ==========================================================================
# 4. MÉTRICAS POR ASIGNATURA
# ==========================================================================
def _malla_desde_pensum(df_pensum_programa: pd.DataFrame) -> pd.DataFrame:
    """Una fila por asignatura del plan de estudios oficial. El Pensum trae
    una fila por cada combinación asignatura/pre-correquisito (la misma
    materia se repite varias veces con distintos requisitos asociados), así
    que se deduplica por Codigo_Asignatura quedándonos con su nivel y nombre
    oficiales."""
    return df_pensum_programa.groupby("Codigo_Asignatura", observed=True).agg(
        Asignatura=("Nombre_Asignatura", "first"),
        Nivel=("Nivel_Asignatura", lambda s: s.mode().iat[0] if not s.mode().empty else None),
        Creditos=("Creditos_Asignatura", "first"),
    ).reset_index()


def _metricas_desempeño(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    """Desempeño real por Codigo_Asignatura (sin nombre ni nivel: esos se
    toman del Pensum cuando existe, para no mezclar el nombre 'oficial' de
    la materia con el texto tal como quedó registrado en cada matrícula)."""
    return df_filtrado.groupby("Codigo_Asignatura", observed=True).agg(
        Promedio=("Definitiva", "mean"),
        Tasa_Aprobacion=("Definitiva", lambda s: (s.dropna() >= 3.0).mean() * 100 if s.notna().any() else None),
        Tasa_Desercion=("Categoria_Retencion", lambda s: s.isin(ESTADOS_RETIRO).mean() * 100),
        Matriculas=("Documento", "size"),
    ).reset_index()


def calcular_metricas_por_asignatura(df_filtrado: pd.DataFrame, df_pensum_programa: pd.DataFrame) -> pd.DataFrame:
    """La lista de materias sale SIEMPRE del Pensum (el plan de estudios
    oficial del programa) cuando existe cruce; el desempeño real se pega por
    Codigo_Asignatura. Antes la lista salía de Desarrollo Curricular, lo que
    mostraba electivas/transversales de otros programas y materias que no
    son del pensum de este. Solo si el programa no cruza con ningún Pensum
    (ver normalizar_programa) se cae al comportamiento anterior: construir
    la lista desde lo que Desarrollo Curricular registró para ese programa,
    con el nivel más frecuente como estimado."""
    metricas = _metricas_desempeño(df_filtrado)

    if not df_pensum_programa.empty:
        malla = _malla_desde_pensum(df_pensum_programa)
        resumen = malla.merge(metricas, on="Codigo_Asignatura", how="left")
        resumen["Matriculas"] = resumen["Matriculas"].fillna(0).astype(int)
        resumen["Nivel_Estimado"] = False
    else:
        nivel_dc = df_filtrado.groupby("Codigo_Asignatura", observed=True).agg(
            Asignatura=("Asignatura", lambda s: s.mode().iat[0] if not s.mode().empty else s.iloc[0]),
            Nivel=("Nivel", lambda s: s.mode().iat[0] if not s.mode().empty else None),
        ).reset_index()
        resumen = nivel_dc.merge(metricas, on="Codigo_Asignatura", how="left")
        resumen["Nivel_Estimado"] = True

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
        resumen["Semaforo"] = COLOR_GRIS
        return resumen

    try:
        terciles = pd.qcut(valores, 3, labels=["bajo", "medio", "alto"], duplicates="drop")
    except ValueError:
        resumen["Semaforo"] = COLOR_GRIS
        return resumen

    if metrica == "Promedio":
        mapa = {"bajo": COLOR_ROJO, "medio": COLOR_AMARILLO, "alto": COLOR_VERDE}
    else:  # Tasa_Desercion: terciles altos son los peores
        mapa = {"bajo": COLOR_VERDE, "medio": COLOR_AMARILLO, "alto": COLOR_ROJO}

    resumen["Semaforo"] = terciles.map(mapa).astype(object)
    resumen.loc[valores.isna(), "Semaforo"] = COLOR_GRIS
    return resumen


# ==========================================================================
# 5. DETALLE DE UNA ASIGNATURA (docentes, horarios, histórico)
# ==========================================================================
def _formatear_hora(hora, minuto) -> str:
    if pd.isna(hora) or pd.isna(minuto):
        return "?"
    return f"{int(hora):02d}:{int(minuto):02d}"


@st.dialog("Detalle de la asignatura", width="large")
def mostrar_detalle_asignatura(codigo: str, nombre: str, programa_norm: str,
                                año: str, semestre: str, df_desarrollo: pd.DataFrame,
                                df_grupo_docente: pd.DataFrame):
    st.subheader(nombre)
    st.caption(f"Código: {codigo}")

    # --- Histórico de desempeño (todos los períodos, no solo el filtrado) ---
    historico = df_desarrollo[
        (df_desarrollo["Codigo_Asignatura"] == codigo)
        & (df_desarrollo["Programa_Norm"] == programa_norm)
    ].copy()

    if not historico.empty:
        historico["Periodo"] = historico["Año"].astype(str) + "-" + historico["Semestre"].astype(str)
        serie = historico.groupby("Periodo", observed=True).agg(
            Promedio=("Definitiva", "mean"),
            Tasa_Desercion=("Categoria_Retencion", lambda s: s.isin(ESTADOS_RETIRO).mean() * 100),
            Matriculas=("Documento", "size"),
        ).reset_index()
        serie = serie.sort_values("Periodo")

        col1, col2 = st.columns(2)
        with col1:
            fig1 = px.line(serie, x="Periodo", y="Promedio", markers=True, title="Promedio histórico")
            fig1.update_traces(line_color="#256abf")
            fig1.update_layout(yaxis_range=[0, 5], height=280, margin=dict(t=40, b=20))
            st.plotly_chart(fig1, use_container_width=True)
        with col2:
            fig2 = px.line(serie, x="Periodo", y="Tasa_Desercion", markers=True, title="Deserción histórica (%)")
            fig2.update_traces(line_color="#d03b3b")
            fig2.update_layout(height=280, margin=dict(t=40, b=20))
            st.plotly_chart(fig2, use_container_width=True)
    else:
        st.info("No hay historial de desempeño para esta asignatura en este programa.")

    st.divider()

    # --- Docentes y horarios en el período filtrado ---
    st.markdown(f"**Docentes y horarios — {año}-{semestre}**")
    grupos = df_grupo_docente[
        (df_grupo_docente["CodigoAsignatura"] == codigo)
        & (df_grupo_docente["Programa_Norm"] == programa_norm)
        & (df_grupo_docente["Año"] == año)
        & (df_grupo_docente["Semestre"] == semestre)
    ].copy()

    if grupos.empty:
        st.info("No se encontraron grupos programados para esta asignatura en el período seleccionado.")
        return

    grupos["Docente"] = (
        grupos["NombreDocente"].fillna("").astype(str).str.strip() + " " +
        grupos["ApellidosDocente"].fillna("").astype(str).str.strip()
    ).str.strip().replace("", "Sin asignar")
    grupos["Horario"] = grupos.apply(
        lambda r: f"{r['Dia']} {_formatear_hora(r['H1'], r['M1'])}-{_formatear_hora(r['H2'], r['M2'])}"
        if pd.notna(r["Dia"]) else "Sin horario", axis=1
    )

    # --- Aprobados / reprobados / cancelados por docente, en este mismo
    # período y asignatura (suma de todos los grupos que haya dictado) ---
    registros_periodo = df_desarrollo[
        (df_desarrollo["Codigo_Asignatura"] == codigo)
        & (df_desarrollo["Programa_Norm"] == programa_norm)
        & (df_desarrollo["Año"] == año)
        & (df_desarrollo["Semestre"] == semestre)
    ]
    resultados_docente = registros_periodo.groupby("Documento_Docente", observed=True).agg(
        Aprobaron=("Resultado", lambda s: s.isin(RESULTADOS_APROBADO).sum()),
        Reprobaron=("Resultado", lambda s: s.isin(RESULTADOS_REPROBADO).sum()),
        Cancelaron=("Resultado", lambda s: s.isin(RESULTADOS_CANCELADO).sum()),
    ).reset_index().rename(columns={"Documento_Docente": "DocumentoDocente"})

    grupos["DocumentoDocente"] = grupos["DocumentoDocente"].astype(str).str.strip()
    grupos = grupos.merge(resultados_docente, on="DocumentoDocente", how="left")
    for columna in ["Aprobaron", "Reprobaron", "Cancelaron"]:
        grupos[columna] = grupos[columna].fillna(0).astype(int)

    tabla = grupos[[
        "Grupo", "Docente", "CategoriaDocente", "TipoContratacionDocente",
        "Horario", "BloqueAula", "Jornada", "SedeGrupo", "Cupo", "Disponible",
        "Aprobaron", "Reprobaron", "Cancelaron",
    ]].drop_duplicates().sort_values("Grupo")

    st.dataframe(tabla, use_container_width=True, hide_index=True)
    st.caption(
        "Aprobaron/Reprobaron/Cancelaron son el total del docente en esta "
        "asignatura y período, sumando todos sus grupos (no solo el de esa fila)."
    )


# ==========================================================================
# 6. INTERFAZ
# ==========================================================================
st.title("🚦 Tablero de Decisión — Jefe de Programa")
st.markdown(
    "Vista de todas las materias del programa, organizadas por nivel, con un "
    "semáforo relativo según la métrica que definas como prioridad."
)

try:
    df_desarrollo = cargar_desarrollo()
    df_pensum = cargar_pensum()
    df_grupo_docente = cargar_grupo_docente()
except FileNotFoundError as error:
    st.error(f"⚠️ No se encontró un archivo de caché necesario: {error}")
    st.stop()

# --- Sidebar: filtros ---
st.sidebar.header("Filtros")

programas_disponibles = sorted(df_desarrollo["Programa"].dropna().unique())
programa_seleccionado = st.sidebar.selectbox("Programa", programas_disponibles)
programa_norm = normalizar_programa(programa_seleccionado)

df_programa = df_desarrollo[df_desarrollo["Programa_Norm"] == programa_norm]

años_disponibles = ["Todos"] + sorted(df_programa["Año"].dropna().unique(), reverse=True)
año_seleccionado = st.sidebar.selectbox("Año", años_disponibles)

if año_seleccionado != "Todos":
    df_periodo_base = df_programa[df_programa["Año"] == año_seleccionado]
else:
    df_periodo_base = df_programa

semestres_disponibles = ["Todos"] + sorted(df_periodo_base["Semestre"].dropna().unique())
semestre_seleccionado = st.sidebar.selectbox("Semestre", semestres_disponibles)

metrica_prioridad = st.sidebar.radio(
    "¿Qué es más importante para priorizar?",
    options=["Promedio", "Tasa_Desercion"],
    format_func=lambda m: "Promedio (materias con promedio más bajo en rojo)" if m == "Promedio"
    else "Deserción (materias con mayor deserción en rojo)",
)

st.sidebar.divider()
st.sidebar.caption(
    "🔴 Peor tercio del programa · 🟡 Tercio medio · 🟢 Mejor tercio\n\n"
    "(comparación relativa dentro del programa y período filtrado; ⚪ = "
    "muestra insuficiente para comparar)"
)

# --- Filtrado final ---
df_filtrado = df_programa.copy()
if año_seleccionado != "Todos":
    df_filtrado = df_filtrado[df_filtrado["Año"] == año_seleccionado]
if semestre_seleccionado != "Todos":
    df_filtrado = df_filtrado[df_filtrado["Semestre"] == semestre_seleccionado]

if df_filtrado.empty:
    st.warning("No hay registros de Desarrollo Curricular para este programa/período.")
    st.stop()

df_pensum_programa = df_pensum[df_pensum["Programa_Norm"] == programa_norm]
if df_pensum_programa.empty:
    st.info(
        "ℹ️ Este programa no tiene un plan de estudios (Pensum) que coincida por nombre. "
        "El nivel de cada materia se estima a partir del historial de Desarrollo Curricular."
    )

resumen = calcular_metricas_por_asignatura(df_filtrado, df_pensum_programa)
resumen = asignar_semaforo(resumen, metrica_prioridad)

# --- KPIs superiores ---
col1, col2, col3, col4 = st.columns(4)
col1.metric("Materias", len(resumen))
col2.metric("Promedio general", f"{resumen['Promedio'].mean():.2f}" if resumen["Promedio"].notna().any() else "—")
col3.metric("Deserción promedio", f"{resumen['Tasa_Desercion'].mean():.1f}%")
col4.metric("Matrículas totales", f"{int(resumen['Matriculas'].sum()):,}")

st.divider()

# --- Cuadrícula por nivel ---
resumen_con_nivel = resumen[resumen["Nivel"].notna()].copy()
resumen_sin_nivel = resumen[resumen["Nivel"].isna()]

niveles = sorted(resumen_con_nivel["Nivel"].unique())

if niveles:
    columnas_nivel = st.columns(len(niveles))
    for columna, nivel in zip(columnas_nivel, niveles):
        with columna:
            st.markdown(f"**Nivel {int(nivel)}**")
            materias_nivel = resumen_con_nivel[resumen_con_nivel["Nivel"] == nivel].sort_values("Asignatura")
            for _, fila in materias_nivel.iterrows():
                valor_metrica = fila[metrica_prioridad]
                texto_metrica = (
                    f"{valor_metrica:.2f}" if metrica_prioridad == "Promedio" and pd.notna(valor_metrica)
                    else f"{valor_metrica:.0f}%" if pd.notna(valor_metrica) else "s/d"
                )
                etiqueta = f"{fila['Asignatura'][:28]}\n{texto_metrica}"
                clave_boton = f"btn_{fila['Codigo_Asignatura']}_{nivel}"

                st.markdown(
                    f"<div style='border-left:6px solid {fila['Semaforo']}; padding:2px 6px; "
                    f"margin-bottom:2px; border-radius:4px; background:rgba(0,0,0,0.02);'>"
                    f"<span style='font-size:0.78rem;'>{'~' if fila['Nivel_Estimado'] else ''}</span></div>",
                    unsafe_allow_html=True,
                )
                if st.button(etiqueta, key=clave_boton, use_container_width=True):
                    año_detalle = año_seleccionado if año_seleccionado != "Todos" else sorted(df_filtrado["Año"].unique())[-1]
                    semestre_detalle = semestre_seleccionado if semestre_seleccionado != "Todos" else \
                        sorted(df_filtrado[df_filtrado["Año"] == año_detalle]["Semestre"].unique())[-1]
                    mostrar_detalle_asignatura(
                        fila["Codigo_Asignatura"], fila["Asignatura"], programa_norm,
                        año_detalle, semestre_detalle, df_desarrollo, df_grupo_docente,
                    )
else:
    st.info("No hay materias con nivel identificado para mostrar en la cuadrícula.")

if not resumen_sin_nivel.empty:
    with st.expander(f"Materias sin nivel identificado ({len(resumen_sin_nivel)})"):
        st.dataframe(
            resumen_sin_nivel[["Codigo_Asignatura", "Asignatura", "Promedio", "Tasa_Desercion", "Matriculas"]],
            use_container_width=True, hide_index=True,
        )
