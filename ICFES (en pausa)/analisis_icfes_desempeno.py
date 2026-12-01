"""
Análisis exploratorio: ¿los puntajes ICFES (Inscritos) se relacionan con el
desempeño académico real (Desarrollo Curricular)?

Cruza, por estudiante (Documento), los puntajes ICFES por materia con el
promedio acumulado, la tasa de aprobación y si el estudiante desertó en
algún momento. Imprime una tabla de correlaciones y guarda dos gráficos.
"""
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

RUTA_BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_INSCRITOS = os.path.join(RUTA_BASE, "Inscritos", "cache_inscritos_limpio.parquet")
# El caché de Desarrollo Curricular está en la raíz del proyecto (carpeta padre).
RUTA_DESARROLLO = os.path.join(os.path.dirname(RUTA_BASE), "cache_desarrollo_curricular.parquet")
RUTA_SALIDA_GRAFICOS = RUTA_BASE

# Puntajes ICFES por materia (escala 0-100; 0 significa "no presentó" y se
# trata como dato faltante, no como una nota real).
COLUMNAS_PUNTAJE = [
    "Puntaje Biologia", "Puntaje Matematica", "Puntaje Filosofia",
    "Puntaje Fisica", "Puntaje Historia", "Puntaje Quimica",
    "Puntaje Lenguaje", "Puntaje Geografia", "Puntaje Ingles",
]

ESTADOS_RETIRO = {
    "Canceló Matrícula", "Perdió el Programa", "Suspendió Matrícula", "Fallecido",
}

# Paleta (ver skill de dataviz): secuencial azul, tinta y grilla del sistema.
AZUL_500 = "#256abf"
AZUL_300 = "#6da7ec"
TINTA_PRIMARIA = "#0b0b0b"
TINTA_SECUNDARIA = "#52514e"
GRILLA = "#e1e0d9"
SUPERFICIE = "#fcfcfb"
RAMPA_SECUENCIAL = ["#9ec5f4", "#5598e7", "#256abf", "#0d366b"]


def _limpiar_puntajes(df: pd.DataFrame) -> pd.DataFrame:
    """0 = no presentó la materia (dato faltante). Valores > 100 son errores
    de captura (la escala ICFES por materia va de 0 a 100) y también se
    descartan."""
    df = df.copy()
    for columna in COLUMNAS_PUNTAJE:
        df[columna] = pd.to_numeric(df[columna], errors="coerce")
        df.loc[(df[columna] <= 0) | (df[columna] > 100), columna] = np.nan
    return df


def _agregar_inscritos_por_estudiante() -> pd.DataFrame:
    columnas = ["Documento"] + COLUMNAS_PUNTAJE
    df = pd.read_parquet(RUTA_INSCRITOS, columns=columnas)
    df = _limpiar_puntajes(df)
    # Un estudiante puede aparecer varias veces (reinscripciones); el ICFES
    # es el mismo examen, así que se toma la mediana por si hay pequeñas
    # inconsistencias entre registros.
    df_estudiante = df.groupby("Documento", as_index=False)[COLUMNAS_PUNTAJE].median()
    df_estudiante["ICFES_Promedio"] = df_estudiante[COLUMNAS_PUNTAJE].mean(axis=1, skipna=True)
    return df_estudiante


def _agregar_desarrollo_por_estudiante() -> pd.DataFrame:
    columnas = ["Documento", "Definitiva", "Promedio_Acumulado", "Categoria_Retencion"]
    df = pd.read_parquet(RUTA_DESARROLLO, columns=columnas)
    df["Documento"] = df["Documento"].astype(str).str.strip()

    resumen = df.groupby("Documento").agg(
        Promedio_Acumulado_Final=("Promedio_Acumulado", "max"),
        Tasa_Aprobacion=("Definitiva", lambda s: (s.dropna() >= 3.0).mean() * 100 if s.notna().any() else np.nan),
    )
    deserto = df.groupby("Documento")["Categoria_Retencion"].apply(
        lambda s: s.isin(ESTADOS_RETIRO).any()
    )
    resumen["Deserto"] = deserto
    return resumen.reset_index()


def _correlaciones(df: pd.DataFrame) -> pd.DataFrame:
    filas = []
    for columna in COLUMNAS_PUNTAJE + ["ICFES_Promedio"]:
        validos = df[[columna, "Promedio_Acumulado_Final", "Tasa_Aprobacion"]].dropna()
        if len(validos) < 30:
            continue
        r_promedio = validos[columna].corr(validos["Promedio_Acumulado_Final"])
        r_aprobacion = validos[columna].corr(validos["Tasa_Aprobacion"])
        filas.append({
            "Materia": columna.replace("Puntaje ", ""),
            "n": len(validos),
            "r vs Promedio_Acumulado": round(r_promedio, 3),
            "r vs Tasa_Aprobacion": round(r_aprobacion, 3),
        })
    return pd.DataFrame(filas).sort_values("r vs Promedio_Acumulado", ascending=False)


