"""
Estimación de la demanda de cada asignatura para la programación académica
del período siguiente (sin Streamlit, para poder probarla por separado).

Proceso que sigue el jefe de programa:
1. Se toman los estudiantes del programa matriculados en el semestre base
   (el último con datos) que no cancelaron todo. Las asignaturas
   reconocidas (grupo 0: homologación, transferencia, cambio de pensum...)
   cuentan como aprobadas, pero no como matrículas que ocupan un grupo.
2. Se asume que aprueban todo lo que cursaron en el semestre base.
3. Una asignatura recibe a quienes, con eso, completan sus prerrequisitos
   y aún no la han aprobado ("Llegan"). Se usa el historial completo: si
   una materia pide dos prerrequisitos y uno se aprobó antes, también
   cuenta. Quienes ya cumplían los prerrequisitos antes del semestre base
   y aún no la ven se cuentan aparte ("Pendientes").
4. Grupos sugeridos = demanda / cupo por grupo, redondeado hacia arriba.

Estimación ajustada (la que usa el tablero por defecto): en vez de suponer
que todos aprueban, cada estudiante que "llega" pesa según la tasa
histórica de aprobación de los prerrequisitos que cursa; se suman quienes
reprueban la asignatura en el semestre base ("Repiten") y los estudiantes
nuevos en el programa ("Ingresan": en las ingenierías, sobre todo quienes
vienen de las tecnologías). Las asignaturas sin prerrequisitos en la
versión vigente se estiman con lo matriculado en el semestre base.
Contrastado con 2024-2 -> 2025-1 y 2025-1 -> 2025-2 en 9 programas, el
error por asignatura bajó de 35-77 % (todos aprueban, referencia del año
anterior) a 13-59 %.

Los correquisitos no se exigen (se pueden ver en el mismo semestre). Las
electivas se cumplen con cualquiera de sus asignaturas asociadas.
"""
import math

import duckdb
import pandas as pd

CLAVE = ["Documento", "Codigo_Asignatura"]


def numero_periodo(anio, semestre) -> int:
    return int(anio) * 10 + int(semestre)


def periodo_siguiente(anio: str, semestre: str) -> tuple:
    return (anio, "2") if str(semestre) == "1" else (str(int(anio) + 1), "1")


def leer_historial(ruta_historial: str, programas: list) -> pd.DataFrame:
    """Historial de los estudiantes de los programas dados (todas las
    variantes de escritura de un mismo programa). DuckDB filtra al leer,
    así no se cargan los 2M de filas de todos los programas."""
    consulta = "SELECT * FROM read_parquet(?) WHERE Programa IN (SELECT unnest(?))"
    return duckdb.execute(consulta, [ruta_historial.replace("\\", "/"), list(programas)]).df()


def requisitos(df_pensum_programa: pd.DataFrame) -> pd.DataFrame:
    """Una fila por (versión, asignatura, prerrequisito)."""
    req = df_pensum_programa[df_pensum_programa["Pre_Correquisito"] == "Prerrequisito"]
    return (
        req[["Id_Pensum", "Codigo_Asignatura", "Codigo_Asignatura_Pre_Correquisio"]]
        .rename(columns={"Codigo_Asignatura_Pre_Correquisio": "Prerrequisito"})
        .dropna()
        .drop_duplicates()
    )


def mapa_electivas(df_pensum_programa: pd.DataFrame) -> pd.DataFrame:
    """Asignatura asociada (la que el estudiante matricula) -> asignatura
    del pensum que cumple: opciones de electiva ('Fundamentos de
    Blockchain' -> 'Electiva I') o equivalencias entre versiones (CDX14 ->
    CDO14 'Cálculo diferencial' en versiones antiguas)."""
    return (
        df_pensum_programa[["Codigo_Asignatura_Asociada", "Codigo_Asignatura"]]
        .dropna()
        .drop_duplicates()
        .rename(columns={"Codigo_Asignatura_Asociada": "Asociada"})
    )


def _con_electivas(cursadas: pd.DataFrame, electivas: pd.DataFrame) -> pd.DataFrame:
    """Agrega la asignatura del pensum que cumple cada asociada cursada."""
    equivalentes = cursadas.merge(electivas, left_on="Codigo_Asignatura", right_on="Asociada",
                                  suffixes=("_cursada", ""))[CLAVE]
    return pd.concat([cursadas[CLAVE], equivalentes]).drop_duplicates()


