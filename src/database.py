import sys
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session


def _directorio_base() -> Path:
    """
    Carpeta que contiene a data/.

    - Ejecutable PyInstaller (--onefile): junto al .exe. La base de datos debe
      persistir entre ejecuciones y viajar con el programa, no quedar en el
      directorio desde donde el usuario haya hecho doble clic.
    - Desarrollo: raíz del proyecto (src/ está un nivel más abajo).
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


DATA_DIR = _directorio_base() / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "nutricion.db"

# Motor de conexión a la base de datos local
engine = create_engine(f"sqlite:///{DB_PATH}", echo=False)


@event.listens_for(engine, "connect")
def _activar_foreign_keys(conexion_dbapi, _registro_conexion) -> None:
    """
    SQLite no aplica FOREIGN KEY por defecto — sin esto, los ondelete=
    "CASCADE"/"RESTRICT" declarados en los modelos son decorativos: nunca
    se ejecutaban. Hay que activarlo en cada conexión nueva (es una PRAGMA
    de sesión, no persiste en el archivo).
    """
    cursor = conexion_dbapi.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


class Base(DeclarativeBase):
    pass


# Columnas que el modelo dejó de usar y hay que quitar de bases antiguas.
# Se listan a mano: borrar "todo lo que no esté en el modelo" convertiría un
# typo en pérdida de datos.
#   productos.tipo — era "subproducto"|"producto_final"; la distinción ya no
#   existe (todos son Producto) y la columna es NOT NULL, así que dejarla
#   rompería cualquier INSERT nuevo.
COLUMNAS_OBSOLETAS: list[tuple[str, str]] = [
    ("productos", "tipo"),
    # ruta_pdf_ficha: reemplazada por la tabla ingrediente_documentos (1:N) —
    # ver migrar_fichas_a_documentos(), que DEBE correr antes y copia el
    # valor existente de cada ingrediente antes de que esto la elimine.
    ("ingredientes", "ruta_pdf_ficha"),
]

# Columnas que cambiaron de nombre sin cambiar de contenido: se renombran en
# vez de agregar+perder, para no vaciar lo que el usuario ya clasificó.
#   ingredientes.alergenos → declarables — ahora cubre también colorantes,
#   edulcorantes y polialcoholes (Art. 136/146/151), no solo alérgenos.
COLUMNAS_RENOMBRADAS: list[tuple[str, str, str]] = [
    ("ingredientes", "alergenos", "declarables"),
]


def migrar_columnas_faltantes() -> list[str]:
    """
    Agrega a data/nutricion.db las columnas que el modelo declara y la tabla
    todavía no tiene. create_all() crea tablas nuevas pero nunca altera las
    existentes, así que sin esto una base ya poblada revienta con
    "no such column" al agregar un campo.

    También elimina las columnas de COLUMNAS_OBSOLETAS y renombra las de
    COLUMNAS_RENOMBRADAS (antes de agregar columnas nuevas, para que el
    renombre no quede enmascarado por un ADD COLUMN vacío con el nombre
    nuevo). Una columna NOT NULL sin server_default no se puede agregar en
    SQLite y se omite (requiere migración manual). Retorna la lista de
    cambios, para log.
    """
    agregadas: list[str] = []
    with engine.begin() as con:
        for nombre_tabla, columna in COLUMNAS_OBSOLETAS:
            presentes = {fila[1] for fila in
                         con.exec_driver_sql(f'PRAGMA table_info("{nombre_tabla}")')}
            if columna in presentes:
                con.exec_driver_sql(
                    f'ALTER TABLE "{nombre_tabla}" DROP COLUMN "{columna}"')
                agregadas.append(f"−{nombre_tabla}.{columna}")

        for nombre_tabla, viejo, nuevo in COLUMNAS_RENOMBRADAS:
            presentes = {fila[1] for fila in
                         con.exec_driver_sql(f'PRAGMA table_info("{nombre_tabla}")')}
            if viejo in presentes and nuevo not in presentes:
                con.exec_driver_sql(
                    f'ALTER TABLE "{nombre_tabla}" RENAME COLUMN "{viejo}" TO "{nuevo}"')
                agregadas.append(f"{nombre_tabla}.{viejo}→{nuevo}")

        for tabla in Base.metadata.sorted_tables:
            existentes = {fila[1] for fila in
                          con.exec_driver_sql(f'PRAGMA table_info("{tabla.name}")')}
            if not existentes:
                continue                      # tabla nueva: la crea create_all
            for col in tabla.columns:
                if col.name in existentes:
                    continue
                sql = (f'ALTER TABLE "{tabla.name}" ADD COLUMN '
                       f'"{col.name}" {col.type.compile(engine.dialect)}')
                if col.server_default is not None:
                    sql += f" DEFAULT {col.server_default.arg}"
                elif not col.nullable:
                    continue
                con.exec_driver_sql(sql)
                agregadas.append(f"{tabla.name}.{col.name}")
    return agregadas


def sincronizar_catalogo_micronutrientes() -> list[str]:
    """
    Asegura que data/nutricion.db tenga todas las entradas del catálogo de
    referencia DDR_RSA_CHILE. Antes solo se cargaba al correr
    scripts/seed_welliz_canela.py — si el catálogo gana una entrada nueva
    (ej. Potasio) en una versión posterior, una base ya en uso se quedaba
    sin ella hasta que alguien recordara re-correr el script de demo. Las
    entradas existentes no se tocan; import diferido para evitar el ciclo
    database → micronutriente → database.
    """
    from src.models.micronutriente import DDR_RSA_CHILE

    agregados: list[str] = []
    with engine.begin() as con:
        tabla_existe = con.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='micronutrientes'"
        ).first()
        if not tabla_existe:
            return agregados                  # tabla nueva: la puebla create_all + este mismo paso después
        existentes = {fila[0] for fila in
                      con.exec_driver_sql("SELECT nombre FROM micronutrientes")}
        for datos in DDR_RSA_CHILE:
            if datos["nombre"] in existentes:
                continue
            con.exec_driver_sql(
                "INSERT INTO micronutrientes (nombre, unidad, ddr) VALUES (?, ?, ?)",
                (datos["nombre"], datos["unidad"], datos["ddr"]))
            agregados.append(datos["nombre"])
    return agregados


def asegurar_familia_version() -> int:
    """
    Todo Producto creado antes del control de versiones no tiene familia_id
    (la columna se agrega NULL vía migrar_columnas_faltantes). Se vuelve
    raíz de su propia familia — v1 — la primera vez que se detecta.
    Idempotente: solo toca los que aún tienen familia_id NULL.
    """
    with engine.begin() as con:
        filas = con.exec_driver_sql(
            "SELECT id FROM productos WHERE familia_id IS NULL").fetchall()
        for (pid,) in filas:
            con.exec_driver_sql(
                "UPDATE productos SET familia_id = ? WHERE id = ?", (pid, pid))
    return len(filas)


def migrar_vida_util_a_dias() -> list[str]:
    """
    Estandariza la vida útil a días (antes se guardaba en semanas):
    ingredientes.semanas_caducidad → ingredientes.vida_util_dias (×7) y
    productos.semanas_caducidad_override → productos.vida_util_dias_override
    (×7), sin perder los valores ya cargados.

    DEBE correr ANTES de migrar_columnas_faltantes(): ese paso genérico solo
    sabe agregar columnas que el modelo actual declara (en blanco), no
    copiar el valor desde la columna vieja — si corriera primero, la columna
    nueva nacería vacía y los datos antiguos en semanas quedarían huérfanos
    en una columna que el modelo ya no conoce.

    Idempotente: no hace nada si la columna nueva ya existe o si la vieja
    nunca existió (base ya migrada, o completamente nueva).
    """
    cambios: list[str] = []
    with engine.begin() as con:
        existentes_ing = {fila[1] for fila in
                          con.exec_driver_sql('PRAGMA table_info("ingredientes")')}
        if existentes_ing and "vida_util_dias" not in existentes_ing \
                and "semanas_caducidad" in existentes_ing:
            con.exec_driver_sql(
                'ALTER TABLE "ingredientes" ADD COLUMN "vida_util_dias" INTEGER')
            con.exec_driver_sql(
                'UPDATE "ingredientes" SET "vida_util_dias" = "semanas_caducidad" * 7 '
                'WHERE "semanas_caducidad" IS NOT NULL')
            con.exec_driver_sql(
                'ALTER TABLE "ingredientes" DROP COLUMN "semanas_caducidad"')
            cambios.append("ingredientes.semanas_caducidad(semanas)→vida_util_dias(días) ×7")

        existentes_prod = {fila[1] for fila in
                           con.exec_driver_sql('PRAGMA table_info("productos")')}
        if existentes_prod and "vida_util_dias_override" not in existentes_prod \
                and "semanas_caducidad_override" in existentes_prod:
            con.exec_driver_sql(
                'ALTER TABLE "productos" ADD COLUMN "vida_util_dias_override" INTEGER')
            con.exec_driver_sql(
                'UPDATE "productos" SET "vida_util_dias_override" = '
                '"semanas_caducidad_override" * 7 '
                'WHERE "semanas_caducidad_override" IS NOT NULL')
            con.exec_driver_sql(
                'ALTER TABLE "productos" DROP COLUMN "semanas_caducidad_override"')
            cambios.append(
                "productos.semanas_caducidad_override(semanas)→vida_util_dias_override(días) ×7")
    return cambios


def migrar_fichas_a_documentos() -> int:
    """
    Antes, cada Ingrediente tenía una sola ficha técnica (ruta_pdf_ficha).
    Ahora puede tener varios documentos (ingrediente_documentos) — este paso
    traslada esa ficha única, si existía, a la nueva tabla, para que ningún
    ingrediente ya cargado se quede sin su archivo.

    DEBE correr ANTES de migrar_columnas_faltantes(): ese paso genérico es
    el que más adelante elimina la columna vieja (ver COLUMNAS_OBSOLETAS),
    y si corriera primero el valor se perdería sin poder copiarlo.

    Idempotente: no hace nada si la columna vieja ya no existe (base ya
    migrada, o completamente nueva) — por eso basta con que
    migrar_columnas_faltantes() la borre después para que esto no se repita.
    """
    with engine.begin() as con:
        existentes_ing = {fila[1] for fila in
                          con.exec_driver_sql('PRAGMA table_info("ingredientes")')}
        if "ruta_pdf_ficha" not in existentes_ing:
            return 0
        filas = con.exec_driver_sql(
            'SELECT id, ruta_pdf_ficha FROM "ingredientes" '
            "WHERE ruta_pdf_ficha IS NOT NULL AND TRIM(ruta_pdf_ficha) != ''").fetchall()
        for ing_id, ruta in filas:
            nombre_archivo = ruta.replace("\\", "/").rsplit("/", 1)[-1]
            con.exec_driver_sql(
                'INSERT INTO "ingrediente_documentos" '
                '(ingrediente_id, nombre_archivo, ruta_archivo, etiqueta_tipo) '
                "VALUES (?, ?, ?, ?)",
                (ing_id, nombre_archivo, ruta, "Ficha Técnica"))
    return len(filas)


def asegurar_tipos_cambio() -> list[str]:
    """
    Crea las filas faltantes de TipoCambio para CLP/USD/EUR — requiere que
    la tabla ya exista (create_all corrido antes). CLP siempre vale 1.0
    (ancla); USD/EUR nacen en 1.0 como placeholder explícito para que
    alguien de planta los actualice — no se inventa una tasa de mercado
    aquí. Idempotente — no pisa una tasa que ya se haya editado. Retorna
    las monedas creadas, para log.
    """
    from src.models.tipo_cambio import TipoCambio, MONEDAS
    creadas: list[str] = []
    with Session(engine) as s:
        for moneda in MONEDAS:
            if s.get(TipoCambio, moneda) is None:
                s.add(TipoCambio(moneda=moneda, tasa_clp=1.0))
                creadas.append(moneda)
        if creadas:
            s.commit()
    return creadas


def _asegurar_normativa_sistema(codigo: str, perfil: dict, descripcion: str,
                                es_activa: bool) -> bool:
    """
    Crea la normativa `codigo` (es_sistema=True) si no existe — requiere
    que la tabla ya exista (create_all corrido antes). Si ya existe y
    sigue siendo es_sistema=True, sincroniza su configuracion_json con
    `perfil` cuando difieren, para que una corrección al perfil oficial
    (ej. un ajuste normativo en una nueva versión de la app) llegue sola a
    las bases ya en uso. Un clon del usuario (es_sistema=False) nunca se
    toca aquí, aunque alguien le haya cambiado el código a mano — se
    verifica es_sistema, no solo el código. Retorna True si tuvo que
    crearla o corregir su configuracion_json.
    """
    import json
    from src.models.normativa import Normativa

    with Session(engine) as s:
        existente = s.query(Normativa).filter_by(codigo=codigo).first()
        if existente is not None:
            if not existente.es_sistema:
                return False
            if json.loads(existente.configuracion_json) == perfil:
                return False
            existente.configuracion_json = json.dumps(perfil, ensure_ascii=False)
            s.commit()
            return True
        s.add(Normativa(
            codigo=codigo,
            nombre=perfil["metadata"]["nombre"],
            pais=perfil["metadata"]["pais"],
            descripcion=descripcion,
            configuracion_json=json.dumps(perfil, ensure_ascii=False),
            es_activa=es_activa,
            es_sistema=True,
        ))
        s.commit()
    return True


def asegurar_normativa_cl_rsa() -> bool:
    """Normativa "CL_RSA" (Chile — RSA/Ley 20.606) — nace es_activa=True
    (normativa global por defecto). Ver _asegurar_normativa_sistema()."""
    from src.normativas import PERFIL_CL_RSA
    return _asegurar_normativa_sistema(
        "CL_RSA", PERFIL_CL_RSA,
        ("Sellos de advertencia, destacadores (Art. 120), DDR de "
        "micronutrientes, alérgenos/aditivos y reglas infantiles "
        "vigentes en Chile (D.S. 977/1996, Ley 20.606, Res. Ex. 427/2010)."),
        es_activa=True)


def asegurar_normativa_mx_nom051() -> bool:
    """Normativa "MX_NOM051" (México — NOM-051-SCFI/SSA1-2010, Mod. 2020 /
    Fase 3) — nace es_activa=False: Chile sigue siendo la normativa global
    activa por defecto: México queda disponible para asignar a productos
    puntuales o activar manualmente. Ver _asegurar_normativa_sistema()."""
    from src.normativas import PERFIL_MX_NOM051
    return _asegurar_normativa_sistema(
        "MX_NOM051", PERFIL_MX_NOM051,
        ("Sellos de exceso (NOM-051-SCFI/SSA1-2010, Mod. 2020 / Fase 3), "
        "VNR de micronutrientes, alérgenos/aditivos y leyendas precautorias "
        "frontales vigentes en México."),
        es_activa=False)


def asegurar_normativa_co_res2492() -> bool:
    """Normativa "CO_RES2492" (Colombia — Res. 810 de 2021 modificada por
    Res. 2492 de 2022) — nace es_activa=False: Chile sigue siendo la
    normativa global activa por defecto. Ver _asegurar_normativa_sistema()."""
    from src.normativas import PERFIL_CO_RES2492
    return _asegurar_normativa_sistema(
        "CO_RES2492", PERFIL_CO_RES2492,
        ("Octágonos de advertencia (Res. 810/2021 y Res. 2492/2022), VRN de "
        "micronutrientes, alérgenos/aditivos y leyenda frontal de "
        "edulcorantes vigentes en Colombia."),
        es_activa=False)


def asegurar_normativa_ar_ley27642() -> bool:
    """Normativa "AR_LEY27642" (Argentina — Ley 27.642, Decreto 151/2022,
    Etapa 2 / Perfil OPS) — nace es_activa=False: Chile sigue siendo la
    normativa global activa por defecto. Ver _asegurar_normativa_sistema()."""
    from src.normativas import PERFIL_AR_LEY27642
    return _asegurar_normativa_sistema(
        "AR_LEY27642", PERFIL_AR_LEY27642,
        ("Octágonos de advertencia (Ley 27.642, Decreto 151/2022 Etapa 2), "
        "VDR Mercosur de micronutrientes, alérgenos/aditivos (CAA Art. 235 "
        "séptimo) y leyendas frontales de edulcorantes/cafeína vigentes en "
        "Argentina."),
        es_activa=False)


def asegurar_configuracion_global() -> bool:
    """
    Crea el registro único (id=1) de ConfiguracionGlobal si todavía no
    existe — requiere que la tabla ya exista (create_all corrido antes).
    Idempotente. Retorna True si tuvo que crearlo.
    """
    from src.models.configuracion import ConfiguracionGlobal
    with Session(engine) as s:
        if s.get(ConfiguracionGlobal, 1) is not None:
            return False
        s.add(ConfiguracionGlobal(id=1))
        s.commit()
    return True


def asegurar_fabricante_generico() -> int:
    """
    Insumos sin marca propia (bicarbonato de amonio, sal, agua...) no
    deberían obligar a escribir un fabricante inventado — "Genérico" es el
    valor por defecto para esos casos. Normaliza a "Genérico" los registros
    con `fabricante` NULL o vacío/solo espacios. Idempotente — solo toca
    los que de verdad lo tienen vacío. Retorna cuántos se actualizaron.
    """
    n = 0
    with engine.begin() as con:
        existentes = {fila[1] for fila in
                     con.exec_driver_sql('PRAGMA table_info("ingredientes")')}
        if "fabricante" not in existentes:
            return 0
        filas = con.exec_driver_sql(
            'SELECT id FROM "ingredientes" WHERE fabricante IS NULL '
            "OR TRIM(fabricante) = ''").fetchall()
        for (iid,) in filas:
            con.exec_driver_sql(
                'UPDATE "ingredientes" SET fabricante = ? WHERE id = ?',
                ("Genérico", iid))
            n += 1
    return n


def asegurar_gluten_desde_cereales() -> int:
    """
    Gluten pasó a ser un alérgeno padre separado (ver src.etiquetado.
    CODIGO_GLUTEN_PADRE) — un ingrediente ya guardado con algún cereal
    (trigo/avena/cebada/centeno/espelta) en `declarables` pero sin el
    código "gluten" todavía, lo recibe aquí. Idempotente — solo toca los
    que de verdad les falta. Retorna cuántos se actualizaron.
    """
    from src.models.ingrediente import Ingrediente
    from src.etiquetado import CODIGOS_GLUTEN, CODIGO_GLUTEN_PADRE
    n = 0
    with Session(engine) as s:
        for ing in s.query(Ingrediente).all():
            codigos = ing.declarables or []
            if set(codigos) & CODIGOS_GLUTEN and CODIGO_GLUTEN_PADRE not in codigos:
                ing.declarables = [*codigos, CODIGO_GLUTEN_PADRE]
                n += 1
        if n:
            s.commit()
    return n
