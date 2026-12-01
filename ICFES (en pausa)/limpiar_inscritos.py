"""
Limpieza de la fuente de datos "Inscritos" (admisiones/ICFES).

Une todos los períodos de la carpeta 'Inscritos', los cruza por Documento
contra los estudiantes que sí aparecen en Desarrollo Curricular (en
cualquier año/semestre, no solo el de inscripción) y guarda el resultado
consolidado en Parquet y CSV.

Nota: se guarda en CSV (no Excel) porque escribir ~360k filas con openpyxl
consume bastante RAM y, en equipos con poca memoria libre, el proceso puede
morir a mitad de la escritura dejando un .xlsx corrupto. CSV se escribe en
streaming (memoria constante) y Excel lo abre sin problema igual.
"""
import glob
import os
import re

import pandas as pd

RUTA_BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_INSCRITOS = os.path.join(RUTA_BASE, "Inscritos")
# El caché de Desarrollo Curricular está en la raíz del proyecto (carpeta padre).
RUTA_CACHE_DESARROLLO = os.path.join(os.path.dirname(RUTA_BASE), "cache_desarrollo_curricular.parquet")
RUTA_SALIDA_PARQUET = os.path.join(RUTA_INSCRITOS, "cache_inscritos_limpio.parquet")
RUTA_SALIDA_CSV = os.path.join(RUTA_INSCRITOS, "Inscritos - Limpio (todos los periodos).csv")


def _extraer_año_semestre(nombre_archivo: str):
    coincidencia = re.search(r"(\d{4})\((\d)\)", nombre_archivo)
    if coincidencia:
        return coincidencia.group(1), coincidencia.group(2)
    return None, None


def _limpiar_documento(valor) -> str:
    """Normaliza un valor de documento a texto, sin decimales ni espacios,
    para poder cruzarlo con el 'Documento' (texto) de Desarrollo Curricular."""
    if pd.isna(valor):
        return None
    texto = str(valor).strip()
    if texto.endswith(".0"):
        texto = texto[:-2]
    return texto


def main():
    print("Cargando documentos válidos desde Desarrollo Curricular...")
    df_desarrollo = pd.read_parquet(RUTA_CACHE_DESARROLLO, columns=["Documento"])
    documentos_validos = set(
        df_desarrollo["Documento"].dropna().astype(str).str.strip()
    )
    print(f"  {len(documentos_validos):,} documentos únicos encontrados.")

    rutas = sorted(glob.glob(os.path.join(RUTA_INSCRITOS, "Inscritos - *.xlsx")))
    print(f"Encontrados {len(rutas)} archivos de Inscritos.")

    dataframes = []
    for ruta in rutas:
        nombre = os.path.basename(ruta)
        print(f"  Leyendo {nombre}...", flush=True)
        df = pd.read_excel(ruta)

        if "Documento" not in df.columns:
            print(f"    ⚠️ Se omite: no tiene columna 'Documento'.")
            continue

        año, semestre = _extraer_año_semestre(nombre)
        if "Ano" in df.columns:
            df = df.rename(columns={"Ano": "Año"})
        if "Año" not in df.columns or df["Año"].isna().all():
            df["Año"] = año
        df["Año"] = df["Año"].astype(str).str.strip()
        df["Semestre"] = semestre
        df["Archivo_Origen"] = nombre

        dataframes.append(df)

    df_todos = pd.concat(dataframes, ignore_index=True, sort=False)
    total_inscritos = len(df_todos)
    print(f"Total inscritos (todos los períodos, sin cruzar): {total_inscritos:,}")

    df_todos["Documento"] = df_todos["Documento"].apply(_limpiar_documento)
    df_limpio = df_todos[df_todos["Documento"].isin(documentos_validos)].reset_index(drop=True)

    print(
        f"Inscritos que sí aparecen en Desarrollo Curricular: {len(df_limpio):,} "
        f"({len(df_limpio) / total_inscritos * 100:.1f}% del total)"
    )

    df_limpio.to_parquet(RUTA_SALIDA_PARQUET, index=False)
    print(f"Guardado: {RUTA_SALIDA_PARQUET}")

    df_limpio.to_csv(RUTA_SALIDA_CSV, index=False, encoding="utf-8-sig")
    print(f"Guardado: {RUTA_SALIDA_CSV}")


if __name__ == "__main__":
    main()
