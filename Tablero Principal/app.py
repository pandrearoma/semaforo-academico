"""
Dashboard Interactivo de Analítica Académica - ITM
====================================================
Dashboard tipo Power BI construido con Streamlit y Plotly para el
análisis del desarrollo curricular y desempeño académico.

Autor: Generado para Instituto Tecnológico Metropolitano (ITM)
Ejecución: local con Streamlit (entorno virtual del proyecto)
"""

import os
import sys

import numpy as np
import streamlit as st
import pandas as pd
import plotly.express as px

# Streamlit solo agrega al path la carpeta de este script; la raíz del
# proyecto se agrega para poder importar el módulo compartido "comun".
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comun.desarrollo_curricular import (  # noqa: E402
    ESTADOS_RETIRO, FACULTADES_EXCLUIDAS, PATRONES_ARCHIVOS, RUTA_CARPETA, cargar_datos,
)

# ==========================================================================
# 1. CONFIGURACIÓN GENERAL DE LA PÁGINA
# ==========================================================================
st.set_page_config(
    page_title="Dashboard Académico ITM",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ==========================================================================
# 2. CARGA Y PREPROCESAMIENTO DE DATOS
# ==========================================================================
# Toda la lectura, limpieza y preparación está en comun/desarrollo_curricular.py,
# compartida con el Tablero Docentes y Pensum.
# ==========================================================================
# 3. FUNCIONES AUXILIARES DE CÁLCULO
# ==========================================================================
def calcular_kpis(df: pd.DataFrame) -> dict:
    """Calcula los indicadores clave de desempeño (KPIs) del DataFrame filtrado."""
    if df.empty:
        return {
            "promedio_definitivo": 0.0,
            "promedio_acumulado": 0.0,
            "tasa_aprobacion": 0.0,
            "tasa_desercion": 0.0,
            "total_estudiantes": 0,
            "total_grupos": 0,
        }

    promedio_definitivo = df["Definitiva"].mean(skipna=True)
    promedio_acumulado = df["Promedio_Acumulado"].mean(skipna=True)

    registros_validos = df["Definitiva"].dropna()
    if len(registros_validos) > 0:
        tasa_aprobacion = (registros_validos >= 3.0).sum() / len(registros_validos) * 100
    else:
        tasa_aprobacion = 0.0

    if "Categoria_Retencion" in df.columns and len(df) > 0:
        tasa_desercion = df["Categoria_Retencion"].isin(ESTADOS_RETIRO).sum() / len(df) * 100
    else:
        tasa_desercion = 0.0

    total_estudiantes = df["Documento"].nunique() if "Documento" in df.columns else 0
    total_grupos = df["Id_Grupo"].nunique() if "Id_Grupo" in df.columns else 0

    return {
        "promedio_definitivo": promedio_definitivo,
        "promedio_acumulado": promedio_acumulado,
        "tasa_aprobacion": tasa_aprobacion,
        "tasa_desercion": tasa_desercion,
        "total_estudiantes": total_estudiantes,
        "total_grupos": total_grupos,
    }


def obtener_opciones(df: pd.DataFrame, columna: str) -> list:
    """Devuelve una lista ordenada de valores únicos no nulos de una columna."""
    if columna not in df.columns:
        return []
    valores = df[columna].dropna().unique().tolist()
    return sorted([v for v in valores if v not in ("", "nan", "None")])


@st.cache_data(show_spinner=False)
def nombres_por_cedula(_df: pd.DataFrame) -> dict:
    """Nombre a mostrar para cada cédula de docente. Una misma cédula puede
    venir escrita con variantes del nombre (ej. con y sin tilde por problemas
    de codificación en algunos archivos); se usa el nombre más frecuente."""
    pares = (
        _df[["Documento_Docente", "Docente_Completo"]]
        .dropna()
        .value_counts()
        .reset_index()
        .drop_duplicates("Documento_Docente")
    )
    return dict(zip(pares["Documento_Docente"].astype(str), pares["Docente_Completo"].astype(str)))


# Peso del promedio global en el promedio bayesiano: equivale a sumarle a
# cada grupo K_BAYESIANO matrículas "imaginarias" con la nota promedio.
K_BAYESIANO = 30


def promedio_bayesiano(df: pd.DataFrame, columna: str, k: int = K_BAYESIANO):
    """
    Promedio de "Definitiva" por `columna` (asignatura, docente...) corregido
    por tamaño de muestra, para rankings:

        (n × promedio + k × promedio_global) / (n + k)

    Un grupo con pocas matrículas queda cerca del promedio global en vez de
    irse a los extremos por azar; uno grande conserva casi su promedio real.
    Así no hace falta un mínimo arbitrario de registros.

    Cada matrícula (estudiante + grupo) cuenta una sola vez: el origen trae
    una fila por sesión, y sin esto una materia de dos días pesaría doble.

    Retorna (DataFrame con columna, promedio, matriculas, promedio_bayesiano;
    promedio_global).
    """
    matriculas = df[["Documento", "Id_Grupo", columna, "Definitiva"]]
    matriculas = matriculas.dropna(subset=["Definitiva"]).drop_duplicates(["Documento", "Id_Grupo"])
    promedio_global = matriculas["Definitiva"].mean()

    resumen = (
        matriculas.groupby(columna, observed=True)["Definitiva"]
        .agg(promedio="mean", matriculas="count")
        .reset_index()
    )
    resumen["promedio_bayesiano"] = (
        (resumen["matriculas"] * resumen["promedio"] + k * promedio_global)
        / (resumen["matriculas"] + k)
    )
    return resumen, promedio_global


def tasa_cancelacion(df: pd.DataFrame, columna: str, k: int = K_BAYESIANO):
    """
    Tasa de cancelación selectiva por `columna` (ver _marcar_cancelaciones en comun),
    con el mismo ajuste bayesiano que promedio_bayesiano:

        (cancelaciones + k × tasa_global) / (matrículas + k)

    Denominador: matrículas con resultado final, sin contar las de
    estudiantes que cancelaron todo el semestre (no dependen del docente).
    Cada matrícula (estudiante + grupo) cuenta una sola vez.

    Retorna (DataFrame con columna, matriculas_evaluables, cancelaciones,
    tasa_cancelacion, tasa_cancelacion_bayesiana; tasa_global).
    """
    matriculas = df[["Documento", "Id_Grupo", columna, "Resultado",
                     "Cancelacion_Selectiva", "Cancelacion_Total"]]
    matriculas = matriculas.drop_duplicates(["Documento", "Id_Grupo"])
    sin_resultado = matriculas["Resultado"].isna() | matriculas["Resultado"].astype(str).isin(
        ["Sin Resultado", "nan", "None"]
    )
    matriculas = matriculas[~matriculas["Cancelacion_Total"] & ~sin_resultado]
    tasa_global = matriculas["Cancelacion_Selectiva"].mean()

    resumen = (
        matriculas.groupby(columna, observed=True)["Cancelacion_Selectiva"]
        .agg(matriculas_evaluables="count", cancelaciones="sum")
        .reset_index()
    )
    resumen["tasa_cancelacion"] = resumen["cancelaciones"] / resumen["matriculas_evaluables"]
    resumen["tasa_cancelacion_bayesiana"] = (
        (resumen["cancelaciones"] + k * tasa_global) / (resumen["matriculas_evaluables"] + k)
    )
    return resumen, tasa_global


# ==========================================================================
# 4. CARGA INICIAL DE DATOS
# ==========================================================================
st.title("📊 Dashboard Interactivo de Analítica Académica - ITM")
st.markdown("Análisis del desarrollo curricular por facultad, programa, asignatura y docente.")

try:
    df_original = cargar_datos()
except FileNotFoundError:
    st.error(
        f"⚠️ No se encontraron archivos {PATRONES_ARCHIVOS} en la carpeta:\n\n"
        f"`{RUTA_CARPETA}`\n\n"
        "Verifica que la carpeta 'Desarrollo Curricular' exista en la raíz del proyecto "
        "y que contenga los archivos CSV/Excel con ese patrón de nombre."
    )
    st.stop()
except Exception as error:
    st.error(f"⚠️ Ocurrió un error al cargar los datos: {error}")
    st.stop()


# ==========================================================================
# 5. PANEL LATERAL - FILTROS CASCADA/JERÁRQUICOS
# ==========================================================================
st.sidebar.header("🔎 Filtros")

# --- Filtro: Virtualidad (ver _marcar_virtuales en comun) ---
excluir_virtuales = st.sidebar.checkbox(
    "Excluir asignaturas y programas virtuales", value=True,
    help="Quita los registros con sede, bloque, aula, programa o asignatura virtual, "
         "y los del bloque AMV (educación a distancia).",
)

# --- Filtro: Año ---
años_disponibles = obtener_opciones(df_original, "Año")
años_seleccionados = st.sidebar.multiselect(
    "Año", opciones := años_disponibles, default=[]
)

# --- Filtro: Semestre ---
semestres_disponibles = obtener_opciones(df_original, "Semestre")
semestres_seleccionados = st.sidebar.multiselect(
    "Semestre", semestres_disponibles, default=[]
)

# Aplicar filtros de Año y Semestre antes de calcular las cascadas siguientes.
# Solo se seleccionan las columnas usadas por los filtros en cascada (no las
# 68 columnas completas): esto evita copiar el DataFrame entero varias
# veces en cada rerun solo para calcular las opciones de los desplegables.
df_temp = df_original[
    ["Año", "Semestre", "Facultad_Grupo", "Programa", "Asignatura", "Documento_Docente", "Es_Virtual"]
].copy()
if excluir_virtuales:
    df_temp = df_temp[~df_temp["Es_Virtual"]]
if años_seleccionados:
    df_temp = df_temp[df_temp["Año"].isin(años_seleccionados)]
if semestres_seleccionados:
    df_temp = df_temp[df_temp["Semestre"].isin(semestres_seleccionados)]

# --- Filtro: Facultad ---
facultades_disponibles = obtener_opciones(df_temp, "Facultad_Grupo")
facultades_seleccionadas = st.sidebar.multiselect(
    "Facultad", facultades_disponibles, default=[]
)

if facultades_seleccionadas:
    df_temp = df_temp[df_temp["Facultad_Grupo"].isin(facultades_seleccionadas)]

# --- Filtro: Programa (depende de Facultad) ---
programas_disponibles = obtener_opciones(df_temp, "Programa")
programas_seleccionados = st.sidebar.multiselect(
    "Programa", programas_disponibles, default=[]
)

if programas_seleccionados:
    df_temp = df_temp[df_temp["Programa"].isin(programas_seleccionados)]

# --- Filtro: Docente (por cédula; depende de Programa) ---
# Va antes que Asignatura para que, al elegir un docente, la lista de
# asignaturas muestre solo las que ese docente realmente dictó. Se filtra
# por cédula y no por nombre porque el nombre puede venir con variantes
# de escritura entre archivos, mientras la cédula identifica a la persona.
nombre_docente = nombres_por_cedula(df_original)
docentes_disponibles = sorted(
    obtener_opciones(df_temp, "Documento_Docente"),
    key=lambda cedula: nombre_docente.get(cedula, ""),
)
docentes_seleccionados = st.sidebar.multiselect(
    "Docente", docentes_disponibles, default=[],
    format_func=lambda cedula: f"{nombre_docente.get(cedula, 'Sin nombre')} — CC {cedula}",
)

if docentes_seleccionados:
    df_temp = df_temp[df_temp["Documento_Docente"].isin(docentes_seleccionados)]

# --- Filtro: Asignatura (depende de Programa y Docente) ---
asignaturas_disponibles = obtener_opciones(df_temp, "Asignatura")
asignaturas_seleccionadas = st.sidebar.multiselect(
    "Asignatura", asignaturas_disponibles, default=[]
)

# ==========================================================================
# 6. APLICACIÓN FINAL DE FILTROS
# ==========================================================================
# Sin .copy(): mientras no se aplique ningún filtro, df_filtrado es solo una
# referencia a df_original (no duplica 2.3M filas x 68 columnas en cada
# rerun). En cuanto se aplica el primer filtro, el propio indexado booleano
# de pandas ya devuelve un DataFrame nuevo.
# Se arma una sola máscara booleana combinando todos los filtros activos y
# se aplica una única vez. Filtrar en 6 pasos secuenciales significaría
# copiar el DataFrame ancho completo hasta 6 veces cuando varios filtros
# están activos a la vez.
mascara = pd.Series(True, index=df_original.index)
if excluir_virtuales:
    mascara &= ~df_original["Es_Virtual"]
if años_seleccionados:
    mascara &= df_original["Año"].isin(años_seleccionados)
if semestres_seleccionados:
    mascara &= df_original["Semestre"].isin(semestres_seleccionados)
if facultades_seleccionadas:
    mascara &= df_original["Facultad_Grupo"].isin(facultades_seleccionadas)
if programas_seleccionados:
    mascara &= df_original["Programa"].isin(programas_seleccionados)
if asignaturas_seleccionadas:
    mascara &= df_original["Asignatura"].isin(asignaturas_seleccionadas)
if docentes_seleccionados:
    mascara &= df_original["Documento_Docente"].isin(docentes_seleccionados)

df_filtrado = df_original if mascara.all() else df_original[mascara]

st.sidebar.markdown("---")
st.sidebar.info(f"📌 Registros filtrados: **{len(df_filtrado):,}** de {len(df_original):,}")
excluidos = df_original.attrs.get("registros_sin_clase_excluidos", 0)
if excluidos:
    st.sidebar.caption(
        f"Se excluyeron {excluidos:,} registros sin clase dictada "
        "(reconocimientos, homologaciones y exámenes de suficiencia: grupo 0 o sin horario ni aula)."
    )
excluidos_facultad = df_original.attrs.get("registros_facultad_excluidos", 0)
if excluidos_facultad:
    st.sidebar.caption(
        f"Se excluyeron {excluidos_facultad:,} registros de: {', '.join(FACULTADES_EXCLUIDAS)}."
    )
registros_sin_nota = df_original.attrs.get("registros_sin_nota", 0)
if registros_sin_nota:
    st.sidebar.caption(
        f"{registros_sin_nota:,} registros no cuentan en promedios ni tasa de aprobación "
        "(cancelaciones, condición especial, sin resultado, nivelatorios, asesoría de trabajo "
        "de grado y grupos con todas las notas en 0): su 0 no es una nota."
    )

if df_filtrado.empty:
    st.warning("⚠️ No hay datos disponibles para los filtros seleccionados.")
    st.stop()


# ==========================================================================
# 7. SECCIÓN DE TARJETAS KPI
# ==========================================================================
kpis = calcular_kpis(df_filtrado)

col1, col2, col3, col4, col5, col6 = st.columns(6)

with col1:
    st.metric("📗 Promedio Definitivo", f"{kpis['promedio_definitivo']:.2f}")

with col2:
    st.metric("📘 Promedio Acumulado", f"{kpis['promedio_acumulado']:.2f}")

with col3:
    st.metric("✅ Tasa de Aprobación", f"{kpis['tasa_aprobacion']:.1f}%")

with col4:
    st.metric("⚠️ Tasa de Deserción", f"{kpis['tasa_desercion']:.1f}%")

with col5:
    st.metric("👨‍🎓 Estudiantes Únicos", f"{kpis['total_estudiantes']:,}")

with col6:
    st.metric("🏫 Grupos Activos", f"{kpis['total_grupos']:,}")

st.markdown("---")


# ==========================================================================
# 8. SECCIÓN DE GRÁFICOS INTERACTIVOS (PLOTLY)
# ==========================================================================
(
    tab_evolucion, tab1, tab2, tab_facultad, tab_horarios, tab_desercion, tab3, tab_socioeconomico,
) = st.tabs([
    "📈 Evolución Temporal",
    "📚 Rendimiento por Asignatura",
    "👩‍🏫 Desempeño Docente",
    "🏛️ Facultad y Programa",
    "🕒 Horarios",
    "📉 Deserción y Resultados",
    "🧑‍🤝‍🧑 Análisis Demográfico",
    "🗺️ Panorama Socioeconómico",
])

# --------------------------------------------------------------------------
# PESTAÑA: EVOLUCIÓN TEMPORAL
# --------------------------------------------------------------------------
with tab_evolucion:
    if "Periodo" not in df_filtrado.columns:
        st.info("No hay columna de periodo disponible para esta vista.")
    else:
        # Orden cronológico real (Año, Semestre) para que el eje X no quede
        # ordenado alfabéticamente.
        orden_periodos = (
            df_filtrado[["Año", "Semestre", "Periodo"]]
            .drop_duplicates()
            .assign(
                Año_num=lambda d: pd.to_numeric(d["Año"], errors="coerce"),
                Semestre_num=lambda d: pd.to_numeric(d["Semestre"], errors="coerce"),
            )
            .sort_values(["Año_num", "Semestre_num"])["Periodo"]
            .tolist()
        )

        serie_temporal = (
            df_filtrado[["Periodo", "Definitiva", "Documento"]]
            .groupby("Periodo", observed=True)
            .agg(
                Promedio_Definitivo=("Definitiva", "mean"),
                Estudiantes_Unicos=("Documento", "nunique"),
            )
            .reset_index()
        )
        tasa_aprob_periodo = (
            df_filtrado[["Periodo", "Definitiva"]]
            .dropna(subset=["Definitiva"])
            .assign(Aprobo=lambda d: d["Definitiva"] >= 3.0)
            .groupby("Periodo", observed=True)["Aprobo"]
            .mean()
            .mul(100)
            .reset_index(name="Tasa_Aprobacion")
        )
        serie_temporal = serie_temporal.merge(tasa_aprob_periodo, on="Periodo", how="left")

        if serie_temporal.empty:
            st.info("No hay datos suficientes para mostrar la evolución temporal.")
        else:
            st.subheader("Promedio Definitivo por Periodo")
            fig_promedio_tiempo = px.line(
                serie_temporal, x="Periodo", y="Promedio_Definitivo", markers=True,
                category_orders={"Periodo": orden_periodos},
                labels={"Promedio_Definitivo": "Promedio Definitivo", "Periodo": "Año-Semestre"},
            )
            fig_promedio_tiempo.update_layout(height=380)
            # Eje categórico: si no, plotly lee "2023-1" / "2023-2" como fechas
            # (enero / febrero de 2023) y muestra meses en vez de semestres.
            fig_promedio_tiempo.update_xaxes(type="category")
            st.plotly_chart(fig_promedio_tiempo, use_container_width=True)

            col_izq, col_der = st.columns(2)
            with col_izq:
                st.subheader("Tasa de Aprobación por Periodo")
                fig_aprob_tiempo = px.line(
                    serie_temporal, x="Periodo", y="Tasa_Aprobacion", markers=True,
                    category_orders={"Periodo": orden_periodos},
                    labels={"Tasa_Aprobacion": "Tasa de Aprobación (%)", "Periodo": "Año-Semestre"},
                    color_discrete_sequence=["#1E8449"],
                )
                fig_aprob_tiempo.update_layout(height=380)
                fig_aprob_tiempo.update_xaxes(type="category")
                st.plotly_chart(fig_aprob_tiempo, use_container_width=True)

            with col_der:
                st.subheader("Matrícula (Estudiantes Únicos) por Periodo")
                fig_matricula_tiempo = px.bar(
                    serie_temporal, x="Periodo", y="Estudiantes_Unicos",
                    category_orders={"Periodo": orden_periodos},
                    labels={"Estudiantes_Unicos": "Estudiantes Únicos", "Periodo": "Año-Semestre"},
                    color_discrete_sequence=["#2E86C1"],
                )
                fig_matricula_tiempo.update_layout(height=380)
                fig_matricula_tiempo.update_xaxes(type="category")
                st.plotly_chart(fig_matricula_tiempo, use_container_width=True)

# --------------------------------------------------------------------------
# PESTAÑA 1: RENDIMIENTO POR ASIGNATURA
# --------------------------------------------------------------------------
with tab1:
    col_izq, col_der = st.columns(2)

    with col_izq:
        st.subheader("Top 10 Asignaturas con Menor Promedio Definitivo")

        resumen_asignatura, promedio_global_asignatura = promedio_bayesiano(df_filtrado, "Asignatura")
        promedio_asignatura = (
            resumen_asignatura.sort_values("promedio_bayesiano", ascending=True)
            .head(10)
            .reset_index(drop=True)
        )

        if not promedio_asignatura.empty:
            # Contexto para el tooltip: una asignatura puede dictarse en varios
            # años, semestres y programas, así que se listan los valores
            # distintos de cada uno (recortados si son demasiados).
            def unir_valores(serie, maximo=5):
                valores = sorted(serie.dropna().astype(str).unique())
                if len(valores) > maximo:
                    return "<br>  ".join(valores[:maximo]) + f"<br>  (+{len(valores) - maximo} más)"
                return "<br>  ".join(valores)

            columnas_contexto = [c for c in ["Año", "Semestre", "Programa"] if c in df_filtrado.columns]
            df_contexto = df_filtrado[["Asignatura"] + columnas_contexto]
            df_contexto = df_contexto[df_contexto["Asignatura"].isin(promedio_asignatura["Asignatura"])]
            contexto_asignatura = (
                df_contexto.groupby("Asignatura", observed=True)[columnas_contexto]
                .agg(unir_valores)
                .reset_index()
            )
            promedio_asignatura = promedio_asignatura.merge(
                contexto_asignatura, on="Asignatura", how="left"
            )

            fig_asignaturas = px.bar(
                promedio_asignatura,
                x="promedio_bayesiano",
                y="Asignatura",
                orientation="h",
                color="promedio_bayesiano",
                color_continuous_scale="Reds_r",
                text=promedio_asignatura["promedio_bayesiano"].round(2),
                labels={"promedio_bayesiano": "Promedio ajustado", "Asignatura": "Asignatura"},
                custom_data=["promedio", "matriculas"] + columnas_contexto,
            )
            plantilla_hover = (
                "<b>%{y}</b><br>Promedio ajustado: %{x:.2f}"
                "<br>Promedio real: %{customdata[0]:.2f}"
                "<br>Matrículas: %{customdata[1]:,}"
            )
            for i, columna in enumerate(columnas_contexto, start=2):
                plantilla_hover += f"<br><b>{columna}:</b><br>  %{{customdata[{i}]}}"
            fig_asignaturas.update_traces(hovertemplate=plantilla_hover + "<extra></extra>")
            fig_asignaturas.update_layout(
                yaxis={"categoryorder": "total descending"},
                height=450,
                coloraxis_showscale=False,
            )
            st.plotly_chart(fig_asignaturas, use_container_width=True)
            st.caption(
                f"Promedio ajustado por tamaño (bayesiano, k={K_BAYESIANO}): las asignaturas con "
                f"pocas matrículas se acercan al promedio global ({promedio_global_asignatura:.2f}) "
                "para que no aparezcan en el ranking solo por azar. Cada matrícula cuenta una vez."
            )
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")

    with col_der:
        st.subheader("Distribución de Notas Definitivas")
        notas_validas = df_filtrado["Definitiva"].dropna()

        if not notas_validas.empty:
            fig_histograma = px.histogram(
                notas_validas,
                x="Definitiva",
                nbins=30,
                color_discrete_sequence=["#2E86C1"],
                labels={"Definitiva": "Nota Definitiva"},
            )
            fig_histograma.add_vline(
                x=3.0, line_dash="dash", line_color="red",
                annotation_text="Nota Mínima Aprobatoria (3.0)",
            )
            fig_histograma.update_layout(height=450, yaxis_title="Frecuencia")
            st.plotly_chart(fig_histograma, use_container_width=True)
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")

# --------------------------------------------------------------------------
# PESTAÑA 2: DESEMPEÑO DOCENTE
# --------------------------------------------------------------------------
with tab2:
    contar_cancelaciones = st.checkbox(
        "Contar cancelaciones selectivas como nota 0 en el promedio",
        value=False,
        help=(
            "Por defecto el promedio solo incluye notas reales y las cancelaciones se miden "
            "aparte (tasa de cancelación). Al activarlo, cada cancelación selectiva suma un 0 "
            "al promedio. Las cancelaciones de estudiantes que se retiraron de todo el "
            "semestre nunca cuentan: no dependen del docente."
        ),
    )

    # Nota: promedio_bayesiano / tasa_cancelacion seleccionan las columnas
    # ANTES de filtrar filas (no df_filtrado.loc[mask, cols] combinado).
    # Pandas guarda las columnas de texto en bloques compartidos; filtrar
    # filas sobre el DataFrame ancho completo copia ese bloque entero
    # (~900 MB) aunque solo se pidan unas pocas columnas.
    df_notas_docente = df_filtrado[["Documento", "Id_Grupo", "Docente_Completo", "Definitiva"]]
    if contar_cancelaciones:
        df_notas_docente = df_notas_docente.assign(
            Definitiva=df_notas_docente["Definitiva"].mask(df_filtrado["Cancelacion_Selectiva"], 0.0)
        )
    promedio_docente, promedio_global_docente = promedio_bayesiano(df_notas_docente, "Docente_Completo")
    cancelacion_docente, tasa_global_cancelacion = tasa_cancelacion(df_filtrado, "Docente_Completo")
    promedio_docente = promedio_docente.merge(cancelacion_docente, on="Docente_Completo", how="left")
    promedio_docente[["tasa_cancelacion", "tasa_cancelacion_bayesiana"]] = (
        promedio_docente[["tasa_cancelacion", "tasa_cancelacion_bayesiana"]].fillna(0.0) * 100
    )
    promedio_docente = promedio_docente.sort_values("promedio_bayesiano", ascending=False)

    columnas_hover_docente = ["promedio", "matriculas", "tasa_cancelacion", "tasa_cancelacion_bayesiana"]
    texto_hover_docente = (
        "<br>Promedio real: %{customdata[0]:.2f}"
        "<br>Matrículas con nota: %{customdata[1]:,}"
        "<br>Cancelación selectiva: %{customdata[2]:.1f}% (ajustada %{customdata[3]:.1f}%)"
    )
    texto_ajuste = (
        f"Valores ajustados por tamaño (bayesiano, k={K_BAYESIANO}): los docentes con pocas "
        "matrículas se acercan al valor global para que no queden en los extremos solo por "
        "azar. Cada matrícula cuenta una vez."
    )

    if not promedio_docente.empty:
        st.subheader("Promedio Definitivo por Docente")
        # Con miles de docentes un gráfico de todos es ilegible: se muestran
        # los extremos del ranking. Si hay pocos docentes, los de "menor
        # promedio" son los que no entraron en "mayor", sin repetir ninguno.
        cantidad_docentes = st.slider(
            "Docentes a mostrar en cada extremo", min_value=5, max_value=50, value=20, step=5,
        )
        mayores = promedio_docente.head(cantidad_docentes)
        menores = promedio_docente.iloc[len(mayores):].tail(cantidad_docentes).iloc[::-1]
        columnas_extremos = st.columns(2)
        extremos = [("mayor promedio", mayores, "Tealgrn"), ("menor promedio", menores, "Reds_r")]
        for columna_grafico, (titulo, datos, escala) in zip(columnas_extremos, extremos):
            if datos.empty:
                continue
            with columna_grafico:
                st.markdown(f"**{len(datos)} docentes con {titulo}**")
                fig_docentes = px.bar(
                    datos,
                    x="promedio_bayesiano",
                    y="Docente_Completo",
                    orientation="h",
                    color="promedio_bayesiano",
                    color_continuous_scale=escala,
                    range_x=[0, 5],
                    text=datos["promedio_bayesiano"].round(2),
                    labels={"promedio_bayesiano": "Promedio ajustado", "Docente_Completo": "Docente"},
                    custom_data=columnas_hover_docente,
                )
                fig_docentes.update_traces(
                    hovertemplate=(
                        "<b>%{y}</b><br>Promedio ajustado: %{x:.2f}"
                        + texto_hover_docente + "<extra></extra>"
                    )
                )
                fig_docentes.update_layout(
                    yaxis={"categoryorder": "array", "categoryarray": list(datos["Docente_Completo"])[::-1]},
                    height=max(350, 24 * len(datos)),
                    coloraxis_showscale=False,
                )
                st.plotly_chart(fig_docentes, use_container_width=True)
        st.caption(
            f"Promedio global: {promedio_global_docente:.2f}. {texto_ajuste}"
            + (" Las cancelaciones selectivas cuentan como 0." if contar_cancelaciones else "")
        )

        # --- Promedio vs. cancelación: los cuatro cuadrantes ---
        st.subheader("Promedio vs. Tasa de Cancelación Selectiva")
        promedio_referencia = promedio_global_docente
        cancelacion_referencia = tasa_global_cancelacion * 100
        fig_cuadrantes = px.scatter(
            promedio_docente,
            x="promedio_bayesiano",
            y="tasa_cancelacion_bayesiana",
            hover_name="Docente_Completo",
            custom_data=columnas_hover_docente,
            opacity=0.6,
            render_mode="webgl",
            labels={
                "promedio_bayesiano": "Promedio ajustado",
                "tasa_cancelacion_bayesiana": "Cancelación selectiva ajustada (%)",
            },
        )
        fig_cuadrantes.update_traces(
            marker={"size": 7, "color": "#2E86C1"},
            hovertemplate=(
                "<b>%{hovertext}</b><br>Promedio ajustado: %{x:.2f}"
                + texto_hover_docente + "<extra></extra>"
            ),
        )
        fig_cuadrantes.add_vline(x=promedio_referencia, line_dash="dash", line_color="gray")
        fig_cuadrantes.add_hline(y=cancelacion_referencia, line_dash="dash", line_color="gray")
        # Etiquetas de cuadrante en las esquinas del área de datos.
        x_min, x_max = promedio_docente["promedio_bayesiano"].agg(["min", "max"])
        y_min, y_max = promedio_docente["tasa_cancelacion_bayesiana"].agg(["min", "max"])
        for x_texto, y_texto, texto, alineacion in [
            (x_max, y_min, "Buen promedio,<br>poca cancelación", "right"),
            (x_max, y_max, "Buen promedio,<br>mucha cancelación", "right"),
            (x_min, y_min, "Bajo promedio,<br>poca cancelación", "left"),
            (x_min, y_max, "Bajo promedio,<br>mucha cancelación<br><b>(prioridad)</b>", "left"),
        ]:
            fig_cuadrantes.add_annotation(
                x=x_texto, y=y_texto, text=texto, showarrow=False, align=alineacion,
                xanchor=alineacion, yanchor="bottom" if y_texto == y_min else "top",
                font={"size": 11, "color": "gray"},
            )
        fig_cuadrantes.update_layout(height=550)
        st.plotly_chart(fig_cuadrantes, use_container_width=True)
        st.caption(
            f"Líneas punteadas: promedio global ({promedio_referencia:.2f}) y cancelación selectiva "
            f"global ({cancelacion_referencia:.1f}%). Cancelación selectiva: el estudiante canceló "
            "esa asignatura pero siguió con otras; no cuentan quienes se retiraron de todo el "
            f"semestre. {texto_ajuste}"
        )

        # --- Ranking por cancelación ---
        st.subheader(f"{cantidad_docentes} Docentes con Mayor Tasa de Cancelación Selectiva")
        mas_cancelacion = promedio_docente.sort_values(
            "tasa_cancelacion_bayesiana", ascending=False
        ).head(cantidad_docentes)
        fig_cancelacion = px.bar(
            mas_cancelacion,
            x="tasa_cancelacion_bayesiana",
            y="Docente_Completo",
            orientation="h",
            color="tasa_cancelacion_bayesiana",
            color_continuous_scale="Reds",
            text=mas_cancelacion["tasa_cancelacion_bayesiana"].round(1).astype(str) + "%",
            labels={
                "tasa_cancelacion_bayesiana": "Cancelación selectiva ajustada (%)",
                "Docente_Completo": "Docente",
            },
            custom_data=columnas_hover_docente + ["promedio_bayesiano"],
        )
        fig_cancelacion.update_traces(
            hovertemplate=(
                "<b>%{y}</b><br>Promedio ajustado: %{customdata[4]:.2f}"
                + texto_hover_docente + "<extra></extra>"
            )
        )
        fig_cancelacion.update_layout(
            yaxis={"categoryorder": "total ascending"},
            height=max(350, 24 * len(mas_cancelacion)),
            coloraxis_showscale=False,
        )
        st.plotly_chart(fig_cancelacion, use_container_width=True)
    else:
        st.info("No hay docentes con notas para los filtros seleccionados.")

# --------------------------------------------------------------------------
# PESTAÑA: FACULTAD Y PROGRAMA
# --------------------------------------------------------------------------
with tab_facultad:
    st.subheader("Promedio Definitivo por Facultad y Año")
    tabla_facultad_año = (
        df_filtrado[["Facultad_Grupo", "Año", "Definitiva"]]
        .dropna(subset=["Definitiva"])
        .pivot_table(index="Facultad_Grupo", columns="Año", values="Definitiva", aggfunc="mean", observed=True)
    )

    if not tabla_facultad_año.empty:
        columnas_ordenadas = sorted(tabla_facultad_año.columns, key=lambda v: pd.to_numeric(v, errors="coerce"))
        tabla_facultad_año = tabla_facultad_año[columnas_ordenadas]
        fig_heatmap = px.imshow(
            tabla_facultad_año,
            color_continuous_scale="RdYlGn",
            aspect="auto",
            labels=dict(x="Año", y="Facultad", color="Promedio Definitivo"),
            text_auto=".2f",
        )
        fig_heatmap.update_layout(height=350)
        fig_heatmap.update_xaxes(type="category")  # años como etiquetas, no como eje numérico
        st.plotly_chart(fig_heatmap, use_container_width=True)
    else:
        st.info("No hay datos suficientes para mostrar este gráfico.")

    st.subheader("Top 15 Programas por Promedio Definitivo (mínimo 30 registros)")
    conteo_programa = df_filtrado.groupby("Programa", observed=True)["Definitiva"].count()
    programas_validos = conteo_programa[conteo_programa >= 30].index
    df_programas = df_filtrado[["Programa", "Definitiva"]]
    df_programas = df_programas[df_programas["Programa"].isin(programas_validos)]

    promedio_programa = (
        df_programas.groupby("Programa", observed=True)["Definitiva"]
        .mean()
        .dropna()
        .sort_values(ascending=False)
        .head(15)
        .reset_index()
    )

    if not promedio_programa.empty:
        fig_programas = px.bar(
            promedio_programa,
            x="Definitiva",
            y="Programa",
            orientation="h",
            color="Definitiva",
            color_continuous_scale="Blues",
            text=promedio_programa["Definitiva"].round(2),
            labels={"Definitiva": "Promedio Definitivo", "Programa": "Programa"},
        )
        fig_programas.update_layout(
            yaxis={"categoryorder": "total ascending"},
            height=500,
            coloraxis_showscale=False,
        )
        st.plotly_chart(fig_programas, use_container_width=True)
    else:
        st.info("No hay programas con al menos 30 registros para los filtros seleccionados.")

# --------------------------------------------------------------------------
# PESTAÑA: HORARIOS
# --------------------------------------------------------------------------
# Cada fila del origen es una sesión (una clase de martes y jueves aparece
# dos veces, con la misma Definitiva), así que cada estudiante cuenta una
# vez en la celda de cada día/hora en que tiene clase.
ORDEN_DIAS = ["LUNES", "MARTES", "MIÉRCOLES", "JUEVES", "VIERNES", "SÁBADO", "DOMINGO"]
MINIMO_REGISTROS_HORARIO = 30
# Franjas de 2 horas que arrancan en hora par desde las 6:00 (6-8, 8-10, ...).
# Una clase se ubica en la franja que contiene su hora de inicio (ej. 7:00
# cae en 6:00-8:00). Las clases que empiezan antes de las 6:00 se omiten.
HORA_PRIMERA_FRANJA = 6
# Escala de color fija por nota (no relativa a los datos mostrados), para
# poder comparar el mapa entre filtros: cada punto de nota tiene su color.
ESCALA_NOTAS = [
    (0.0, "#d73027"), (0.2, "#d73027"),   # 0-1 rojo
    (0.2, "#f46d43"), (0.4, "#f46d43"),   # 1-2 naranja rojizo
    (0.4, "#fdae61"), (0.6, "#fdae61"),   # 2-3 naranja
    (0.6, "#a6d96a"), (0.8, "#a6d96a"),   # 3-4 verde claro
    (0.8, "#1a9850"), (1.0, "#1a9850"),   # 4-5 verde
]
# Rango fijo (±) de la escala del modo "Ajustado por asignatura".
LIMITE_AJUSTE_HORARIO = 0.5

with tab_horarios:
    st.subheader("Promedio Definitivo por Día y Franja Horaria")

    if {"Dia", "Hora_Inicio"}.issubset(df_filtrado.columns):
        df_horario = df_filtrado[["Dia", "Hora_Inicio", "Asignatura", "Definitiva"]].dropna()
        df_horario = df_horario[
            df_horario["Dia"].astype(str).isin(ORDEN_DIAS)
            & (df_horario["Hora_Inicio"] >= HORA_PRIMERA_FRANJA)
        ]
        dia_texto = df_horario["Dia"].astype(str)
        franja = (df_horario["Hora_Inicio"] // 2 * 2).rename("Franja")

        # Ajuste por asignatura: cada nota menos el promedio de su asignatura
        # en todos los horarios (con los filtros activos). Así una franja no
        # sale roja solo porque ahí se dictan materias difíciles: el promedio
        # de estas diferencias mide el efecto del horario en sí.
        promedio_general_asignatura = df_horario.groupby("Asignatura", observed=True)[
            "Definitiva"
        ].transform("mean")
        df_notas = pd.DataFrame({
            "Asignatura": df_horario["Asignatura"],
            "Definitiva": df_horario["Definitiva"],
            "General": promedio_general_asignatura,
            "Diferencia": df_horario["Definitiva"] - promedio_general_asignatura,
        })

        resumen_horario = df_notas.groupby([dia_texto, franja], observed=True).agg(
            real=("Definitiva", "mean"),
            ajustado=("Diferencia", "mean"),
            registros=("Definitiva", "count"),
        )

        # Detalle para el tooltip: las asignaturas de cada celda, de la que
        # más registros tiene a la que menos, con su promedio en ese horario
        # comparado con su promedio general.
        por_asignatura = (
            df_notas.groupby([dia_texto, franja, "Asignatura"], observed=True)
            .agg(promedio=("Definitiva", "mean"), general=("General", "first"),
                 registros=("Definitiva", "count"))
            .reset_index()
            .sort_values("registros", ascending=False)
        )

        def listar_asignaturas(grupo, maximo=10):
            lineas = [
                f"• {fila.Asignatura}: {fila.promedio:.2f} vs {fila.general:.2f} general "
                f"({fila.promedio - fila.general:+.2f}) · {fila.registros:,} reg."
                for fila in grupo.head(maximo).itertuples()
            ]
            if len(grupo) > maximo:
                lineas.append(f"(+{len(grupo) - maximo} asignaturas más)")
            return "<br>".join(lineas)

        texto_asignaturas = por_asignatura.groupby(["Dia", "Franja"], observed=True).apply(
            listar_asignaturas
        )
        # Celdas con pocos registros dan promedios poco fiables: se ocultan.
        resumen_horario = resumen_horario[resumen_horario["registros"] >= MINIMO_REGISTROS_HORARIO]

        if not resumen_horario.empty:
            modo_horario = st.radio(
                "Mostrar",
                ["Promedio real", "Ajustado por asignatura"],
                horizontal=True,
                help=(
                    "Ajustado por asignatura: cuánto más alto o más bajo sacan los estudiantes "
                    "en ese horario comparado con la misma asignatura en todos los horarios. "
                    "0 = igual que siempre; negativo = peor; positivo = mejor."
                ),
            )
            ajustado = modo_horario == "Ajustado por asignatura"

            dias_presentes = [d for d in ORDEN_DIAS if d in resumen_horario.index.get_level_values(0)]
            tablas = {
                columna: resumen_horario[columna].unstack("Dia").reindex(columns=dias_presentes).sort_index()
                for columna in ["real", "ajustado", "registros"]
            }
            tabla_asignaturas = (
                texto_asignaturas.unstack("Dia")
                .reindex(index=tablas["real"].index, columns=dias_presentes)
                .fillna("")
            )
            etiquetas_hora = [f"{int(h):02d}:00 - {int(h) + 2:02d}:00" for h in tablas["real"].index]

            if ajustado:
                # Escala divergente fija y simétrica: rojo = peor que lo habitual
                # para esas asignaturas, verde = mejor. Valores fuera de ±0.5
                # se ven con el color del extremo (el número exacto sigue en la celda).
                opciones_color = dict(
                    color_continuous_scale="RdYlGn", zmin=-LIMITE_AJUSTE_HORARIO,
                    zmax=LIMITE_AJUSTE_HORARIO, text_auto="+.2f",
                )
                marcas_color = [LIMITE_AJUSTE_HORARIO * f for f in (-1, -0.5, 0, 0.5, 1)]
                etiqueta_color = "Diferencia"
            else:
                opciones_color = dict(
                    color_continuous_scale=ESCALA_NOTAS, zmin=0, zmax=5, text_auto=".2f",
                )
                marcas_color = [0, 1, 2, 3, 4, 5]
                etiqueta_color = "Promedio"

            fig_horario = px.imshow(
                tablas["ajustado" if ajustado else "real"].to_numpy(dtype=float),
                x=dias_presentes,
                y=etiquetas_hora,
                aspect="auto",
                labels=dict(x="Día", y="Franja horaria", color=etiqueta_color),
                **opciones_color,
            )
            fig_horario.update_coloraxes(colorbar_tickvals=marcas_color)
            fig_horario.update_traces(
                customdata=np.dstack([
                    tablas["registros"].fillna(0).to_numpy(dtype=object),
                    tabla_asignaturas.to_numpy(dtype=object),
                    tablas["real"].to_numpy(dtype=object),
                    tablas["ajustado"].to_numpy(dtype=object),
                ]),
                hovertemplate=(
                    "<b>%{x} %{y}</b>"
                    "<br>Promedio Definitivo: %{customdata[2]:.2f}"
                    "<br>Ajustado por asignatura: %{customdata[3]:+.2f}"
                    "<br>Registros: %{customdata[0]:,.0f}"
                    "<br><br><b>Asignaturas (promedio aquí vs general):</b><br>%{customdata[1]}"
                    "<extra></extra>"
                ),
            )
            fig_horario.update_layout(height=max(400, 32 * len(etiquetas_hora)))
            st.plotly_chart(fig_horario, use_container_width=True)
            if ajustado:
                st.caption(
                    "Cada celda compara las notas de ese horario con el promedio de las mismas "
                    "asignaturas en todos los horarios. Así el color no depende de qué tan "
                    "difíciles sean las materias que se dictan ahí, sino del horario. Una "
                    "asignatura que solo se dicta en un horario aporta 0."
                )
            st.caption(
                "Cada clase se ubica en la franja que contiene su hora de inicio "
                f"(las que empiezan antes de las {HORA_PRIMERA_FRANJA:02d}:00 no se muestran). "
                f"Celdas vacías: menos de {MINIMO_REGISTROS_HORARIO} registros. "
                "Cada registro es un estudiante en una sesión de clase; una asignatura "
                "que se dicta dos días a la semana cuenta en ambos."
            )
        else:
            st.info("No hay datos suficientes de horario para los filtros seleccionados.")
    else:
        st.info("Los datos no traen información de día y hora de clase.")

# --------------------------------------------------------------------------
# PESTAÑA: DESERCIÓN Y RESULTADOS
# --------------------------------------------------------------------------
with tab_desercion:
    st.subheader("Distribución de Resultados")
    conteo_resultado = (
        df_filtrado["Resultado"].value_counts().reset_index()
        if "Resultado" in df_filtrado.columns else pd.DataFrame()
    )

    if not conteo_resultado.empty:
        conteo_resultado.columns = ["Resultado", "Cantidad"]
        fig_resultado = px.bar(
            conteo_resultado,
            x="Cantidad",
            y="Resultado",
            orientation="h",
            color="Cantidad",
            color_continuous_scale="Oranges",
            labels={"Cantidad": "Cantidad de Registros", "Resultado": "Resultado"},
        )
        fig_resultado.update_layout(
            yaxis={"categoryorder": "total ascending"}, height=420, coloraxis_showscale=False
        )
        st.plotly_chart(fig_resultado, use_container_width=True)
    else:
        st.info("No hay datos suficientes para mostrar este gráfico.")

    col_izq, col_der = st.columns(2)

    with col_izq:
        st.subheader("Cancelación y Reprobación por Periodo")
        if "Periodo" in df_filtrado.columns and "Resultado" in df_filtrado.columns:
            df_resultado_valido = df_filtrado[["Periodo", "Resultado"]]
            df_resultado_valido = df_resultado_valido[df_resultado_valido["Resultado"] != "Sin Resultado"]
            resultado_tiempo = (
                df_resultado_valido.assign(
                    Cancelacion=lambda d: d["Resultado"].astype(str).str.lower().str.contains("cancel"),
                    Reprobacion=lambda d: d["Resultado"].astype(str).str.lower().str.contains("reprob"),
                )
                .groupby("Periodo", observed=True)[["Cancelacion", "Reprobacion"]]
                .mean()
                .mul(100)
                .reset_index()
                .rename(columns={"Cancelacion": "% Cancelación", "Reprobacion": "% Reprobación"})
            )
            orden_periodos_resultado = (
                df_filtrado[["Año", "Semestre", "Periodo"]]
                .drop_duplicates()
                .assign(
                    Año_num=lambda d: pd.to_numeric(d["Año"], errors="coerce"),
                    Semestre_num=lambda d: pd.to_numeric(d["Semestre"], errors="coerce"),
                )
                .sort_values(["Año_num", "Semestre_num"])["Periodo"]
                .tolist()
            )

            if not resultado_tiempo.empty:
                fig_resultado_tiempo = px.line(
                    resultado_tiempo,
                    x="Periodo",
                    y=["% Cancelación", "% Reprobación"],
                    markers=True,
                    category_orders={"Periodo": orden_periodos_resultado},
                    labels={"value": "Porcentaje (%)", "Periodo": "Año-Semestre", "variable": "Indicador"},
                )
                fig_resultado_tiempo.update_layout(height=420)
                fig_resultado_tiempo.update_xaxes(type="category")  # ver nota en Evolución Temporal
                st.plotly_chart(fig_resultado_tiempo, use_container_width=True)
            else:
                st.info("No hay datos suficientes para mostrar este gráfico.")
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")

    with col_der:
        st.subheader("Tasa de Retiro por Facultad")
        if "Categoria_Retencion" in df_filtrado.columns:
            retiro_facultad = (
                df_filtrado[["Facultad_Grupo", "Categoria_Retencion"]]
                .assign(Es_Retiro=lambda d: d["Categoria_Retencion"].isin(ESTADOS_RETIRO))
                .groupby("Facultad_Grupo", observed=True)["Es_Retiro"]
                .mean()
                .mul(100)
                .sort_values(ascending=False)
                .reset_index()
            )
            if not retiro_facultad.empty:
                fig_retiro_facultad = px.bar(
                    retiro_facultad,
                    x="Es_Retiro",
                    y="Facultad_Grupo",
                    orientation="h",
                    color="Es_Retiro",
                    color_continuous_scale="Reds",
                    labels={"Es_Retiro": "Tasa de Retiro (%)", "Facultad_Grupo": "Facultad"},
                )
                fig_retiro_facultad.update_layout(
                    yaxis={"categoryorder": "total ascending"}, height=420, coloraxis_showscale=False
                )
                st.plotly_chart(fig_retiro_facultad, use_container_width=True)
            else:
                st.info("No hay datos suficientes para mostrar este gráfico.")
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")

    st.subheader("Tasa de Aprobación por Nivel Académico (Semestre de Carrera)")
    if "Nivel" in df_filtrado.columns:
        df_nivel = df_filtrado[["Nivel", "Definitiva"]].dropna(subset=["Definitiva"]).copy()
        df_nivel["Nivel_num"] = pd.to_numeric(df_nivel["Nivel"], errors="coerce")
        df_nivel = df_nivel.dropna(subset=["Nivel_num"])

        aprob_nivel = (
            df_nivel.assign(Aprobo=lambda d: d["Definitiva"] >= 3.0)
            .groupby("Nivel_num", observed=True)["Aprobo"]
            .mean()
            .mul(100)
            .reset_index()
            .sort_values("Nivel_num")
        )

        if not aprob_nivel.empty:
            fig_nivel = px.bar(
                aprob_nivel,
                x="Nivel_num",
                y="Aprobo",
                color="Aprobo",
                color_continuous_scale="RdYlGn",
                labels={"Nivel_num": "Nivel Académico", "Aprobo": "Tasa de Aprobación (%)"},
            )
            fig_nivel.update_xaxes(dtick=1)
            fig_nivel.update_layout(height=380, coloraxis_showscale=False)
            st.plotly_chart(fig_nivel, use_container_width=True)
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")
    else:
        st.info("No hay datos suficientes para mostrar este gráfico.")

# --------------------------------------------------------------------------
# PESTAÑA 3: ANÁLISIS DEMOGRÁFICO
# --------------------------------------------------------------------------
with tab3:
    col_izq, col_der = st.columns(2)

    with col_izq:
        st.subheader("Notas Definitivas por Sexo")
        df_sexo = df_filtrado[["Sexo", "Definitiva"]].dropna(subset=["Definitiva", "Sexo"])

        if not df_sexo.empty:
            fig_boxplot = px.box(
                df_sexo,
                x="Sexo",
                y="Definitiva",
                color="Sexo",
                points="outliers",
                labels={"Definitiva": "Nota Definitiva", "Sexo": "Sexo"},
            )
            fig_boxplot.update_layout(height=450, showlegend=False)
            st.plotly_chart(fig_boxplot, use_container_width=True)
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")

    with col_der:
        st.subheader("Promedio Definitivo según Estrato")
        df_estrato = df_filtrado[["Estrato", "Definitiva"]].dropna(subset=["Definitiva", "Estrato"])

        if not df_estrato.empty:
            promedio_estrato = (
                df_estrato.groupby("Estrato")["Definitiva"]
                .mean()
                .reset_index()
                .sort_values("Estrato")
            )
            fig_lineas = px.line(
                promedio_estrato,
                x="Estrato",
                y="Definitiva",
                markers=True,
                labels={"Definitiva": "Promedio Definitivo", "Estrato": "Estrato Socioeconómico"},
            )
            fig_lineas.update_layout(height=450)
            fig_lineas.update_xaxes(dtick=1)
            st.plotly_chart(fig_lineas, use_container_width=True)
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")

# --------------------------------------------------------------------------
# PESTAÑA: PANORAMA SOCIOECONÓMICO
# --------------------------------------------------------------------------
with tab_socioeconomico:
    st.subheader("Estudiantes y Promedio Definitivo por Comuna/Municipio de Origen (Top 15)")

    if "Comuna" in df_filtrado.columns:
        valores_no_validos = {"", "nan", "None", "0"}
        df_comuna = df_filtrado[["Comuna", "Documento", "Definitiva"]]
        df_comuna = df_comuna[~df_comuna["Comuna"].isin(valores_no_validos)]

        resumen_comuna = (
            df_comuna.groupby("Comuna", observed=True)
            .agg(Estudiantes=("Documento", "nunique"), Promedio=("Definitiva", "mean"))
            .reset_index()
            .sort_values("Estudiantes", ascending=False)
            .head(15)
        )

        if not resumen_comuna.empty:
            fig_comuna = px.bar(
                resumen_comuna,
                x="Estudiantes",
                y="Comuna",
                orientation="h",
                color="Promedio",
                color_continuous_scale="RdYlGn",
                labels={
                    "Estudiantes": "Estudiantes Únicos",
                    "Comuna": "Comuna / Municipio",
                    "Promedio": "Promedio Definitivo",
                },
            )
            fig_comuna.update_layout(yaxis={"categoryorder": "total ascending"}, height=500)
            st.plotly_chart(fig_comuna, use_container_width=True)
            st.caption(
                "El color de cada barra indica el promedio definitivo de esa comuna/municipio; "
                "el largo indica cuántos estudiantes únicos provienen de ahí."
            )
        else:
            st.info("No hay datos suficientes para mostrar este gráfico.")
    else:
        st.info("No hay datos suficientes para mostrar este gráfico.")

st.markdown("---")


# ==========================================================================
# 9. SECCIÓN DE VISTA PREVIA DE DATOS
# ==========================================================================
with st.expander("🗂️ Vista Previa de Datos Detallados"):
    columnas_vista_previa = [
        columna for columna in [
            "Año", "Semestre", "Nombres", "Apellidos", "Documento",
            "Programa", "Asignatura", "Grupo",
            "Docente_Completo",
            "Nota_1", "Nota_2", "Nota_3", "Nota_4", "Nota_5",
            "Definitiva", "Resultado",
        ]
        if columna in df_filtrado.columns
    ]

    st.dataframe(
        df_filtrado[columnas_vista_previa],
        use_container_width=True,
        height=400,
    )

    st.caption(f"Mostrando {len(df_filtrado):,} registros con {len(columnas_vista_previa)} columnas.")
