"""
Carga y preparación compartida de los datos de Desarrollo Curricular.

La usan los dos tableros (Tablero Principal y Tablero Docentes y Pensum)
para que ambos apliquen exactamente las mismas reglas de limpieza y
muestren las mismas cifras.
"""

import glob
import hashlib
import inspect
import os
import re
import unicodedata

import numpy as np
import pandas as pd
import streamlit as st

# Raíz del proyecto (este archivo está en <proyecto>/comun/). Las rutas se
# resuelven desde aquí para que funcione en cualquier equipo, sin depender
# de una ruta de Google Drive.
RUTA_PROYECTO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Carpeta donde están todos los archivos de desarrollo curricular.
RUTA_CARPETA = os.path.join(RUTA_PROYECTO, "Desarrollo Curricular")

# Patrones de nombre de archivo: "Desarrollo Curricular - AÑO(SEMESTRE).csv/.xlsx"
# Ejemplos: "Desarrollo Curricular - 2026(1).csv", "Desarrollo Curricular - 2024(2).xlsx"
# Los años más recientes se han venido entregando en Excel en vez de CSV.
PATRONES_ARCHIVOS = [
    "Desarrollo Curricular - *.csv",
    "Desarrollo Curricular - *.xlsx",
]

# Columnas numéricas clave que requieren limpieza y conversión
COLUMNAS_NUMERICAS = ["Definitiva", "Promedio_Acumulado", "Promedio_Credito", "Estrato"]

# Columnas de texto de baja/media cardinalidad que se guardan como
# 'category' en vez de texto plano. Con ~2.3M filas esto es crítico: cada
# valor repetido (ej. la misma Facultad en cientos de miles de filas) deja
# de ocupar un puntero de 8 bytes a un objeto Python por cada copia del
# DataFrame, y pasa a ocupar 1-2 bytes (código categórico). Reduce el uso
# de RAM varias veces y evita MemoryError al filtrar/copiar el DataFrame.
COLUMNAS_CATEGORIA = [
    "Año", "Semestre", "Periodo", "Sexo", "Tipo_documento", "SedeEstudiante",
    "Facultad_Grupo", "Programa", "Sede", "Asignatura", "Tipo_Curso",
    "Resultado", "Estado", "Anterior_Estado", "Categoria_Retencion", "Nivel",
    "Tipo_Matricula", "Barrio", "Comuna", "N_Comuna", "Docente_Completo",
    "Grupo", "Dia", "Bloque", "Aula", "Archivo_Origen",
    # IDs con cardinalidad muy por debajo del número de filas (ej. 85 mil
    # documentos distintos en 2.3 millones de filas): cada estudiante/grupo
    # se repite decenas de veces, así que "category" evita guardar el mismo
    # texto una y otra vez y acelera muchísimo los .nunique()/.isin() que
    # se usan en casi todos los KPIs y gráficos.
    "Documento", "Id_Grupo", "Documento_Docente", "Carnet", "Codigo_Asignatura",
]

# Caché en formato Parquet con los datos ya unidos y limpios. Leer este
# archivo es muchísimo más rápido que volver a parsear los CSV en cada
# arranque (columnar, comprimido y ya tipado). Se reconstruye solo si no
# existe o si algún CSV cambió después de la última conversión.
RUTA_CACHE_PARQUET = os.path.join(RUTA_PROYECTO, "cache_desarrollo_curricular.parquet")


def _buscar_archivos(ruta_carpeta: str, patrones_archivos: list) -> list:
    """Busca, para todos los patrones dados, los archivos de origen y los
    devuelve ordenados (uno por año/semestre, sea CSV o Excel)."""
    rutas = []
    for patron in patrones_archivos:
        rutas.extend(glob.glob(os.path.join(ruta_carpeta, patron)))
    return sorted(rutas)


