"""
Módulo de normativas de etiquetado nutricional.

Dos capas:
  1. Un motor genérico guiado por el perfil JSON de una Normativa (ver
     src.models.normativa y PERFIL_CL_RSA más abajo para la estructura
     completa de 8 bloques): calcular_sellos_json, evaluar_micronutrientes_json,
     redondear_valor_json, y las ramas con `perfil=` de
     consolidar_etiquetado()/validar_alimento_infantil().
  2. La normativa chilena concreta (_chile_ley_20606, PERFIL_CL_RSA,
     validar_alimento_infantil, validar_certificaciones_planta) — hoy es la
     única activa en la app; _chile_ley_20606 delega en el motor genérico
     con PERFIL_CL_RSA, así que es, en los hechos, la misma lógica que
     usaría cualquier normativa nueva cargada desde la base de datos.

Cada normativa de sellos/destacadores recibe:
  - tabla_100g:   dict nutriente→valor por 100g
  - tabla_porcion: dict nutriente→valor por porción
  - critico:      bool — ¿producto es "crítico"? (afecta sellos)

Retorna una lista de dicts:
  [{"categoria": "Sello"|"Destacador", "nombre": str, "resultado": str}, ...]
"""

from __future__ import annotations

import copy

from src.etiquetado import (TIPO_ALERGENO, TIPO_COLORANTE, TIPO_EDULCORANTE,
                            TIPO_POLIALCOHOL, TIPO_ADVERTENCIA, DECLARABLES,
                            CODIGOS_FENILALANINA, LEYENDA_FENILALANINA,
                            LEYENDA_LAXANTE, LEYENDA_CAFEINA)
from src.models.micronutriente import DDR_RSA_CHILE
from src.utils.redondeo import redondear_minsal


# ══════════════════════════════════════════════════════════════════════════════
# MOTOR GENÉRICO — guiado por el perfil JSON de una Normativa
# ══════════════════════════════════════════════════════════════════════════════

def redondear_valor_json(perfil: dict, valor: float) -> str:
    """
    Redondea `valor` según tabla_nutricional.estrategia_redondeo del perfil:
    - "minsal_cl": la regla chilena vigente (ver src.utils.redondeo.redondear_minsal).
    - cualquier otro valor (o ausente): redondeo estándar a 2 decimales,
      implementación genérica para perfiles nuevos que no definan una
      estrategia propia todavía.
    """
    estrategia = perfil.get("tabla_nutricional", {}).get("estrategia_redondeo")
    if estrategia == "minsal_cl":
        return redondear_minsal(valor)
    return f"{round(valor, 2):g}"


def _sellos_por_umbral_json(umbrales: list[dict], tabla_100g: dict[str, float],
                            critico: bool) -> list[dict]:
    """
    Una fila "Sello" por cada entrada de `umbrales` (ver
    PERFIL_CL_RSA["sellos_advertencia"]["umbrales_solidos"]): "Con Sello" si
    el valor por 100g alcanza el umbral Y (no requiere_critico O critico es
    True); "Sin Sello"/"Sin sello" en caso contrario — la minúscula distinta
    en "sin sello" cuando el producto no es crítico reproduce tal cual el
    texto que ya mostraba _chile_ley_20606 (no es un typo a corregir aquí:
    cambiarlo rompería la paridad con cualquier snapshot/exportación ya
    generada con el texto actual).
    """
    resultados = []
    for u in umbrales:
        requiere_critico = u.get("requiere_critico", True)
        nombre = u["nombre"]
        if requiere_critico and not critico:
            resultados.append({"categoria": "Sello", "nombre": nombre,
                               "resultado": "Sin sello"})
            continue
        valor = tabla_100g.get(u["campo"], 0.0)
        con_sello = valor >= u["umbral"]
        resultados.append({"categoria": "Sello", "nombre": nombre,
                           "resultado": "Con Sello" if con_sello else "Sin Sello"})
    return resultados