def version_por_estudiante(cursadas: pd.DataFrame, df_pensum_programa: pd.DataFrame) -> pd.DataFrame:
    """Documento -> Id_Pensum: la versión del pensum del estudiante, según
    las asignaturas que ha cursado. Primero cuentan las asignaturas
    EXCLUSIVAS de cada versión (las compartidas no distinguen); luego el
    total de coincidencias; y en empate, la más reciente (los admitidos
    nuevos, que solo han visto materias comunes, entran a la última).
    Sin esto, en programas con varias versiones vigentes un estudiante de
    la versión anterior se contaba también para asignaturas de la nueva
    que nunca va a ver (en Ingeniería Biomédica la demanda se duplicaba)."""
    codigos_version = df_pensum_programa[["Id_Pensum", "Codigo_Asignatura"]].drop_duplicates()
    versiones_por_codigo = codigos_version.groupby("Codigo_Asignatura")["Id_Pensum"].transform("nunique")
    codigos_version = codigos_version.assign(Exclusiva=versiones_por_codigo == 1)
    coincidencias = (
        cursadas[CLAVE].drop_duplicates()
        .merge(codigos_version, on="Codigo_Asignatura")
        .groupby(["Documento", "Id_Pensum"])
        .agg(exclusivas=("Exclusiva", "sum"), total=("Exclusiva", "size"))
        .reset_index()
        .sort_values(["Documento", "exclusivas", "total", "Id_Pensum"], ascending=[True, False, False, False])
    )
    return coincidencias.drop_duplicates("Documento")[["Documento", "Id_Pensum"]]


def _habilitados(aprobadas: pd.DataFrame, req: pd.DataFrame, versiones: pd.DataFrame) -> pd.DataFrame:
    """(Documento, asignatura) para las asignaturas de la versión del pensum
    del estudiante cuyos prerrequisitos tiene todos aprobados."""
    if req.empty or aprobadas.empty:
        return pd.DataFrame(columns=CLAVE)
    total = req.groupby(["Id_Pensum", "Codigo_Asignatura"]).size().rename("total")
    cumplidos = (
        req.merge(aprobadas.rename(columns={"Codigo_Asignatura": "Prerrequisito"}), on="Prerrequisito")
        .merge(versiones, on=["Documento", "Id_Pensum"])  # solo su propia versión
        .groupby(["Documento", "Id_Pensum", "Codigo_Asignatura"]).size().rename("cumplidos")
        .reset_index()
        .join(total, on=["Id_Pensum", "Codigo_Asignatura"])
    )
    return cumplidos.loc[cumplidos["cumplidos"] == cumplidos["total"], CLAVE].drop_duplicates()


def _sin(izquierda: pd.DataFrame, derecha: pd.DataFrame) -> pd.DataFrame:
    """Filas de `izquierda` cuyo (Documento, asignatura) no está en `derecha`."""
    marcado = izquierda.merge(derecha[CLAVE].drop_duplicates(), on=CLAVE, how="left", indicator=True)
    return marcado.loc[marcado["_merge"] == "left_only", CLAVE]


# Periodos anteriores al semestre base con que se calcula la tasa de
# aprobación de cada asignatura, y matrículas mínimas para confiar en ella
# (si no, se usa la tasa general del programa).
PERIODOS_TASA = 4
MINIMO_MATRICULAS_TASA = 20


def tasas_aprobacion(h: pd.DataFrame, electivas: pd.DataFrame, base: int) -> tuple:
    """Por asignatura del pensum: de los estudiantes del programa que la
    cursaron sin cancelarla en los últimos PERIODOS_TASA periodos antes del
    semestre base, qué fracción la aprobó. No incluye el semestre base: al
    programar, sus notas todavía no se conocen. Devuelve (tasas por código,
    tasa general)."""
    periodos = sorted(p for p in h["Periodo"].unique() if p < base)[-PERIODOS_TASA:]
    cursadas = h[h["Periodo"].isin(periodos) & ~h["Cancelada"] & ~h["Reconocida"]][["Codigo_Asignatura", "Aprobo"]]
    # Una asignatura asociada (opción de electiva o equivalente) cuenta para la del pensum.
    equivalentes = cursadas.merge(electivas, left_on="Codigo_Asignatura", right_on="Asociada",
                                  suffixes=("_cursada", ""))[["Codigo_Asignatura", "Aprobo"]]
    cursadas = pd.concat([cursadas, equivalentes])
    general = cursadas["Aprobo"].mean() if len(cursadas) else 1.0
    resumen = cursadas.groupby("Codigo_Asignatura")["Aprobo"].agg(["mean", "size"])
    tasas = resumen.loc[resumen["size"] >= MINIMO_MATRICULAS_TASA, "mean"]
    return tasas, general