def _leer_archivo(ruta_archivo: str):
    """
    Lee un archivo de desarrollo curricular sin importar si es CSV o Excel.

    Retorna
    -------
    tuple(pd.DataFrame, int)
        El DataFrame leído y la cantidad de líneas omitidas por errores
        de formato (0 si no se omitió ninguna; solo aplica a CSV).
    """
    if ruta_archivo.lower().endswith((".xlsx", ".xls")):
        return _leer_excel(ruta_archivo), 0
    return _leer_csv_robusto(ruta_archivo)


# Nombres de columna que cambiaron de los CSV históricos a los Excel más
# recientes (además del cambio general de espacio -> guion_bajo).
RENOMBRES_COLUMNAS_EXCEL = {
    "Estado_Matricula": "Estado",
}


def _normalizar_encabezados_excel(columnas) -> list:
    """Convierte los encabezados de un Excel ('Tipo documento') al mismo
    formato usado en los CSV históricos ('Tipo_documento'), incluyendo los
    pocos nombres que cambiaron por completo (ver RENOMBRES_COLUMNAS_EXCEL)."""
    nuevas_columnas = []
    for columna in columnas:
        nombre = str(columna).strip().replace(" ", "_")
        nombre = RENOMBRES_COLUMNAS_EXCEL.get(nombre, nombre)
        nuevas_columnas.append(nombre)
    return nuevas_columnas


def _leer_excel(ruta_archivo: str) -> pd.DataFrame:
    """
    Lee un archivo Excel de desarrollo curricular. A diferencia de los CSV,
    estos archivos traen una fila en blanco antes del encabezado real, así
    que se detecta esa fila buscando "Año"/"Semestre" en vez de asumir que
    el encabezado siempre está en la primera fila.
    """
    df_crudo = pd.read_excel(ruta_archivo, header=None)

    fila_header = 0
    for indice_fila in range(min(5, len(df_crudo))):
        valores = df_crudo.iloc[indice_fila].astype(str).str.strip().str.lower()
        if valores.isin(["año", "ano"]).any() and valores.isin(["semestre"]).any():
            fila_header = indice_fila
            break

    encabezados = df_crudo.iloc[fila_header]
    df = df_crudo.iloc[fila_header + 1:].reset_index(drop=True)
    df.columns = _normalizar_encabezados_excel(encabezados)
    return df


def _leer_csv_robusto(ruta_archivo: str):
    """
    Intenta leer el CSV probando separadores y codificaciones comunes,
    omitiendo líneas mal formadas en lugar de fallar por completo.

    Retorna
    -------
    tuple(pd.DataFrame, int)
        El DataFrame leído y la cantidad de líneas omitidas por errores
        de formato (0 si no se omitió ninguna).
    """
    separadores = [";", ","]
    codificaciones = ["utf-8-sig", "utf-8", "latin-1"]

    ultimo_error = None

    for codificacion in codificaciones:
        for separador in separadores:
            try:
                # Primero se intenta una lectura estricta (sin omitir nada)
                df = pd.read_csv(
                    ruta_archivo, sep=separador, encoding=codificacion,
                    low_memory=False,
                )
                # Si el separador no es el correcto, todo cae en 1 columna
                if df.shape[1] > 1:
                    return df, 0
            except Exception as error:
                ultimo_error = error

    # Si la lectura estricta falló con todos los separadores/codificaciones,
    # se reintenta permitiendo omitir líneas corruptas (motor 'python').
    for codificacion in codificaciones:
        for separador in separadores:
            try:
                filas_antes = _contar_lineas(ruta_archivo, codificacion)
                df = pd.read_csv(
                    ruta_archivo, sep=separador, encoding=codificacion,
                    engine="python", on_bad_lines="skip",
                )
                if df.shape[1] > 1:
                    filas_omitidas = max(filas_antes - 1 - len(df), 0)
                    return df, filas_omitidas
            except Exception as error:
                ultimo_error = error

    # Si nada funcionó, se propaga el último error encontrado
    raise ultimo_error