def _valor_claim(campo: str, claim: dict, tabla_100g: dict[str, float],
                 tabla_porcion: dict[str, float], bajo_30_kcal: bool,
                 factor_base: float) -> float:
    """
    Valor de referencia de `campo` para evaluar `claim`: por porción,
    salvo que ESTE claim en particular declare
    `usa_base_alternativa_30kcal: true` Y el producto esté bajo el umbral
    de energía/porción — ahí se usa 100g × factor_base en su lugar.

    En _chile_ley_20606 original, solo Grasa Total y Grasa Saturada (y su
    colesterol secundario) cambian de base bajo 30 kcal/porción; Trans,
    Fibra, Fibra Soluble y Sodio SIEMPRE se evalúan por porción — por eso
    el flag es por-claim y no global.
    """
    if claim.get("usa_base_alternativa_30kcal") and bajo_30_kcal:
        return tabla_100g.get(campo, 0.0) * factor_base
    return tabla_porcion.get(campo, 0.0)


def _evaluar_claim_json(claim: dict, tabla_100g: dict[str, float],
                        tabla_porcion: dict[str, float], bajo_30_kcal: bool,
                        factor_base: float) -> str:
    """
    Resultado de un claim de descriptores_nutricionales.claims para UN
    nutriente (ver PERFIL_CL_RSA para la forma exacta de `claim`). "libre"
    puede exigir además un campo secundario bajo su propio máximo
    (colesterol para grasas, grasa saturada para trans) — ese secundario
    comparte la base alternativa del claim principal, no una propia.
    """
    campo = claim["campo"]
    valor_ref = _valor_claim(campo, claim, tabla_100g, tabla_porcion, bajo_30_kcal, factor_base)

    def _secundario_ok(cfg: dict) -> bool:
        extra = cfg.get("campo_adicional_max")
        if not extra:
            return True
        valor_extra = _valor_claim(extra["campo"], claim, tabla_100g, tabla_porcion,
                                   bajo_30_kcal, factor_base)
        return valor_extra < extra["max"]

    if "libre" in claim and valor_ref < claim["libre"]["max"] and _secundario_ok(claim["libre"]):
        return claim["libre"].get("etiqueta", "Libre")
    if "muy_bajo" in claim and valor_ref <= claim["muy_bajo"]["max"]:
        return claim["muy_bajo"].get("etiqueta", "Muy bajo aporte")
    if "bajo" in claim and valor_ref <= claim["bajo"]["max"]:
        return claim["bajo"].get("etiqueta", "Bajo")
    if "excelente_fuente" in claim and valor_ref >= claim["excelente_fuente"]["min"]:
        return claim["excelente_fuente"].get("etiqueta", "Excelente fuente")
    if "buena_fuente" in claim and valor_ref >= claim["buena_fuente"]["min"]:
        return claim["buena_fuente"].get("etiqueta", "Buena fuente")
    if "prebiotico" in claim and valor_ref >= claim["prebiotico"]["min"]:
        return claim["prebiotico"].get("etiqueta", "Prebiótico")
    return ""


def _destacadores_json(cfg: dict, tabla_100g: dict[str, float],
                       tabla_porcion: dict[str, float]) -> list[dict]:
    """Una fila "Destacador" por cada entrada de cfg["claims"]."""
    if not cfg.get("activo", True):
        return []
    base_alt = cfg.get("base_alternativa_bajo_30kcal_porcion", {})
    bajo_30_kcal = False
    factor_base = 0.5
    if base_alt.get("activo"):
        umbral_kcal = base_alt.get("umbral_kcal_porcion", 30)
        bajo_30_kcal = tabla_porcion.get("energia_kcal", 0.0) < umbral_kcal
        factor_base = base_alt.get("factor_base_g", 50) / 100.0
    resultados = []
    for claim in cfg.get("claims", []):
        resultado = _evaluar_claim_json(claim, tabla_100g, tabla_porcion, bajo_30_kcal, factor_base)
        resultados.append({"categoria": "Destacador", "nombre": claim["nombre"],
                           "resultado": resultado})
    return resultados


