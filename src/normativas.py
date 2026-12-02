"""
Módulo de normativas de etiquetado nutricional.

Cada normativa es una función que recibe:
  - tabla_100g:   dict nutriente→valor por 100g
  - tabla_porcion: dict nutriente→valor por porción
  - critico:      bool — ¿producto es "crítico"? (afecta sellos)

Retorna una lista de dicts:
  [{"categoria": "Sello"|"Destacador", "nombre": str, "resultado": str}, ...]
"""

from __future__ import annotations

from src.etiquetado import TIPO_COLORANTE, TIPO_EDULCORANTE


# ══════════════════════════════════════════════════════════════════════════════
# CHILE — Ley 20.606 / RSA Art. 120
# ══════════════════════════════════════════════════════════════════════════════

def _chile_ley_20606(
    tabla_100g: dict[str, float],
    tabla_porcion: dict[str, float],
    critico: bool,
) -> list[dict]:
    """
    Calcula sellos y destacadores según normativa chilena.

    Sellos: aplican por 100 g.
    Destacadores: aplican por porción (o por 50 g si energía/porción < 30 kcal).
    """
    resultados: list[dict] = []

    # ── Abreviaturas ──────────────────────────────────────────────────────────
    d = tabla_100g       # "D" = por 100g
    e = tabla_porcion    # "E" = por porción

    # ══════════════════════════════════════════════════════════════════════════
    # SELLOS (etiquetas de advertencia, por 100g)
    # ══════════════════════════════════════════════════════════════════════════

    # Alto en Calorías
    if not critico:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Calorías",
                           "resultado": "Sin sello"})
    elif d.get("energia_kcal", 0) >= 275:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Calorías",
                           "resultado": "Con Sello"})
    else:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Calorías",
                           "resultado": "Sin Sello"})

    # Alto en Grasas Saturadas
    if not critico:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Grasas Saturadas",
                           "resultado": "Sin sello"})
    elif d.get("grasa_saturada_g", 0) >= 4:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Grasas Saturadas",
                           "resultado": "Con Sello"})
    else:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Grasas Saturadas",
                           "resultado": "Sin Sello"})

    # Alto en Azúcares
    if not critico:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Azúcares",
                           "resultado": "Sin sello"})
    elif d.get("azucares_totales_g", 0) >= 10:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Azúcares",
                           "resultado": "Con Sello"})
    else:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Azúcares",
                           "resultado": "Sin Sello"})

    # Alto en Sodio (NO depende de "Crítico")
    if d.get("sodio_mg", 0) >= 400:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Sodio",
                           "resultado": "Con Sello"})
    else:
        resultados.append({"categoria": "Sello", "nombre": "Alto en Sodio",
                           "resultado": "Sin Sello"})

    # ══════════════════════════════════════════════════════════════════════════
    # DESTACADORES (claims positivos)
    # ══════════════════════════════════════════════════════════════════════════

    # Si energía por porción < 30 kcal → se usan valores "por 50g" (= 100g × 0.5)
    energia_porcion = e.get("energia_kcal", 0)
    bajo_30_kcal = energia_porcion < 30

    # ── Libre / Bajo en Grasa Total ──────────────────────────────────────────
    if bajo_30_kcal:
        grasa_ref = d.get("grasa_total_g", 0) * 0.5     # por 50g
        col_ref   = d.get("colesterol_mg", 0) * 0.5     # por 50g
    else:
        grasa_ref = e.get("grasa_total_g", 0)            # por porción
        col_ref   = e.get("colesterol_mg", 0)            # por porción

    if grasa_ref < 0.5 and col_ref < 0.5:
        res_grasa = "Libre"
    elif grasa_ref <= 3:
        res_grasa = "Bajo"
    else:
        res_grasa = ""
    resultados.append({"categoria": "Destacador", "nombre": "Grasa Total",
                       "resultado": res_grasa})

    # ── Libre / Bajo en Grasa Saturada ───────────────────────────────────────
    if bajo_30_kcal:
        gsat_ref = d.get("grasa_saturada_g", 0) * 0.5
        col_ref2 = d.get("colesterol_mg", 0) * 0.5
    else:
        gsat_ref = e.get("grasa_saturada_g", 0)
        col_ref2 = e.get("colesterol_mg", 0)

    if gsat_ref < 0.5 and col_ref2 < 0.5:
        res_gsat = "Libre"
    elif gsat_ref <= 3:
        res_gsat = "Bajo"
    else:
        res_gsat = ""
    resultados.append({"categoria": "Destacador", "nombre": "Grasa Saturada",
                       "resultado": res_gsat})

    # ── Libre de Ácidos Grasos Trans ─────────────────────────────────────────
    trans_p = e.get("acidos_grasos_trans_g", 0)
    sat_p   = e.get("grasa_saturada_g", 0)
    if trans_p < 0.2 and sat_p < 2:
        res_trans = "Libre"
    else:
        res_trans = ""
    resultados.append({"categoria": "Destacador", "nombre": "Ácidos Grasos Trans",
                       "resultado": res_trans})

    # ── Excelente / Buena Fuente de Fibra Dietética ──────────────────────────
    fibra_p = e.get("fibra_dietetica_g", 0)
    if fibra_p >= 5:
        res_fibra = "Excelente fuente"
    elif fibra_p >= 2.5:
        res_fibra = "Buena fuente"
    else:
        res_fibra = ""
    resultados.append({"categoria": "Destacador", "nombre": "Fibra Dietética",
                       "resultado": res_fibra})

    # ── Prebiótico (fibra soluble) ───────────────────────────────────────────
    fibra_sol_p = e.get("fibra_soluble_g", 0)
    if fibra_sol_p >= 1.5:
        res_prebio = "Prebiótico"
    else:
        res_prebio = ""
    resultados.append({"categoria": "Destacador", "nombre": "Fibra Soluble (Prebiótico)",
                       "resultado": res_prebio})

    # ── Sodio: Libre / Muy bajo / Bajo ───────────────────────────────────────
    sodio_p = e.get("sodio_mg", 0)
    if sodio_p < 5:
        res_sodio = "Libre"
    elif sodio_p <= 35:
        res_sodio = "Muy bajo aporte"
    elif sodio_p <= 140:
        res_sodio = "Bajo"
    else:
        res_sodio = ""
    resultados.append({"categoria": "Destacador", "nombre": "Sodio",
                       "resultado": res_sodio})

    return resultados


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
) -> list[dict]:
    """
    Comprobaciones específicas para Producto.tipo_alimento == "infantil"
    (D.S. 977/1996, Título XXVIII). `ficha` es el FichaEtiquetado consolidado
    del producto (src.etiquetado.consolidar_etiquetado) — de ahí vienen los
    edulcorantes/colorantes declarados; se omiten esas dos comprobaciones si
    no se pasa.

    Retorna [{"nivel": "alerta"|"ok", "mensaje": str}, ...].
    """
    resultados: list[dict] = []

    azucar_anadido = tabla_100g.get("azucares_anadidos_g", 0.0)
    if azucar_anadido > LIMITE_AZUCAR_ANADIDO_INFANTIL_G:
        resultados.append({"nivel": "alerta", "mensaje": (
            f"Azúcares añadidos: {azucar_anadido:.2f} g/100g — la norma restringe "
            "la adición de azúcares en alimentos infantiles (no cuentan los "
            "azúcares intrínsecos de frutas/jugos naturales, que se declaran "
            "aparte como Azúcares Totales).")})
    else:
        resultados.append({"nivel": "ok",
                           "mensaje": "Sin azúcares añadidos."})

    fibra = tabla_100g.get("fibra_dietetica_g", 0.0)
    if fibra > LIMITE_FIBRA_INFANTIL_G:
        resultados.append({"nivel": "alerta", "mensaje": (
            f"Fibra dietética: {fibra:.2f} g/100g supera el límite de "
            f"{LIMITE_FIBRA_INFANTIL_G:g} g/100g recomendado para lactantes/niños "
            "de corta edad — el exceso de fibra está restringido en esta categoría.")})
    else:
        resultados.append({"nivel": "ok",
                           "mensaje": f"Fibra dietética dentro del límite ({fibra:.2f} g/100g)."})

    sodio = tabla_100g.get("sodio_mg", 0.0)
    if sodio > LIMITE_SODIO_INFANTIL_MG:
        resultados.append({"nivel": "alerta", "mensaje": (
            f"Sodio: {sodio:.1f} mg/100g supera el límite de "
            f"{LIMITE_SODIO_INFANTIL_MG:g} mg/100g para alimentación infantil.")})
    else:
        resultados.append({"nivel": "ok",
                           "mensaje": f"Sodio dentro del límite ({sodio:.1f} mg/100g)."})

    if ficha is not None:
        edulcorantes = [a.nombre for a in ficha.alertas if a.tipo == TIPO_EDULCORANTE]
        if edulcorantes:
            resultados.append({"nivel": "alerta", "mensaje": (
                "Edulcorantes no nutritivos no permitidos en alimentación infantil: "
                + ", ".join(edulcorantes) + ".")})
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