def _contar_lineas(ruta_archivo: str, codificacion: str) -> int:
    """Cuenta las líneas de un archivo de texto de forma segura."""
    try:
        with open(ruta_archivo, "r", encoding=codificacion, errors="ignore") as f:
            return sum(1 for _ in f)
    except Exception:
        return 0


def _extraer_año_semestre_de_nombre(nombre_archivo: str):
    """
    Extrae el año y el semestre a partir del nombre del archivo, con el
    formato 'Desarrollo Curricular - AÑO(SEMESTRE).csv'.

    Retorna
    -------
    tuple(str | None, str | None)
        Año y semestre como texto, o (None, None) si no coincide el patrón.
    """
    coincidencia = re.search(r"(\d{4})\((\d)\)", nombre_archivo)
    if coincidencia:
        return coincidencia.group(1), coincidencia.group(2)
    return None, None


def _clasificar_estado(valor) -> str:
    """
    Agrupa los ~10 valores crudos de la columna 'Estado' en categorías
    simples de retención. Usa coincidencia de subcadenas en minúsculas
    (sin depender de tildes) porque el mismo estado puede llegar con
    codificaciones ligeramente distintas entre archivos.
    """
    texto = str(valor).lower()
    if "cancel" in texto:
        return "Canceló Matrícula"
    if "perdi" in texto:
        return "Perdió el Programa"
    if "suspendi" in texto:
        return "Suspendió Matrícula"
    if "fallec" in texto:
        return "Fallecido"
    if "bajo rendimiento" in texto:
        return "Bajo Rendimiento"
    if "no matricul" in texto:
        return "No Matriculó Asignaturas"
    if "completo" in texto:
        return "Nivel Completo"
    if "incompleto" in texto:
        return "Nivel Incompleto"
    if "desconocido" in texto:
        return "Desconocido"
    return "Otro"


# Categorías de "Categoria_Retencion" que representan una salida efectiva
# del estudiante (deserción), usadas para la tasa de deserción y el
# desglose por facultad.
ESTADOS_RETIRO = {
    "Canceló Matrícula", "Perdió el Programa", "Suspendió Matrícula", "Fallecido",
}


# ==========================================================================
# 2. CARGA Y PREPROCESAMIENTO DE DATOS
# ==========================================================================
def _cache_esta_actualizado(ruta_cache: str, rutas_origen: list) -> bool:
    """Verifica si el Parquet de caché existe y es más nuevo que todos los
    archivos de origen (CSV o Excel)."""
    if not os.path.exists(ruta_cache):
        return False
    mtime_cache = os.path.getmtime(ruta_cache)
    return all(os.path.getmtime(ruta) <= mtime_cache for ruta in rutas_origen)