def calcular_sellos_json(perfil: dict, tabla_100g: dict[str, float],
                         tabla_porcion: dict[str, float], critico: bool,
                         es_liquido: bool = False) -> list[dict]:
    """
    Sellos de advertencia + destacadores, enteramente guiados por
    perfil["sellos_advertencia"]/perfil["descriptores_nutricionales"].

    `es_liquido`: si es True, evalúa contra `umbrales_liquidos` en vez de
    `umbrales_solidos` — salvo que `umbrales_liquidos` esté vacío/ausente,
    donde se cae a `umbrales_solidos` igual (mejor evaluar con el umbral
    equivocado que no evaluar nada). La señal de sólido/líquido la decide
    el llamador (ver Producto.densidad); este motor solo recibe el booleano.

    Cada umbral es una entrada genérica {"campo", "umbral", "nombre",
    "requiere_critico"} — un perfil clonado puede agregar cualquier campo
    de la tabla nutricional (ej. "acidos_grasos_trans_g") a cualquiera de
    las dos listas y se evalúa automáticamente, sin tocar este código.
    """
    sellos_cfg = perfil.get("sellos_advertencia", {})
    resultados: list[dict] = []
    if sellos_cfg.get("activo", True):
        umbrales = sellos_cfg.get("umbrales_liquidos") if es_liquido else None
        if not umbrales:
            umbrales = sellos_cfg.get("umbrales_solidos", [])
        resultados += _sellos_por_umbral_json(umbrales, tabla_100g, critico)
    resultados += _destacadores_json(
        perfil.get("descriptores_nutricionales", {}), tabla_100g, tabla_porcion)
    return resultados


def evaluar_micronutrientes_json(perfil: dict, aportes_100g: dict[str, dict],
                                 porcion_g: float) -> dict:
    """
    Filtra y describe micronutrientes según perfil["micronutrientes"].

    `aportes_100g`: {nombre_micronutriente: {"cantidad_100g", "destacado",
    "es_adicionado", "origen"}} — p.ej. construido desde
    Producto.micronutrientes_efectivos_100g() reindexando por nombre (ver
    tests/test_normativas_json.py). Un micronutriente sin entrada en
    perfil["micronutrientes"]["ddr"] no se puede evaluar contra ESE perfil
    (DDR desconocida) y se omite — no es un error, es "no definido aquí".

    Los umbrales de descriptor (20%/10% DDR → Excelente/Buena fuente,
    Fortificado) son los de RSA Art 118/120 y no forman parte del bloque
    `micronutrientes` del esquema (no se pidieron configurables); solo el
    umbral de declaración en tabla y el catálogo DDR lo son.

    Retorna {"tabla": [...], "descriptores": [...]} — mismas claves que
    Producto.tabla_micronutrientes_filtrada()/evaluar_descriptores_micronutrientes().
    """
    cfg = perfil.get("micronutrientes", {})
    ddr_catalogo = cfg.get("ddr", {})
    umbral = cfg.get("umbral_minimo_declaracion_pct", 5.0)
    obligatorios = set(cfg.get("obligatorios_siempre", []))
    factor = porcion_g / 100.0

    tabla: list[dict] = []
    descriptores: list[str] = []
    for nombre, reg in aportes_100g.items():
        info_ddr = ddr_catalogo.get(nombre)
        if info_ddr is None or info_ddr.get("ddr", 0) <= 0:
            continue
        cant_porcion = reg.get("cantidad_100g", 0.0) * factor
        pct_ddr = cant_porcion / info_ddr["ddr"] * 100.0
        destacado = bool(reg.get("destacado"))
        if pct_ddr >= umbral or destacado or nombre in obligatorios:
            tabla.append({
                "nombre": nombre, "cantidad_100g": reg.get("cantidad_100g", 0.0),
                "cantidad_porcion": cant_porcion, "unidad": info_ddr["unidad"],
                "pct_ddr": pct_ddr, "destacado": destacado,
                "es_adicionado": bool(reg.get("es_adicionado")),
                "origen": reg.get("origen", "bom"),
            })
        if pct_ddr >= 20.0:
            descriptores.append(f"Excelente fuente de {nombre}")
        elif pct_ddr >= 10.0:
            descriptores.append(f"Buena fuente de {nombre}")
        if reg.get("es_adicionado") and pct_ddr >= 10.0:
            descriptores.append(f"Fortificado en {nombre}")

    tabla.sort(key=lambda r: r["nombre"])
    descriptores.sort()
    return {"tabla": tabla, "descriptores": descriptores}