def _grafico_dispersión(df: pd.DataFrame):
    validos = df[["ICFES_Promedio", "Promedio_Acumulado_Final"]].dropna()

    fig, ax = plt.subplots(figsize=(7, 5), facecolor=SUPERFICIE)
    ax.set_facecolor(SUPERFICIE)

    hb = ax.hexbin(
        validos["ICFES_Promedio"], validos["Promedio_Acumulado_Final"],
        gridsize=40, cmap=_cmap_secuencial(), mincnt=1, linewidths=0,
    )

    # Línea de tendencia simple (regresión lineal de 1er grado)
    coef = np.polyfit(validos["ICFES_Promedio"], validos["Promedio_Acumulado_Final"], 1)
    x_linea = np.linspace(validos["ICFES_Promedio"].min(), validos["ICFES_Promedio"].max(), 100)
    ax.plot(x_linea, np.polyval(coef, x_linea), color=TINTA_PRIMARIA, linewidth=2)

    ax.set_xlabel("Puntaje ICFES promedio (0-100)", color=TINTA_SECUNDARIA)
    ax.set_ylabel("Promedio acumulado final", color=TINTA_SECUNDARIA)
    ax.set_title("ICFES promedio vs. desempeño académico, por estudiante", color=TINTA_PRIMARIA, loc="left")
    ax.grid(True, color=GRILLA, linewidth=0.8)
    ax.set_axisbelow(True)
    for spine in ["top", "right"]:
        ax.spines[spine].set_visible(False)
    for spine in ["left", "bottom"]:
        ax.spines[spine].set_color(GRILLA)

    cbar = fig.colorbar(hb, ax=ax)
    cbar.set_label("Cantidad de estudiantes", color=TINTA_SECUNDARIA)

    ruta = os.path.join(RUTA_SALIDA_GRAFICOS, "icfes_vs_promedio_acumulado.png")
    fig.tight_layout()
    fig.savefig(ruta, dpi=150)
    plt.close(fig)
    return ruta


def _cmap_secuencial():
    from matplotlib.colors import LinearSegmentedColormap
    return LinearSegmentedColormap.from_list("secuencial_azul", RAMPA_SECUENCIAL)


def _grafico_desercion_por_cuartil(df: pd.DataFrame):
    validos = df[["ICFES_Promedio", "Deserto"]].dropna(subset=["ICFES_Promedio"])
    validos = validos.copy()
    validos["Cuartil"] = pd.qcut(validos["ICFES_Promedio"], 4, labels=["Q1 (más bajo)", "Q2", "Q3", "Q4 (más alto)"])

    tasa_por_cuartil = validos.groupby("Cuartil", observed=True)["Deserto"].mean() * 100

    fig, ax = plt.subplots(figsize=(6, 4.5), facecolor=SUPERFICIE)
    ax.set_facecolor(SUPERFICIE)
    barras = ax.bar(tasa_por_cuartil.index.astype(str), tasa_por_cuartil.values, color=RAMPA_SECUENCIAL, width=0.6)

    for barra, valor in zip(barras, tasa_por_cuartil.values):
        ax.text(barra.get_x() + barra.get_width() / 2, valor + 0.5, f"{valor:.1f}%",
                ha="center", color=TINTA_PRIMARIA, fontsize=10)

    ax.set_ylabel("Tasa de deserción (%)", color=TINTA_SECUNDARIA)
    ax.set_title("Deserción por cuartil de puntaje ICFES", color=TINTA_PRIMARIA, loc="left")
    ax.grid(True, axis="y", color=GRILLA, linewidth=0.8)
    ax.set_axisbelow(True)
    for spine in ["top", "right"]:
        ax.spines[spine].set_visible(False)
    for spine in ["left", "bottom"]:
        ax.spines[spine].set_color(GRILLA)
    ax.tick_params(colors=TINTA_SECUNDARIA)

    ruta = os.path.join(RUTA_SALIDA_GRAFICOS, "desercion_por_cuartil_icfes.png")
    fig.tight_layout()
    fig.savefig(ruta, dpi=150)
    plt.close(fig)
    return ruta, tasa_por_cuartil


def main():
    print("Agregando Inscritos (ICFES) por estudiante...")
    df_icfes = _agregar_inscritos_por_estudiante()
    print(f"  {len(df_icfes):,} estudiantes con datos ICFES.")

    print("Agregando Desarrollo Curricular por estudiante...")
    df_desempeno = _agregar_desarrollo_por_estudiante()
    print(f"  {len(df_desempeno):,} estudiantes con historial académico.")

    df = df_icfes.merge(df_desempeno, on="Documento", how="inner")
    print(f"Estudiantes cruzados (ICFES + desempeño): {len(df):,}")
    print()

    print("=== Correlación de Pearson: puntaje ICFES vs. desempeño ===")
    tabla_correlaciones = _correlaciones(df)
    print(tabla_correlaciones.to_string(index=False))
    print()

    ruta_dispersión = _grafico_dispersión(df)
    print(f"Gráfico guardado: {ruta_dispersión}")

    ruta_cuartiles, tasa_por_cuartil = _grafico_desercion_por_cuartil(df)
    print()
    print("=== Deserción por cuartil de ICFES ===")
    print(tasa_por_cuartil.round(1).to_string())
    print(f"Gráfico guardado: {ruta_cuartiles}")


if __name__ == "__main__":
    main()