def _construir_datos_desde_csv(ruta_carpeta: str, patrones_archivos: list) -> pd.DataFrame:
    """
    Busca todos los archivos de desarrollo curricular (CSV o Excel) en la
    carpeta indicada (uno por año/semestre), los une en un solo DataFrame y
    aplica el preprocesamiento necesario para el análisis.

    Parámetros
    ----------
    ruta_carpeta : str
        Carpeta local donde están los archivos.
    patrones_archivos : list
        Patrones glob para encontrar los archivos (ej. "Desarrollo Curricular - *.csv").

    Retorna
    -------
    pd.DataFrame
        DataFrame combinado, limpio y listo para el análisis.
    """
    rutas_encontradas = _buscar_archivos(ruta_carpeta, patrones_archivos)

    if not rutas_encontradas:
        raise FileNotFoundError(
            f"No se encontraron archivos que coincidan con {patrones_archivos} "
            f"en la carpeta '{ruta_carpeta}'."
        )

    dataframes = []
    total_filas_omitidas = 0
    archivos_con_error = []

    for ruta_archivo in rutas_encontradas:
        nombre_archivo = os.path.basename(ruta_archivo)
        try:
            df_archivo, filas_omitidas = _leer_archivo(ruta_archivo)
        except Exception as error:
            archivos_con_error.append((nombre_archivo, str(error)))
            continue

        total_filas_omitidas += filas_omitidas

        # Si el archivo no trae Año/Semestre (o vienen vacíos), se infieren
        # a partir del nombre del archivo como respaldo.
        año_nombre, semestre_nombre = _extraer_año_semestre_de_nombre(nombre_archivo)
        if "Año" not in df_archivo.columns or df_archivo["Año"].isna().all():
            df_archivo["Año"] = año_nombre
        if "Semestre" not in df_archivo.columns or df_archivo["Semestre"].isna().all():
            df_archivo["Semestre"] = semestre_nombre

        # Columna de trazabilidad: de qué archivo vino cada registro
        df_archivo["Archivo_Origen"] = nombre_archivo

        dataframes.append(df_archivo)

    if archivos_con_error:
        detalle = "; ".join(f"{nombre} ({err})" for nombre, err in archivos_con_error)
        st.warning(f"⚠️ No se pudieron leer estos archivos y fueron omitidos: {detalle}")

    if not dataframes:
        raise ValueError("Ningún archivo pudo leerse correctamente.")

    # Unión de todos los años/semestres. sort=False conserva el orden de
    # columnas; si algún archivo tiene columnas distintas, las faltantes
    # quedan en NaN para las filas de los demás archivos.
    df = pd.concat(dataframes, ignore_index=True, sort=False)

    if total_filas_omitidas:
        st.warning(
            f"⚠️ Se omitieron {total_filas_omitidas} línea(s) en total por tener un "
            "formato inconsistente (por ejemplo, comas sin comillas dentro de "
            "un campo). Los datos válidos se cargaron con normalidad."
        )

    st.sidebar.caption(f"📁 {len(dataframes)} archivo(s) cargado(s) correctamente.")

    # --- Normalización de tipos mixtos entre archivos ---
    # Al unir archivos de distintos años, una misma columna (ej. "Documento",
    # "Carnet", "Codigo_Asignatura") puede venir como texto en unos archivos
    # y como número en otros. Esto rompe la serialización a Arrow que usa
    # Streamlit para mostrar las tablas. Se homogeniza cada columna de tipo
    # "object" convirtiendo sus valores no nulos a texto (dejando los nulos
    # intactos), para que toda la columna quede con un único tipo.
    for columna in df.columns:
        if df[columna].dtype == object:
            df[columna] = df[columna].apply(lambda valor: str(valor) if pd.notna(valor) else valor)

    # --- Limpieza de columnas numéricas con formato decimal latino ---
    for columna in COLUMNAS_NUMERICAS:
        if columna in df.columns:
            df[columna] = (
                df[columna]
                .astype(str)
                .str.replace(",", ".", regex=False)
                .str.strip()
            )
            df[columna] = pd.to_numeric(df[columna], errors="coerce")

    # --- Columna calculada: nombre completo del docente ---
    if "Nombres_Docente" in df.columns and "Apellidos_Docente" in df.columns:
        df["Docente_Completo"] = (
            df["Nombres_Docente"].fillna("").astype(str).str.strip()
            + " "
            + df["Apellidos_Docente"].fillna("").astype(str).str.strip()
        ).str.strip()
        df["Docente_Completo"] = df["Docente_Completo"].replace("", "Sin Asignar")

    # --- Normalización de columnas categóricas usadas en filtros y gráficos ---
    # Se incluye limpieza de saltos de línea embebidos (\r\n), que aparecen
    # en algunos valores de "Resultado" por campos multilínea mal cerrados
    # en el CSV origen y generan categorías duplicadas (ej. "Canceló" vs
    # "Canceló\r\n").
    columnas_categoricas = [
        "Año", "Semestre", "Facultad_Grupo", "Programa", "Asignatura", "Sexo",
        "Resultado", "Estado", "Anterior_Estado", "Tipo_Matricula", "Nivel", "Comuna",
    ]
    for columna in columnas_categoricas:
        if columna in df.columns:
            df[columna] = (
                df[columna].astype(str)
                .str.replace(r"[\r\n]+", "", regex=True)
                .str.strip()
            )

    # "None" como texto literal es un valor real que trae el origen para
    # registros sin resultado (no son nulos: ya se validó que no hay NaN
    # en esta columna). Se relabela para que sea claro en los gráficos.
    if "Resultado" in df.columns:
        df["Resultado"] = df["Resultado"].replace({"None": "Sin Resultado"})

    # --- Columna de periodo académico (Año-Semestre) para series de tiempo ---
    if "Año" in df.columns and "Semestre" in df.columns:
        df["Periodo"] = df["Año"] + "-" + df["Semestre"]

    # --- Categoría de retención derivada de "Estado" (ver ESTADOS_RETIRO) ---
    if "Estado" in df.columns:
        df["Categoria_Retencion"] = df["Estado"].apply(_clasificar_estado)

    # --- Reducción de memoria: ver COLUMNAS_CATEGORIA ---
    for columna in COLUMNAS_CATEGORIA:
        if columna in df.columns:
            df[columna] = df[columna].astype("category")

    return df