def nutrientes_ocultos_tabla_json(perfil: dict, tabla_100g: dict[str, float],
                                  tabla_porcion: dict[str, float]) -> set[str]:
    """
    Qué claves de NUTRIENTES deben OCULTARSE de la tabla nutricional impresa
    según perfil["tabla_nutricional"] — nunca oculta algo que no esté
    gobernado por una regla (el default siempre es "mostrar"), y
    `nutrientes_siempre_visibles` siempre gana por encima de cualquier
    regla. Para CL_RSA, con el umbral real de 3.0 g de grasa/porción, casi
    cualquier producto real lo supera — por eso no cambia nada hoy en la
    práctica, solo cuando de verdad hay poca grasa.

    Retorna el set de claves a ocultar (vacío si no hay nada que ocultar)
    — más simple que devolver "lo que se muestra", porque el llamador ya
    tiene el orden canónico de NUTRIENTES y solo necesita filtrar.
    """
    cfg = perfil.get("tabla_nutricional", {})
    siempre_visibles = set(cfg.get("nutrientes_siempre_visibles", []))
    ocultar: set[str] = set()
    for regla in cfg.get("reglas_condicionales", []):
        base = tabla_porcion if regla.get("base", "porcion") == "porcion" else tabla_100g
        valor = base.get(regla["si_campo"], 0.0)
        if not (valor > regla["mayor_que"]):
            ocultar.update(regla.get("entonces_mostrar", []))
    return ocultar - siempre_visibles


# ══════════════════════════════════════════════════════════════════════════════
# PERFIL_CL_RSA — Chile, Ley 20.606 / RSA (D.S. 977/1996) / Res. Ex. 427/2010
#
# Espejo exacto, en forma de datos, de lo que hoy calculan _chile_ley_20606,
# etiquetado.py (DECLARABLES/leyendas) y producto.py (DDR/UMBRAL_DECLARACION_DDR)
# — es la fuente que database.asegurar_normativa_cl_rsa() persiste como
# Normativa(codigo="CL_RSA").
# ══════════════════════════════════════════════════════════════════════════════