def _probabilidad_de_llegar(llegan: pd.DataFrame, req: pd.DataFrame, versiones: pd.DataFrame,
                            aprobadas_antes: pd.DataFrame, cursadas_base: pd.DataFrame,
                            tasas: pd.Series, general: float) -> pd.Series:
    """Para cada (estudiante, asignatura) de `llegan`: probabilidad de que
    apruebe los prerrequisitos que está cursando en el semestre base
    (producto de sus tasas históricas de aprobación). Los que ya tenía
    aprobados cuentan como seguros."""
    pendientes_base = (
        llegan.merge(versiones, on="Documento")
        .merge(req, on=["Id_Pensum", "Codigo_Asignatura"])
    )
    aprobado = pendientes_base[["Documento", "Prerrequisito"]].merge(
        aprobadas_antes.rename(columns={"Codigo_Asignatura": "Prerrequisito"}),
        how="left", indicator=True,
    )["_merge"].eq("both").to_numpy()
    pendientes_base = pendientes_base[~aprobado]
    pendientes_base = pendientes_base.assign(
        Tasa=pendientes_base["Prerrequisito"].map(tasas).fillna(general)
    )
    probabilidad = pendientes_base.groupby(CLAVE)["Tasa"].prod()
    return llegan.join(probabilidad, on=CLAVE)["Tasa"].fillna(1.0)


def ingresos_referencia(h: pd.DataFrame, electivas: pd.DataFrame, referencia: int) -> pd.Series:
    """Por asignatura: cuántos estudiantes NUEVOS en el programa (sin ningún
    registro en él antes) la cursaron en el período de referencia (el
    semestre base: predijo mejor que el mismo semestre del año anterior,
    porque los programas cambian rápido de un año a otro). En las ingenierías son
    sobre todo quienes llegan de las tecnologías por ciclo propedéutico (y
    reingresos): no estaban activos en el programa en el semestre base, así
    que el cálculo por prerrequisitos no los ve."""
    primer_periodo = h.groupby("Documento")["Periodo"].min()
    nuevos = primer_periodo[primer_periodo == referencia].index
    cursadas = h[(h["Periodo"] == referencia) & ~h["Cancelada"] & ~h["Reconocida"] & h["Documento"].isin(nuevos)]
    return _con_electivas(cursadas, electivas).groupby("Codigo_Asignatura")["Documento"].nunique()