# Facultades cuyos grupos no se analizan. "Dirección de Extensión Académica"
# solo trae el programa "SILLAS VACIAS": estudiantes externos que ocupan
# cupos libres en grupos de otras facultades, no oferta propia.
FACULTADES_EXCLUIDAS = ["Dirección de Extensión Académica"]


def _excluir_registros_sin_clase(df: pd.DataFrame) -> pd.DataFrame:
    """
    Quita los registros que no corresponden a una clase dictada: grupo "0"
    o sin día, bloque ni aula. Son casi todos reconocimientos (homologación,
    transferencia, reingreso, cambio de pensum) y exámenes de suficiencia,
    que el origen asigna al docente con un cargo administrativo (jefe de
    programa, decano) aunque no tenga estudiantes en clase. Dejarlos inflaba
    las asignaturas y estudiantes de esos docentes y mezclaba notas
    reconocidas con notas obtenidas en clase.

    También quita los grupos de FACULTADES_EXCLUIDAS (ver esa constante).
    """
    def _vacio(columna: str) -> pd.Series:
        if columna not in df.columns:
            return pd.Series(True, index=df.index)
        texto = df[columna].astype(str).str.strip()
        return df[columna].isna() | texto.isin(["", "nan", "None", "NaN"])

    mascara_excluir = _vacio("Dia") & _vacio("Bloque") & _vacio("Aula")
    if "Grupo" in df.columns:
        mascara_excluir |= df["Grupo"].astype(str).str.strip().isin(["0", "0.0"])
    registros_sin_clase = int(mascara_excluir.sum())

    mascara_facultad = pd.Series(False, index=df.index)
    if "Facultad_Grupo" in df.columns:
        mascara_facultad = df["Facultad_Grupo"].astype(str).isin(FACULTADES_EXCLUIDAS)

    registros_facultad = int((mascara_facultad & ~mascara_excluir).sum())
    df = df[~(mascara_excluir | mascara_facultad)].reset_index(drop=True)
    df.attrs["registros_sin_clase_excluidos"] = registros_sin_clase
    df.attrs["registros_facultad_excluidos"] = registros_facultad
    return df


def _agregar_hora_inicio(df: pd.DataFrame) -> pd.DataFrame:
    """Agrega "Hora_Inicio" (entero 0-23) a partir de "Hora_Inicial", que el
    origen trae como texto mezclando formatos ("18" y "18.0"). Se calcula
    una sola vez al cargar para no convertir millones de textos en cada rerun."""
    if "Hora_Inicial" in df.columns:
        df["Hora_Inicio"] = pd.to_numeric(df["Hora_Inicial"], errors="coerce").astype("Int8")
    return df