def _construir_perfil_cl_rsa() -> dict:
    ddr = {d["nombre"]: {"unidad": d["unidad"], "ddr": d["ddr"]} for d in DDR_RSA_CHILE}

    colorantes_criticos = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_COLORANTE]
    edulcorantes_no_nutritivos = [c for c, (_, t) in DECLARABLES.items()
                                  if t == TIPO_EDULCORANTE]
    polialcoholes = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_POLIALCOHOL]
    grupos_oficiales = [{"nombre": nombre, "codigo": codigo}
                        for codigo, (nombre, t) in DECLARABLES.items() if t == TIPO_ALERGENO]

    return {
        "metadata": {
            "codigo": "CL_RSA",
            "nombre": "Chile - RSA (D.S. 977 / Ley 20.606)",
            "pais": "Chile",
            "idioma_etiqueta": "es",
        },
        "tabla_nutricional": {
            "base_principal": "100g_y_porcion",
            "estrategia_redondeo": "minsal_cl",
            "mostrar_pct_ddr_macros": False,
            "nutrientes_siempre_visibles": [
                "energia_kcal", "proteinas_g", "grasa_total_g", "carbohidratos_disp_g",
                "azucares_totales_g", "fibra_dietetica_g", "sodio_mg",
            ],
            # Ver normativas.nutrientes_ocultos_tabla_json(): el desglose de
            # grasas/colesterol solo se oculta cuando grasa_total/porción no
            # supera este umbral — por eso Chile no pierde nada hoy: casi
            # todo producto real supera 3g de grasa por porción. Incluye
            # ácidos grasos trans junto al resto del desglose (RSA Art 115).
            "reglas_condicionales": [
                {"si_campo": "grasa_total_g", "base": "porcion", "mayor_que": 3.0,
                 "entonces_mostrar": ["grasa_saturada_g", "grasa_monoinsaturada_g",
                                      "grasa_poliinsaturada_g", "acidos_grasos_trans_g",
                                      "colesterol_mg"]},
            ],
            # Atwater — tampoco se usa hoy (energia_kcal se carga directo por
            # ingrediente, no se recalcula desde macros); reservado.
            "factores_energia": {"proteinas_g": 4.0, "grasa_total_g": 9.0,
                                 "carbohidratos_disp_g": 4.0, "fibra_dietetica_g": 2.0},
        },
        "sellos_advertencia": {
            "activo": True,
            "base_evaluacion": "100g_100ml",
            "requiere_ingrediente_anadido": True,
            "umbrales_solidos": [
                {"campo": "energia_kcal", "umbral": 275, "nombre": "Alto en Calorías",
                 "requiere_critico": True},
                {"campo": "grasa_saturada_g", "umbral": 4, "nombre": "Alto en Grasas Saturadas",
                 "requiere_critico": True},
                {"campo": "azucares_totales_g", "umbral": 10, "nombre": "Alto en Azúcares",
                 "requiere_critico": True},
                # Art. 120 bis: igual que azúcares/grasas saturadas, el sello
                # de sodio solo aplica si hay sodio/sal AÑADIDA — no el sodio
                # intrínseco de la materia prima (ver Producto.critico).
                {"campo": "sodio_mg", "umbral": 400, "nombre": "Alto en Sodio",
                 "requiere_critico": True},
            ],
            # Valores reales de la norma para líquidos — ver Producto.densidad
            # y calcular_sellos_json(es_liquido=...).
            "umbrales_liquidos": [
                {"campo": "energia_kcal", "umbral": 70, "nombre": "Alto en Calorías",
                 "requiere_critico": True},
                {"campo": "grasa_saturada_g", "umbral": 3, "nombre": "Alto en Grasas Saturadas",
                 "requiere_critico": True},
                {"campo": "azucares_totales_g", "umbral": 5, "nombre": "Alto en Azúcares",
                 "requiere_critico": True},
                {"campo": "sodio_mg", "umbral": 100, "nombre": "Alto en Sodio",
                 "requiere_critico": True},
            ],
            "leyendas_frontales_extra": [],
        },
        "micronutrientes": {
            "umbral_minimo_declaracion_pct": 5.0,
            "obligatorios_siempre": [],
            "ddr": ddr,
        },
        "alergenos": {
            "grupos_oficiales": grupos_oficiales,
            "umbral_sulfitos_mg_kg": 10.0,
            # No implementado: el modelo Ingrediente no tiene un campo de
            # concentración de sulfitos (ppm) — hoy "sulfitos" es un
            # declarable de presencia/ausencia, igual que cualquier alérgeno.
            "destacar_en_lista_ingredientes": False,
            "mostrar_bloque_contiene": True,
            "prefijo_contiene": "Contiene:",
            # No implementado: la leyenda de trazas es texto libre
            # (ConfiguracionGlobal.texto_trazas_planta), no se le antepone
            # nada automáticamente para no duplicar lo que el usuario ya
            # escribió.
            "prefijo_trazas": "Puede contener trazas de:",
        },
        "ingredientes_y_aditivos": {
            # No implementado: no hay feature de "desglose de compuesto".
            "umbral_desglose_compuesto_pct": 5.0,
            "destacar_negrita": {
                "edulcorantes_no_nutritivos": True,
                "colorantes_criticos": True,
                "alergenos": False,
            },
            "colorantes_criticos": colorantes_criticos,
            "edulcorantes_no_nutritivos": edulcorantes_no_nutritivos,
            "polialcoholes": polialcoholes,
            "leyendas_obligatorias": [
                {"texto": LEYENDA_FENILALANINA, "trigger": "codigos",
                 "codigos": sorted(CODIGOS_FENILALANINA)},
                {"texto": LEYENDA_LAXANTE, "trigger": "tipo_presente",
                 "tipo": "polialcohol"},
                {"texto": LEYENDA_CAFEINA, "trigger": "flag_ingrediente",
                 "flag": "cafeina_taurina"},
            ],
        },
        "descriptores_nutricionales": {
            "activo": True,
            "bloquear_si_tiene_sello_relacionado": True,
            "base_alternativa_bajo_30kcal_porcion": {
                "activo": True, "umbral_kcal_porcion": 30, "factor_base_g": 50,
            },
            "claims": [
                {"campo": "grasa_total_g", "nombre": "Grasa Total",
                 "usa_base_alternativa_30kcal": True,
                 "libre": {"max": 0.5, "campo_adicional_max": {"campo": "colesterol_mg", "max": 0.5}},
                 "bajo": {"max": 3}},
                {"campo": "grasa_saturada_g", "nombre": "Grasa Saturada",
                 "usa_base_alternativa_30kcal": True,
                 "libre": {"max": 0.5, "campo_adicional_max": {"campo": "colesterol_mg", "max": 0.5}},
                 "bajo": {"max": 3}},
                {"campo": "acidos_grasos_trans_g", "nombre": "Ácidos Grasos Trans",
                 "libre": {"max": 0.2, "campo_adicional_max": {"campo": "grasa_saturada_g", "max": 2}}},
                {"campo": "fibra_dietetica_g", "nombre": "Fibra Dietética",
                 "excelente_fuente": {"min": 5}, "buena_fuente": {"min": 2.5}},
                {"campo": "fibra_soluble_g", "nombre": "Fibra Soluble (Prebiótico)",
                 "prebiotico": {"min": 1.5}},
                {"campo": "sodio_mg", "nombre": "Sodio",
                 "libre": {"max": 5}, "muy_bajo": {"max": 35}, "bajo": {"max": 140}},
            ],
        },
        "reglas_infantiles": {
            "activo": True,
            "limite_azucar_anadido_g": 0.0,
            "limite_fibra_g": 5.0,
            "limite_sodio_mg": 100.0,
            "prohibir_edulcorantes_no_nutritivos": True,
            "prohibir_colorantes_criticos": True,
        },
    }


