"""
Organiza las fuentes de datos del tablero de Grupo Docente y Pensum:

- 'Grupo Docente' (18 CSV, uno por año/semestre) -> un solo Parquet.
- 'Pensum - Plan de estudio.xlsx' (una hoja) -> un solo Parquet.

Se guardan junto a este script para que el futuro app.py de este tablero
los lea rápido, sin volver a tocar los CSV/Excel originales.
"""
import glob
import os
import re

import pandas as pd

RUTA_TABLERO = os.path.dirname(os.path.abspath(__file__))
RUTA_PROYECTO = os.path.dirname(RUTA_TABLERO)

RUTA_GRUPO_DOCENTE = os.path.join(RUTA_PROYECTO, "Grupo Docente")
RUTA_PENSUM_XLSX = os.path.join(RUTA_PROYECTO, "Pensum - Plan de estudio.xlsx")

RUTA_SALIDA_GRUPO_DOCENTE = os.path.join(RUTA_TABLERO, "cache_grupo_docente.parquet")
RUTA_SALIDA_PENSUM = os.path.join(RUTA_TABLERO, "cache_pensum.parquet")


def _extraer_año_semestre(nombre_archivo: str):
    coincidencia = re.search(r"(\d{4})\((\d)\)", nombre_archivo)
    if coincidencia:
        return coincidencia.group(1), coincidencia.group(2)
    return None, None


def organizar_grupo_docente():
    rutas = sorted(glob.glob(os.path.join(RUTA_GRUPO_DOCENTE, "Grupo Docente *.csv")))
    print(f"Grupo Docente: {len(rutas)} archivos encontrados.")

    dataframes = []
    for ruta in rutas:
        nombre = os.path.basename(ruta)
        print(f"  Leyendo {nombre}...", flush=True)
        df = pd.read_csv(ruta, sep=",", encoding="utf-8-sig", low_memory=False)

        if "Ano" in df.columns:
            df = df.rename(columns={"Ano": "Año"})

        año, semestre = _extraer_año_semestre(nombre)
        if "Año" not in df.columns or df["Año"].isna().all():
            df["Año"] = año
        df["Año"] = df["Año"].astype(str).str.strip()
        df["Semestre"] = semestre
        df["Archivo_Origen"] = nombre

        dataframes.append(df)

    df_todos = pd.concat(dataframes, ignore_index=True, sort=False)
    print(f"  Total filas: {len(df_todos):,}")

    # Una misma columna puede venir como texto en unos archivos y como
    # número en otros (ej. "DocumentoDocente" con o sin prefijo). Se
    # homogeniza cada columna "object" a texto para que Parquet no falle.
    for columna in df_todos.columns:
        if df_todos[columna].dtype == object:
            df_todos[columna] = df_todos[columna].apply(
                lambda valor: str(valor) if pd.notna(valor) else valor
            )

    df_todos.to_parquet(RUTA_SALIDA_GRUPO_DOCENTE, index=False)
    print(f"  Guardado: {RUTA_SALIDA_GRUPO_DOCENTE}")


def organizar_pensum():
    print("Pensum: leyendo Excel...")
    df = pd.read_excel(RUTA_PENSUM_XLSX)

    df.columns = [str(c).strip().replace(" ", "_") for c in df.columns]

    print(f"  Total filas: {len(df):,}")
    df.to_parquet(RUTA_SALIDA_PENSUM, index=False)
    print(f"  Guardado: {RUTA_SALIDA_PENSUM}")


def main():
    organizar_grupo_docente()
    print()
    organizar_pensum()


if __name__ == "__main__":
    main()