# Bloques que también se tratan como virtuales aunque su nombre no lo diga.
# "AMV" corresponde a la sede "A DISTANCIA".
BLOQUES_VIRTUALES = ["AMV"]


def _marcar_virtuales(df: pd.DataFrame) -> pd.DataFrame:
    """Agrega "Es_Virtual": True si la sede, el bloque, el aula, el programa
    o la asignatura dicen "virtual" (ej. sede "VIRTUAL", aula "Virtual 5",
    "GESTIÓN ADMINISTRATIVA - VIRTUAL", "CALCULO INTEGRAL-VIRTUAL"), o si el
    bloque está en BLOQUES_VIRTUALES. Las clases virtuales tienen horarios
    que no reflejan una clase presencial (muchas empiezan de madrugada), así
    que se pueden excluir desde el panel.
    Se opera sobre las categorías y no fila por fila: son pocas y es mucho
    más rápido en millones de registros."""
    es_virtual = pd.Series(False, index=df.index)
    for columna in ["Sede", "Bloque", "Aula", "Programa", "Asignatura"]:
        if columna in df.columns:
            columna_categorica = df[columna].astype("category")
            categorias_virtuales = [
                c for c in columna_categorica.cat.categories
                if "VIRTUAL" in str(c).upper()
                or (columna == "Bloque" and str(c).strip() in BLOQUES_VIRTUALES)
            ]
            es_virtual |= columna_categorica.isin(categorias_virtuales)
    df["Es_Virtual"] = es_virtual
    return df


# Resultados y tipos de curso cuya "Definitiva" no es una nota obtenida en
# clase: las cancelaciones y "Condicion Especial" vienen con 0, los
# registros sin resultado aún no tienen nota final, y el nivelatorio se
# califica como aprobado/no aprobado (siempre 0 en Definitiva). "Reprobó
# Inasistencia" NO está aquí: su 0 es una reprobación real.
RESULTADOS_SIN_NOTA = ["Canceló", "Condicion Especial", "Sin Resultado", "nan", "None"]
TIPOS_CURSO_SIN_NOTA = ["NIVELATORIO"]
# "ASESORÍA TRABAJO DE GRADO" es un acompañamiento: el 71% de sus registros
# tiene 0 con resultado "Evaluación Incompleta". Los demás "TRABAJO DE
# GRADO..." sí traen notas reales y se conservan.
ASIGNATURAS_SIN_NOTA = ["ASESORÍA TRABAJO DE GRADO"]


def _anular_notas_sin_calificacion(df: pd.DataFrame) -> pd.DataFrame:
    """Deja "Definitiva" vacía (NaN) en los registros de RESULTADOS_SIN_NOTA,
    TIPOS_CURSO_SIN_NOTA y ASIGNATURAS_SIN_NOTA, y en los grupos donde todas
    las notas son 0 (grupos sin notas cargadas). Los registros se conservan
    (cuentan para matrículas, deserción y distribución de resultados), pero
    ya no bajan los promedios ni la tasa de aprobación con ceros que no son
    calificaciones."""
    if "Definitiva" not in df.columns:
        return df

    sin_nota = pd.Series(False, index=df.index)
    if "Resultado" in df.columns:
        sin_nota |= df["Resultado"].isna() | df["Resultado"].astype(str).isin(RESULTADOS_SIN_NOTA)
    if "Tipo_Curso" in df.columns:
        sin_nota |= df["Tipo_Curso"].astype(str).isin(TIPOS_CURSO_SIN_NOTA)
    if "Asignatura" in df.columns:
        sin_nota |= df["Asignatura"].astype(str).isin(ASIGNATURAS_SIN_NOTA)
    df.loc[sin_nota, "Definitiva"] = np.nan

    # Se evalúa después del paso anterior para ignorar las notas ya vaciadas:
    # un grupo con solo cancelaciones y ceros también cuenta como grupo en 0.
    if "Id_Grupo" in df.columns:
        nota_maxima_grupo = df.groupby("Id_Grupo", observed=True)["Definitiva"].transform("max")
        grupo_en_cero = nota_maxima_grupo == 0
        df.loc[grupo_en_cero, "Definitiva"] = np.nan
        sin_nota |= grupo_en_cero

    df.attrs["registros_sin_nota"] = int(sin_nota.sum())
    return df