PERFIL_CL_RSA: dict = _construir_perfil_cl_rsa()


def obtener_perfil_cl_rsa() -> dict:
    """Copia profunda de PERFIL_CL_RSA — para no mutar por accidente el
    perfil vigente al armar una normativa personalizada a partir de él
    (ver tests/test_normativas_json.py)."""
    return copy.deepcopy(PERFIL_CL_RSA)


# ══════════════════════════════════════════════════════════════════════════════
# CHILE — Ley 20.606 / RSA Art. 120 (normativa concreta, delega en el motor)
# ══════════════════════════════════════════════════════════════════════════════

def _chile_ley_20606(
    tabla_100g: dict[str, float],
    tabla_porcion: dict[str, float],
    critico: bool,
) -> list[dict]:
    """Sellos y destacadores según normativa chilena — delega en el motor
    genérico con PERFIL_CL_RSA; ver calcular_sellos_json()."""
    return calcular_sellos_json(PERFIL_CL_RSA, tabla_100g, tabla_porcion, critico)


# ══════════════════════════════════════════════════════════════════════════════
# Registro de normativas disponibles
# ══════════════════════════════════════════════════════════════════════════════

NORMATIVAS_DISPONIBLES: dict[str, dict] = {
    "Chile — Ley 20.606 / RSA Art. 120": {
        "pais": "Chile",
        "descripcion": (
            "Sellos de advertencia (Alto en calorías/grasas saturadas/azúcares/sodio) "
            "y destacadores (Libre/Bajo en grasa, fibra, prebiótico, sodio). "
            "Referencia: Ley 20.606, RSA Art. 120."
        ),
        "funcion": _chile_ley_20606,
    },
}


def calcular_sellos(
    normativa_nombre: str,
    tabla_100g: dict[str, float],
    tabla_porcion: dict[str, float],
    critico: bool,
) -> list[dict]:
    """Calcula sellos y destacadores para una normativa dada."""
    info = NORMATIVAS_DISPONIBLES.get(normativa_nombre)
    if info is None:
        return []
    return info["funcion"](tabla_100g, tabla_porcion, critico)