def estimar_demanda(historial: pd.DataFrame, df_pensum_programa: pd.DataFrame,
                    anio_base: str, semestre_base: str) -> tuple:
    """
    Devuelve (demanda, estudiantes_activos):
    - demanda: por asignatura del pensum, Llegan, Llegan_Ajustado,
      Pendientes e Ingresan (vacíos en las asignaturas sin prerrequisitos,
      que no se pueden estimar así) y Repiten. Llegan_Ajustado pondera a
      cada estudiante por la probabilidad de aprobar los prerrequisitos que
      cursa en el semestre base; Repiten estima quienes no aprueban la
      asignatura en el semestre base; Ingresan, los estudiantes nuevos en
      el programa (ver ingresos_referencia). Matriculados_Base: matrículas
      reales (sin canceladas ni reconocimientos) en el semestre base.
    - estudiantes_activos: cuántos estudiantes del programa siguen activos
      en el semestre base.
    """
    h = historial.assign(
        Periodo=historial["Anio"].astype(int) * 10 + historial["Semestre"].astype(int)
    )
    base = numero_periodo(anio_base, semestre_base)
    electivas = mapa_electivas(df_pensum_programa)
    tasas, tasa_general = tasas_aprobacion(h, electivas, base)
    ingresan = ingresos_referencia(h, electivas, base)

    # Cursadas en el semestre base: matrículas reales en un grupo. Los
    # reconocimientos del semestre base ya están aprobados (van con las
    # aprobadas antes) y no cuentan como cursadas ni para repitentes.
    en_base = h[(h["Periodo"] == base) & ~h["Cancelada"] & ~h["Reconocida"]]
    activos = en_base["Documento"].unique()
    h = h[h["Documento"].isin(activos)]

    aprobadas_antes = _con_electivas(
        h[((h["Periodo"] < base) | ((h["Periodo"] == base) & h["Reconocida"])) & h["Aprobo"]], electivas,
    )
    cursadas_base = _con_electivas(en_base, electivas)
    aprobadas_despues = pd.concat([aprobadas_antes, cursadas_base]).drop_duplicates()

    req = requisitos(df_pensum_programa)
    # Con los códigos tal como se cursaron: las asociadas también son
    # equivalencias entre versiones (ej. CDX14 <-> CDO14 de la 1-0) y con
    # ellas un estudiante de la versión nueva "coincidía" con la antigua.
    versiones = version_por_estudiante(h, df_pensum_programa)
    habilitados_antes = _habilitados(aprobadas_antes, req, versiones)
    habilitados_despues = _habilitados(aprobadas_despues, req, versiones)

    # Quien ya la aprobó (o la cursó en el semestre base) no la necesita.
    pendientes = _sin(habilitados_antes, aprobadas_despues)
    llegan = _sin(_sin(habilitados_despues, aprobadas_despues), habilitados_antes)

    llegan = llegan.assign(Probabilidad=_probabilidad_de_llegar(
        llegan, req, versiones, aprobadas_antes, cursadas_base, tasas, tasa_general,
    ).to_numpy())

    # Con el ajuste, quien cursa una asignatura en el semestre base y no la
    # aprueba la vuelve a necesitar: inscritos x (1 - tasa de aprobación).
    inscritos_base = cursadas_base.groupby("Codigo_Asignatura")["Documento"].nunique()
    repiten = inscritos_base * (1 - inscritos_base.index.map(tasas).fillna(tasa_general).to_numpy())

    # Todas las asignaturas del pensum (también las sin prerrequisitos, que
    # pueden tener repitentes); Llegan/Pendientes quedan vacíos en estas.
    codigos = pd.concat([req["Codigo_Asignatura"], df_pensum_programa["Codigo_Asignatura"]]).dropna().unique()
    demanda = pd.DataFrame({"Codigo_Asignatura": codigos})
    for nombre, df in [("Llegan", llegan), ("Pendientes", pendientes)]:
        conteo = df.groupby("Codigo_Asignatura")["Documento"].nunique().rename(nombre)
        demanda = demanda.join(conteo, on="Codigo_Asignatura")
    demanda = demanda.join(
        llegan.groupby("Codigo_Asignatura")["Probabilidad"].sum().rename("Llegan_Ajustado"), on="Codigo_Asignatura",
    ).join(repiten.rename("Repiten"), on="Codigo_Asignatura").join(ingresan.rename("Ingresan"), on="Codigo_Asignatura")
    # Matriculados en el semestre base (códigos tal cual, sin equivalencias:
    # una asociada cumple varias electivas y se contaría varias veces).
    demanda = demanda.join(
        en_base.groupby("Codigo_Asignatura")["Documento"].nunique().rename("Matriculados_Base"),
        on="Codigo_Asignatura",
    )
    demanda["Matriculados_Base"] = pd.to_numeric(demanda["Matriculados_Base"]).fillna(0).astype(int)

    # Se estima por prerrequisitos si los tiene en la versión más reciente
    # que la incluye. Si la versión vigente se los quitó (ej. Arquitectura
    # de software I en Ingeniería de Sistemas 5-x), la mayoría la ve sin
    # ellos y contar solo a los de versiones anteriores la subestimaba.
    version_reciente = df_pensum_programa.groupby("Codigo_Asignatura")["Id_Pensum"].max()
    con_req_vigente = req.merge(version_reciente.rename("Id_Pensum").reset_index(),
                                on=["Codigo_Asignatura", "Id_Pensum"])["Codigo_Asignatura"]
    con_prerrequisito = demanda["Codigo_Asignatura"].isin(con_req_vigente)
    # Ingresan solo aplica con prerrequisitos: sin ellos la demanda ya sale
    # de todo lo matriculado en el semestre base (nuevos incluidos).
    for columna in ["Llegan", "Llegan_Ajustado", "Pendientes", "Ingresan"]:
        demanda[columna] = demanda[columna].fillna(0).round().astype("Int64").where(con_prerrequisito)
    demanda["Repiten"] = pd.to_numeric(demanda["Repiten"]).fillna(0).round().astype(int)
    return demanda, len(activos)


def grupos_sugeridos(demanda, cupo) -> int:
    if pd.isna(demanda) or pd.isna(cupo) or demanda <= 0 or cupo <= 0:
        return 0
    return math.ceil(demanda / cupo)