def _clave_nombre(texto) -> str:
    """Clave para comparar nombres sin importar tildes, mayúsculas, puntos
    ni espacios repetidos ("ÁLGEBRA LINEAL" == "ALGEBRA  LINEAL")."""
    sin_tildes = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.upper().replace(".", " ").split())


def _unificar_nombres(df: pd.DataFrame, columnas=("Asignatura", "Docente_Completo")) -> pd.DataFrame:
    """Une las variantes de escritura de un mismo nombre (con y sin tilde,
    espacios dobles) bajo la variante más frecuente, para que no aparezcan
    como asignaturas o docentes distintos en filtros y rankings."""
    for columna in columnas:
        if columna not in df.columns:
            continue
        frecuencias = df[columna].value_counts()
        canonico = {}
        for nombre in frecuencias.index:  # de la más frecuente a la menos
            canonico.setdefault(_clave_nombre(nombre), nombre)
        reemplazos = {
            nombre: canonico[_clave_nombre(nombre)]
            for nombre in frecuencias.index
            if canonico[_clave_nombre(nombre)] != nombre
        }
        if reemplazos:
            df[columna] = df[columna].astype(str).replace(reemplazos).astype("category")
    return df


def _marcar_cancelaciones(df: pd.DataFrame) -> pd.DataFrame:
    """
    Separa las cancelaciones de asignatura en dos columnas booleanas:

    - "Cancelacion_Total": el estudiante canceló TODAS sus asignaturas ese
      semestre (retiro por razones económicas, laborales, personales...).
      No dice nada del docente de cada materia.
    - "Cancelacion_Selectiva": canceló esa asignatura pero siguió con otras.
      Esta sí es un indicador del curso/docente.

    Se calcula al cargar, sobre todos los datos, porque saber si un
    estudiante canceló "todo" requiere ver todas sus materias del semestre,
    no solo las que queden tras los filtros del panel.
    """
    columnas = {"Resultado", "Documento", "Año", "Semestre"}
    if not columnas.issubset(df.columns):
        df["Cancelacion_Selectiva"] = False
        df["Cancelacion_Total"] = False
        return df

    cancelo = df["Resultado"] == "Canceló"
    cancelo_todo_el_semestre = cancelo.groupby(
        [df["Documento"], df["Año"], df["Semestre"]], observed=True
    ).transform("all")
    df["Cancelacion_Selectiva"] = cancelo & ~cancelo_todo_el_semestre
    df["Cancelacion_Total"] = cancelo & cancelo_todo_el_semestre
    return df


def _preparar_para_analisis(df: pd.DataFrame) -> pd.DataFrame:
    """Pasos que se aplican sobre los datos ya limpios (del caché Parquet o
    recién construidos). Van aparte del caché para poder cambiarlos sin
    reconstruirlo."""
    df = _excluir_registros_sin_clase(df)
    df = _agregar_hora_inicio(df)
    df = _marcar_virtuales(df)
    df = _unificar_nombres(df)  # antes de anular notas, que compara nombres de asignatura
    df = _marcar_cancelaciones(df)
    df = _anular_notas_sin_calificacion(df)
    return df