def listar_normativas() -> list[str]:
    """Retorna los nombres de todas las normativas registradas."""
    return list(NORMATIVAS_DISPONIBLES.keys())


# ══════════════════════════════════════════════════════════════════════════════
# CHILE — Alimentos para Lactantes y Niños de Corta Edad (D.S. 977/1996,
# RSA Título XXVIII)
#
# Los umbrales numéricos de azúcar añadida, fibra y sodio son los de
# referencia más citados para esta categoría; deben ser confirmados por
# Asuntos Regulatorios antes de usarse como única fuente de cumplimiento
# — este módulo da la mecánica de alerta, no un dictamen legal.
# ══════════════════════════════════════════════════════════════════════════════

LIMITE_AZUCAR_ANADIDO_INFANTIL_G = 0.0    # g/100g — Título XXVIII restringe/prohíbe azúcar añadida
LIMITE_FIBRA_INFANTIL_G          = 5.0    # g/100g — exceso de fibra no recomendado en esta edad
LIMITE_SODIO_INFANTIL_MG         = 100.0  # mg/100g


def validar_alimento_infantil(
    tabla_100g: dict[str, float],
    ficha=None,
    perfil: dict | None = None,
) -> list[dict]:
    """
    Comprobaciones específicas para Producto.tipo_alimento == "infantil"
    (D.S. 977/1996, Título XXVIII). `ficha` es el FichaEtiquetado consolidado
    del producto (src.etiquetado.consolidar_etiquetado) — de ahí vienen los
    edulcorantes/colorantes declarados; se omiten esas dos comprobaciones si
    no se pasa.

    `perfil`: si se da, los límites y qué restringir salen de
    perfil["reglas_infantiles"] en vez de las constantes LIMITE_*/el
    hardcode de abajo — mismo resultado para PERFIL_CL_RSA, otro perfil
    puede tener límites o restricciones distintas.

    Retorna [{"nivel": "alerta"|"ok", "mensaje": str}, ...].
    """
    cfg = perfil.get("reglas_infantiles", {}) if perfil is not None else {}
    limite_azucar = cfg.get("limite_azucar_anadido_g", LIMITE_AZUCAR_ANADIDO_INFANTIL_G)
    limite_fibra = cfg.get("limite_fibra_g", LIMITE_FIBRA_INFANTIL_G)
    limite_sodio = cfg.get("limite_sodio_mg", LIMITE_SODIO_INFANTIL_MG)
    prohibir_edulcorantes = cfg.get("prohibir_edulcorantes_no_nutritivos", True)
    prohibir_colorantes = cfg.get("prohibir_colorantes_criticos", True)

    resultados: list[dict] = []

    azucar_anadido = tabla_100g.get("azucares_anadidos_g", 0.0)
    if azucar_anadido > limite_azucar:
        resultados.append({"nivel": "alerta", "mensaje": (
            f"Azúcares añadidos: {azucar_anadido:.2f} g/100g — la norma restringe "
            "la adición de azúcares en alimentos infantiles (no cuentan los "
            "azúcares intrínsecos de frutas/jugos naturales, que se declaran "
            "aparte como Azúcares Totales).")})
    else:
        resultados.append({"nivel": "ok",
                           "mensaje": "Sin azúcares añadidos."})

    fibra = tabla_100g.get("fibra_dietetica_g", 0.0)
    if fibra > limite_fibra:
        resultados.append({"nivel": "alerta", "mensaje": (
            f"Fibra dietética: {fibra:.2f} g/100g supera el límite de "
            f"{limite_fibra:g} g/100g recomendado para lactantes/niños "
            "de corta edad — el exceso de fibra está restringido en esta categoría.")})
    else:
        resultados.append({"nivel": "ok",
                           "mensaje": f"Fibra dietética dentro del límite ({fibra:.2f} g/100g)."})

    sodio = tabla_100g.get("sodio_mg", 0.0)
    if sodio > limite_sodio:
        resultados.append({"nivel": "alerta", "mensaje": (
            f"Sodio: {sodio:.1f} mg/100g supera el límite de "
            f"{limite_sodio:g} mg/100g para alimentación infantil.")})
    else:
        resultados.append({"nivel": "ok",
                           "mensaje": f"Sodio dentro del límite ({sodio:.1f} mg/100g)."})

    if ficha is not None:
        if prohibir_edulcorantes:
            edulcorantes = [a.nombre for a in ficha.alertas if a.tipo == TIPO_EDULCORANTE]
            if edulcorantes:
                resultados.append({"nivel": "alerta", "mensaje": (
                    "Edulcorantes no nutritivos no permitidos en alimentación infantil: "
                    + ", ".join(edulcorantes) + ".")})
        if prohibir_colorantes:
            colorantes = [a.nombre for a in ficha.alertas if a.tipo == TIPO_COLORANTE]
            if colorantes:
                resultados.append({"nivel": "alerta", "mensaje": (
                    "Colorantes artificiales destacados restringidos en alimentación "
                    "infantil: " + ", ".join(colorantes) + ".")})

    return resultados