def _huella_preparacion() -> str:
    """Huella del código y las constantes de _preparar_para_analisis.
    st.cache_data solo se invalida cuando cambia el código de la propia
    función cacheada, no el de las funciones que llama: sin esta huella, al
    modificar un paso de preparación la app seguía usando datos viejos."""
    funciones = [
        _preparar_para_analisis, _excluir_registros_sin_clase, _agregar_hora_inicio,
        _marcar_virtuales, _clave_nombre, _unificar_nombres, _marcar_cancelaciones,
        _anular_notas_sin_calificacion,
    ]
    constantes = [
        FACULTADES_EXCLUIDAS, BLOQUES_VIRTUALES, RESULTADOS_SIN_NOTA,
        TIPOS_CURSO_SIN_NOTA, ASIGNATURAS_SIN_NOTA,
    ]
    texto = "".join(inspect.getsource(funcion) for funcion in funciones) + repr(constantes)
    return hashlib.md5(texto.encode("utf-8")).hexdigest()


# Columnas que lee _preparar_para_analisis. Cuando se piden solo algunas
# columnas (ver cargar_datos), se leen también estas para que las reglas
# de preparación se apliquen igual que con los datos completos.
COLUMNAS_PREPARACION = [
    "Año", "Semestre", "Documento", "Id_Grupo", "Grupo", "Dia", "Bloque", "Aula",
    "Sede", "Facultad_Grupo", "Programa", "Asignatura", "Tipo_Curso", "Docente_Completo",
    "Resultado", "Definitiva", "Hora_Inicial",
]


def huella_preparacion() -> str:
    """Versión pública de _huella_preparacion, para quien guarde resultados
    derivados de estos datos y necesite saber cuándo invalidarlos."""
    return _huella_preparacion()


def construir_datos_preparados(columnas=None) -> pd.DataFrame:
    """
    Devuelve el DataFrame combinado, limpio y preparado, SIN caché de
    Streamlit (para scripts que generan resúmenes y no deben dejar los
    millones de filas en memoria). Usa el caché Parquet cuando está
    disponible y actualizado; si no existe o algún archivo de origen es más
    reciente, lo reconstruye desde los archivos (más lento, mismo pipeline
    de limpieza) y lo guarda para las próximas ejecuciones.
    """
    rutas_origen = _buscar_archivos(RUTA_CARPETA, PATRONES_ARCHIVOS)

    # El caché Parquet guarda los datos completos; la exclusión de registros
    # sin clase se aplica al leer, para poder cambiar la regla sin reconstruirlo.
    if rutas_origen and _cache_esta_actualizado(RUTA_CACHE_PARQUET, rutas_origen):
        columnas_a_leer = None
        if columnas is not None:
            columnas_a_leer = list(dict.fromkeys(list(columnas) + COLUMNAS_PREPARACION))
        df = pd.read_parquet(RUTA_CACHE_PARQUET, columns=columnas_a_leer)
    else:
        df = _construir_datos_desde_csv(RUTA_CARPETA, PATRONES_ARCHIVOS)
        try:
            df.to_parquet(RUTA_CACHE_PARQUET, index=False)
        except Exception as error:
            st.warning(f"⚠️ No se pudo guardar el caché Parquet ({error}). Se continúa sin caché.")

    df = _preparar_para_analisis(df)
    if columnas is not None:
        df = df[[c for c in columnas if c in df.columns]]
    return df


@st.cache_data(show_spinner="Cargando datos académicos...")
def _cargar_datos_cacheado(columnas, huella_preparacion: str) -> pd.DataFrame:
    """`huella_preparacion` no se usa dentro: solo forma parte de la clave
    del caché de Streamlit (ver _huella_preparacion)."""
    return construir_datos_preparados(columnas)


def cargar_datos(columnas=None) -> pd.DataFrame:
    """
    Datos de Desarrollo Curricular limpios y preparados (ver
    _preparar_para_analisis), cacheados por Streamlit.

    `columnas`: lista opcional de columnas a devolver. Leer solo las
    necesarias ahorra bastante RAM con ~2.3M filas; las reglas de
    preparación se aplican igual (ver COLUMNAS_PREPARACION).
    """
    columnas = tuple(columnas) if columnas is not None else None
    return _cargar_datos_cacheado(columnas, _huella_preparacion())