# ══════════════════════════════════════════════════════════════════════════════
# Certificaciones de planta — Kosher, Halal, Libre de Gluten
#
# Cumplir con los insumos no basta para declarar estas propiedades en el
# etiquetado: hace falta además que la PLANTA tenga la certificación vigente
# correspondiente (ConfiguracionGlobal.planta_certificada_*). Sin ella, lo
# que la receta sí cumple queda como advertencia/aviso, no como declaración.
# ══════════════════════════════════════════════════════════════════════════════

_PALABRAS_GLUTEN = ("gluten", "trigo", "avena", "cebada", "centeno", "espelta")


def validar_certificaciones_planta(ficha, cfg: dict) -> list[dict]:
    """
    Evalúa Kosher, Halal y Libre de Gluten/Apto para celíacos cruzando lo
    que la RECETA cumple (`ficha`, de src.etiquetado.consolidar_etiquetado)
    con las certificaciones VIGENTES de la planta (`cfg`, el dict de
    AppNutricion._config_global() — trae "planta_certificada_kosher",
    "planta_certificada_halal", "planta_certificada_sin_gluten" y
    "texto_trazas_planta").

    Retorna [{"nivel": "ok"|"alerta"|"info", "mensaje": str}, ...] — "ok" es
    apto para declarar, "alerta" es insumos conformes pero planta sin
    certificar, "info" es el aviso de Libre de Gluten sin certificación.
    """
    resultados: list[dict] = []

    for campo, nombre, clave_cert in (
            ("kosher", "Kosher", "planta_certificada_kosher"),
            ("halal", "Halal", "planta_certificada_halal")):
        if not ficha.cumple(campo):
            continue  # la tabla de requerimientos ya explica quién incumple
        if cfg.get(clave_cert):
            resultados.append({"nivel": "ok", "mensaje": (
                f"{nombre}: insumos conformes y planta con certificación {nombre} "
                "vigente — apto para declararse en el etiquetado.")})
        else:
            resultados.append({"nivel": "alerta", "mensaje": (
                f"⚠️ Cumple con insumos {nombre}, pero la planta no cuenta con "
                f"certificación {nombre} vigente para declararlo en el etiquetado.")})

    formula_sin_gluten = ficha.cumple("apto_celiacos")
    traza_planta = (cfg.get("texto_trazas_planta") or "").lower()
    traza_menciona_gluten = any(p in traza_planta for p in _PALABRAS_GLUTEN)
    if formula_sin_gluten and not traza_menciona_gluten:
        if cfg.get("planta_certificada_sin_gluten"):
            resultados.append({"nivel": "ok", "mensaje": (
                "Libre de Gluten: fórmula sin gluten y planta certificada/validada "
                "— apto para rotular \"Libre de Gluten\".")})
        else:
            resultados.append({"nivel": "info", "mensaje": (
                "ℹ️ La fórmula es libre de gluten, pero para rotular \"Libre de "
                "Gluten\" se requiere certificación/análisis de planta "
                "(< 5 ppm, según RSA).")})

    return resultados
