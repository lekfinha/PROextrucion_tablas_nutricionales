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


def _comparar_umbral(valor: float, umbral: float, operador: str) -> bool:
    """`operador` es ">" o ">=" — cualquier otro valor se trata como ">="."""
    return valor > umbral if operador == ">" else valor >= umbral


def _valor_umbral(u: dict, tabla_100g: dict[str, float], operador_default: str) -> bool:
    """
    ¿Se cumple la condición de un umbral, según su "tipo"?
    - "por_100g_100ml" (default, el único tipo que existía hasta ahora):
      compara el valor por 100g/100ml directo contra `umbral`.
    - "pct_energia": (valor_100g × factor_kcal / energía_100g) × 100 — el
      % de la energía total que aporta ese nutriente (ej. azúcares/grasas
      saturadas/trans en NOM-051). Si no hay energía, no dispara.
    - "compuesto_or": dispara si CUALQUIERA de `condiciones` se cumple —
      cada condición es "mg_por_kcal" (valor_100g / energía_100g) o
      "por_100g_100ml" (valor_100g directo), cada una con su propio umbral.
    """
    tipo = u.get("tipo", "por_100g_100ml")
    operador = u.get("operador", operador_default)
    energia_100g = tabla_100g.get("energia_kcal", 0.0)

    if tipo == "por_100g_100ml":
        valor = tabla_100g.get(u["campo"], 0.0)
        return _comparar_umbral(valor, u["umbral"], operador)

    if tipo == "pct_energia":
        if energia_100g <= 0:
            return False
        valor_100g = tabla_100g.get(u["campo"], 0.0)
        factor_kcal = u.get("factor_kcal", 1.0)
        pct = (valor_100g * factor_kcal / energia_100g) * 100.0
        return _comparar_umbral(pct, u["umbral"], operador)

    if tipo == "compuesto_or":
        for cond in u.get("condiciones", []):
            campo = cond.get("campo", u.get("campo"))
            valor_100g = tabla_100g.get(campo, 0.0)
            cond_operador = cond.get("operador", operador)
            cond_tipo = cond["tipo"]
            if cond_tipo == "mg_por_kcal":
                if energia_100g > 0 and _comparar_umbral(
                        valor_100g / energia_100g, cond["umbral"], cond_operador):
                    return True
            elif cond_tipo == "por_100g_100ml":
                if _comparar_umbral(valor_100g, cond["umbral"], cond_operador):
                    return True
        return False

    return False


def _sellos_por_umbral_json(umbrales: list[dict], tabla_100g: dict[str, float],
                            critico: bool, modo_critico: str,
                            operador_default: str) -> list[dict]:
    """
    Una fila "Sello" por cada entrada de `umbrales` (ver
    PERFIL_CL_RSA["sellos_advertencia"]["umbrales_solidos"]).

    `modo_critico`:
    - "por_sello" (Chile): cada umbral verifica su propio
      `requiere_critico` — "Con Sello" si el valor alcanza el umbral Y
      (no requiere_critico O critico es True); si requiere_critico y no
      hay crítico, "Sin sello" (minúscula — reproduce tal cual el texto
      histórico de _chile_ley_20606; cambiarlo rompería la paridad con
      cualquier snapshot/exportación ya generada).
    - "cualquiera_habilita_todos" (México NOM-051 Fase 3): el gate ya se
      resolvió ANTES de llamar a esta función (ver calcular_sellos_json) —
      si se llegó hasta aquí, se evalúan TODOS los umbrales sin mirar su
      `requiere_critico` individual.
    """
    resultados = []
    for u in umbrales:
        nombre = u["nombre"]
        if modo_critico == "por_sello":
            requiere_critico = u.get("requiere_critico", True)
            if requiere_critico and not critico:
                resultados.append({"categoria": "Sello", "nombre": nombre,
                                   "resultado": "Sin sello"})
                continue
        con_sello = _valor_umbral(u, tabla_100g, operador_default)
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
                       tabla_porcion: dict[str, float],
                       bloqueado: bool = False) -> list[dict]:
    """
    Una fila "Destacador" por cada entrada de cfg["claims"]. `bloqueado`:
    si es True (ver calcular_sellos_json — cfg.bloquear_si_tiene_cualquier_sello
    y ya hay al menos un sello o leyenda frontal), ningún claim positivo se
    evalúa: todos quedan en "" aunque el producto los cumpliría en el papel.
    """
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
        resultado = ("" if bloqueado else
                     _evaluar_claim_json(claim, tabla_100g, tabla_porcion, bajo_30_kcal, factor_base))
        resultados.append({"categoria": "Destacador", "nombre": claim["nombre"],
                           "resultado": resultado})
    return resultados


def calcular_sellos_json(perfil: dict, tabla_100g: dict[str, float],
                         tabla_porcion: dict[str, float], critico: bool,
                         es_liquido: bool = False,
                         hay_leyenda_frontal: bool = False) -> list[dict]:
    """
    Sellos de advertencia + destacadores, enteramente guiados por
    perfil["sellos_advertencia"]/perfil["descriptores_nutricionales"].

    `es_liquido`: si es True, evalúa contra `umbrales_liquidos` en vez de
    `umbrales_solidos` — salvo que `umbrales_liquidos` esté vacío/ausente,
    donde se cae a `umbrales_solidos` igual (mejor evaluar con el umbral
    equivocado que no evaluar nada). La señal de sólido/líquido la decide
    el llamador (ver Producto.densidad); este motor solo recibe el booleano.

    `hay_leyenda_frontal`: si el llamador ya calculó que hay al menos una
    leyenda precautoria frontal disparada (ver evaluar_leyendas_frontales_json
    — necesita la ficha de etiquetado, que este motor no tiene), se suma a
    "hay sello" para decidir si bloquear los destacadores (ver abajo).

    `sellos_advertencia.modo_critico`:
    - "por_sello" (default, Chile): cada umbral mira su propio
      requiere_critico (sin cambios de comportamiento).
    - "cualquiera_habilita_todos" (México NOM-051 Fase 3): si
      requiere_ingrediente_anadido es true y el producto NO es "crítico",
      no se evalúa NINGÚN umbral (0 sellos) — ver Producto.critico, la
      señal disponible hoy de "tiene algún ingrediente añadido crítico".
      Si sí lo es, se evalúan TODOS los umbrales de la lista.

    Cada umbral es una entrada genérica — ver _valor_umbral() para los
    "tipo" soportados ("por_100g_100ml"/"pct_energia"/"compuesto_or"). Un
    perfil clonado puede agregar cualquier campo de la tabla nutricional a
    cualquiera de las dos listas y se evalúa automáticamente, sin tocar
    este código.

    `descriptores_nutricionales.bloquear_si_tiene_cualquier_sello`: si es
    true y hay al menos un "Con Sello" (o `hay_leyenda_frontal`), todos los
    destacadores quedan en "" — un producto con sello no puede, además,
    lucir un claim positivo (Libre/Bajo/Excelente fuente...).
    """
    sellos_cfg = perfil.get("sellos_advertencia", {})
    sellos_resultados: list[dict] = []
    if sellos_cfg.get("activo", True):
        modo_critico = sellos_cfg.get("modo_critico", "por_sello")
        requiere_anadido = sellos_cfg.get("requiere_ingrediente_anadido", True)
        gateado = (modo_critico == "cualquiera_habilita_todos"
                  and requiere_anadido and not critico)
        if not gateado:
            umbrales = sellos_cfg.get("umbrales_liquidos") if es_liquido else None
            if not umbrales:
                umbrales = sellos_cfg.get("umbrales_solidos", [])
            operador_default = sellos_cfg.get("operador", ">=")
            sellos_resultados = _sellos_por_umbral_json(
                umbrales, tabla_100g, critico, modo_critico, operador_default)

    cfg_desc = perfil.get("descriptores_nutricionales", {})
    hay_sello = any(r["resultado"] == "Con Sello" for r in sellos_resultados)
    bloqueado = (cfg_desc.get("bloquear_si_tiene_cualquier_sello", False)
                and (hay_sello or hay_leyenda_frontal))

    return sellos_resultados + _destacadores_json(cfg_desc, tabla_100g, tabla_porcion, bloqueado)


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

    `obligatorios_siempre` (ej. Colombia Res. 2492: Vitamina A/D, Hierro,
    Calcio, Zinc) fuerza su fila en la tabla aunque el producto no lo
    declare en absoluto (ni una entrada en aportes_100g) — se sintetiza un
    aporte de 0 para que se muestre "0" / "0% DDR" en vez de desaparecer.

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
    for nombre in set(aportes_100g) | obligatorios:
        reg = aportes_100g.get(nombre, {})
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


def evaluar_leyendas_frontales_json(perfil: dict, ficha) -> list[str]:
    """
    Leyendas precautorias de CARA FRONTAL (ej. "CONTIENE EDULCORANTES, NO
    RECOMENDABLE EN NIÑOS") — perfil["sellos_advertencia"]["leyendas_frontales_extra"].
    Distintas de ingredientes_y_aditivos.leyendas_obligatorias: estas van
    junto a los sellos (fuera del envase), no en el párrafo de ingredientes.

    `ficha`: el FichaEtiquetado de src.etiquetado.consolidar_etiquetado —
    se leen sus `alertas` ya consolidadas, nunca se recorre el árbol BOM de
    nuevo aquí.

    Triggers soportados:
    - "edulcorantes_o_polioles": algún edulcorante no nutritivo o
      polialcohol presente (alertas de tipo TIPO_EDULCORANTE/TIPO_POLIALCOHOL
      — no dependen de ninguna leyenda_obligatoria configurada).
    - "cafeina_taurina": el perfil debe declarar una entrada
      {"trigger": "flag_ingrediente", "flag": "cafeina_taurina"} en
      ingredientes_y_aditivos.leyendas_obligatorias (como CL_RSA y
      MX_NOM051) para que la ficha traiga la alerta correspondiente —
      si no, esta leyenda frontal nunca encuentra nada que disparar.

    Retorna la lista de textos (vacía si ninguno se disparó) en el orden
    del perfil.
    """
    reglas = perfil.get("sellos_advertencia", {}).get("leyendas_frontales_extra", [])
    salidas: list[str] = []
    for regla in reglas:
        trigger = regla.get("trigger")
        disparada = False
        if trigger == "edulcorantes_o_polioles":
            disparada = any(a.tipo in (TIPO_EDULCORANTE, TIPO_POLIALCOHOL) for a in ficha.alertas)
        elif trigger == "cafeina_taurina":
            disparada = any(a.tipo == TIPO_ADVERTENCIA and a.nombre == LEYENDA_CAFEINA
                            for a in ficha.alertas)
        if disparada:
            salidas.append(regla["texto"])
    return salidas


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
# PERFIL_MX_NOM051 — México, NOM-051-SCFI/SSA1-2010 (Modificación 2020 / Fase 3)
#
# Primer perfil que de verdad ejercita las extensiones genéricas del motor
# (modo_critico="cualquiera_habilita_todos", tipo="pct_energia"/"compuesto_or",
# leyendas_frontales_extra, bloquear_si_tiene_cualquier_sello) — sirven de
# plantilla para Colombia/Argentina más adelante sin tocar el motor de nuevo.
# ══════════════════════════════════════════════════════════════════════════════

# VNR (Valores Nutrimentales de Referencia) oficiales NOM-051 — distintos de
# los DDR chilenos (Codex/FDA): no se derivan de DDR_RSA_CHILE a propósito.
_VNR_MX_NOM051: list[dict] = [
    {"nombre": "Vitamina A",                 "unidad": "µg",  "ddr": 568.0},
    {"nombre": "Vitamina C",                 "unidad": "mg",  "ddr": 60.0},
    {"nombre": "Vitamina D",                 "unidad": "µg",  "ddr": 5.6},
    {"nombre": "Vitamina E",                 "unidad": "mg",  "ddr": 11.0},
    {"nombre": "Vitamina K",                 "unidad": "µg",  "ddr": 78.0},
    {"nombre": "Tiamina (Vitamina B1)",      "unidad": "mg",  "ddr": 1.0},
    {"nombre": "Riboflavina (Vitamina B2)",  "unidad": "mg",  "ddr": 1.1},
    {"nombre": "Niacina (Vitamina B3)",      "unidad": "mg",  "ddr": 13.0},
    {"nombre": "Vitamina B6",                "unidad": "mg",  "ddr": 1.1},
    {"nombre": "Ácido Fólico (Vitamina B9)", "unidad": "µg",  "ddr": 380.0},
    {"nombre": "Vitamina B12",               "unidad": "µg",  "ddr": 2.1},
    {"nombre": "Biotina",                    "unidad": "µg",  "ddr": 30.0},
    {"nombre": "Ácido Pantoténico",          "unidad": "mg",  "ddr": 4.0},
    {"nombre": "Calcio",                     "unidad": "mg",  "ddr": 900.0},
    {"nombre": "Hierro",                     "unidad": "mg",  "ddr": 17.0},
    {"nombre": "Fósforo",                    "unidad": "mg",  "ddr": 700.0},
    {"nombre": "Yodo",                       "unidad": "µg",  "ddr": 130.0},
    {"nombre": "Magnesio",                   "unidad": "mg",  "ddr": 248.0},
    {"nombre": "Potasio",                    "unidad": "mg",  "ddr": 3500.0},
    {"nombre": "Zinc",                       "unidad": "mg",  "ddr": 10.0},
    {"nombre": "Selenio",                    "unidad": "µg",  "ddr": 41.0},
    {"nombre": "Cobre",                      "unidad": "mg",  "ddr": 0.65},
]

# Los 8 grupos de alérgenos oficiales de México — a propósito NO derivados
# de DECLARABLES (que trae gluten desglosado en 5 cereales + sulfitos, un
# catálogo pensado para Chile): acá son exactamente 8, sin desglose de
# cereales, con "Cacahuate (Maní)" como lo nombra la norma mexicana.
_GRUPOS_ALERGENOS_MX: list[dict] = [
    {"nombre": "Cereales que Contienen Gluten", "codigo": "gluten"},
    {"nombre": "Crustáceos",                    "codigo": "crustaceos"},
    {"nombre": "Huevo",                         "codigo": "huevo"},
    {"nombre": "Pescado",                       "codigo": "pescado"},
    {"nombre": "Cacahuate (Maní)",               "codigo": "mani"},
    {"nombre": "Soya",                           "codigo": "soya"},
    {"nombre": "Leche",                          "codigo": "leche"},
    {"nombre": "Frutos de Cáscara (Nueces)",     "codigo": "frutos_secos"},
]

# Mismos 8 grupos que México, salvo el nombre de maní: Colombia (Res. 810)
# no usa "Cacahuate", que es terminología exclusivamente mexicana.
_GRUPOS_ALERGENOS_CO: list[dict] = [
    {**g, "nombre": "Maní"} if g["codigo"] == "mani" else g
    for g in _GRUPOS_ALERGENOS_MX
]


# Compartidos entre perfiles que usan sellos "pct_energia"/"compuesto_or"
# (hoy México y Colombia) — un umbral de sello generado a partir de un
# nombre/campo/factor, sin repetir la forma del dict en cada perfil nuevo.
def _sello_pct_energia(campo, nombre, factor_kcal, umbral):
    return {"campo": campo, "nombre": nombre, "tipo": "pct_energia",
           "factor_kcal": factor_kcal, "umbral": umbral}


def _sello_sodio(umbral_absoluto, nombre="Exceso Sodio"):
    return {"campo": "sodio_mg", "nombre": nombre, "tipo": "compuesto_or",
           "condiciones": [
               {"tipo": "mg_por_kcal", "umbral": 1.0},
               {"tipo": "por_100g_100ml", "umbral": umbral_absoluto},
           ]}


def _construir_perfil_mx_nom051() -> dict:
    colorantes_criticos = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_COLORANTE]
    edulcorantes_no_nutritivos = [c for c, (_, t) in DECLARABLES.items()
                                  if t == TIPO_EDULCORANTE]
    polialcoholes = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_POLIALCOHOL]
    ddr = {d["nombre"]: {"unidad": d["unidad"], "ddr": d["ddr"]} for d in _VNR_MX_NOM051}

    return {
        "metadata": {
            "codigo": "MX_NOM051",
            "nombre": "México - NOM-051 (Mod. 2020 / Fase 3)",
            "pais": "México",
            "idioma_etiqueta": "es",
        },
        "tabla_nutricional": {
            "base_principal": "100g_y_porcion",
            "estrategia_redondeo": "estandar",
            "mostrar_pct_ddr_macros": False,
            "nutrientes_siempre_visibles": [
                "energia_kcal", "proteinas_g", "grasa_total_g", "grasa_saturada_g",
                "acidos_grasos_trans_g", "carbohidratos_disp_g", "azucares_totales_g",
                "azucares_anadidos_g", "fibra_dietetica_g", "sodio_mg",
            ],
            "reglas_condicionales": [],
            "factores_energia": {"proteinas_g": 4.0, "grasa_total_g": 9.0,
                                 "carbohidratos_disp_g": 4.0, "fibra_dietetica_g": 2.0},
        },
        "sellos_advertencia": {
            "activo": True,
            "base_evaluacion": "100g_100ml",
            "requiere_ingrediente_anadido": True,
            "modo_critico": "cualquiera_habilita_todos",
            "operador": ">=",
            "umbrales_solidos": [
                {"campo": "energia_kcal", "umbral": 275, "nombre": "Exceso Calorías"},
                _sello_pct_energia("azucares_totales_g", "Exceso Azúcares", 4.0, 10.0),
                _sello_pct_energia("grasa_saturada_g", "Exceso Grasas Saturadas", 9.0, 10.0),
                _sello_pct_energia("acidos_grasos_trans_g", "Exceso Grasas Trans", 9.0, 1.0),
                _sello_sodio(300.0),
            ],
            "umbrales_liquidos": [
                {"campo": "energia_kcal", "umbral": 70.0, "nombre": "Exceso Calorías"},
                _sello_pct_energia("azucares_totales_g", "Exceso Azúcares", 4.0, 10.0),
                _sello_pct_energia("grasa_saturada_g", "Exceso Grasas Saturadas", 9.0, 10.0),
                _sello_pct_energia("acidos_grasos_trans_g", "Exceso Grasas Trans", 9.0, 1.0),
                _sello_sodio(100.0),
            ],
            "leyendas_frontales_extra": [
                {"trigger": "edulcorantes_o_polioles",
                 "texto": "CONTIENE EDULCORANTES, NO RECOMENDABLE EN NIÑOS"},
                {"trigger": "cafeina_taurina",
                 "texto": "CONTIENE CAFEÍNA EVITAR EN NIÑOS"},
            ],
        },
        "micronutrientes": {
            "umbral_minimo_declaracion_pct": 5.0,
            "obligatorios_siempre": [],
            "ddr": ddr,
        },
        "alergenos": {
            "grupos_oficiales": _GRUPOS_ALERGENOS_MX,
            "umbral_sulfitos_mg_kg": 10.0,
            "destacar_en_lista_ingredientes": True,
            "mostrar_bloque_contiene": True,
            "prefijo_contiene": "CONTIENE:",
            "prefijo_trazas": "PUEDE CONTENER:",
        },
        "ingredientes_y_aditivos": {
            "umbral_desglose_compuesto_pct": 5.0,
            "destacar_negrita": {
                "edulcorantes_no_nutritivos": False,
                "colorantes_criticos": False,
                "alergenos": True,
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
            "bloquear_si_tiene_cualquier_sello": True,
            "base_alternativa_bajo_30kcal_porcion": {
                "activo": True, "umbral_kcal_porcion": 30, "factor_base_g": 50,
            },
            "claims": copy.deepcopy(_construir_perfil_cl_rsa()["descriptores_nutricionales"]["claims"]),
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


PERFIL_MX_NOM051: dict = _construir_perfil_mx_nom051()


def obtener_perfil_mx_nom051() -> dict:
    """Copia profunda de PERFIL_MX_NOM051 — mismo motivo que
    obtener_perfil_cl_rsa()."""
    return copy.deepcopy(PERFIL_MX_NOM051)


# ══════════════════════════════════════════════════════════════════════════════
# PERFIL_CO_RES2492 — Colombia, Res. 810 de 2021 modificada por Res. 2492 de 2022
#
# Mismo patrón que MX_NOM051: modo_critico="cualquiera_habilita_todos",
# sellos "pct_energia"/"compuesto_or", leyendas_frontales_extra. La única
# diferencia estructural es que Colombia NO tiene octágono de calorías (solo
# azúcares/grasas saturadas/grasas trans/sodio) y su leyenda de edulcorantes
# no depende de ningún crítico añadido (ver evaluar_leyendas_frontales_json).
# ══════════════════════════════════════════════════════════════════════════════

# VRN (Valores de Referencia de Nutrientes) oficiales Res. 810/2021 —
# distintos tanto de los DDR chilenos como del VNR mexicano.
_VNR_CO_RES2492: list[dict] = [
    {"nombre": "Vitamina A",                 "unidad": "µg",  "ddr": 800.0},
    {"nombre": "Vitamina C",                 "unidad": "mg",  "ddr": 90.0},
    {"nombre": "Vitamina D",                 "unidad": "µg",  "ddr": 15.0},
    {"nombre": "Vitamina E",                 "unidad": "mg",  "ddr": 15.0},
    {"nombre": "Vitamina K",                 "unidad": "µg",  "ddr": 120.0},
    {"nombre": "Tiamina (Vitamina B1)",      "unidad": "mg",  "ddr": 1.2},
    {"nombre": "Riboflavina (Vitamina B2)",  "unidad": "mg",  "ddr": 1.3},
    {"nombre": "Niacina (Vitamina B3)",      "unidad": "mg",  "ddr": 16.0},
    {"nombre": "Vitamina B6",                "unidad": "mg",  "ddr": 1.7},
    {"nombre": "Ácido Fólico (Vitamina B9)", "unidad": "µg",  "ddr": 400.0},
    {"nombre": "Vitamina B12",               "unidad": "µg",  "ddr": 2.4},
    {"nombre": "Biotina",                    "unidad": "µg",  "ddr": 30.0},
    {"nombre": "Ácido Pantoténico",          "unidad": "mg",  "ddr": 5.0},
    {"nombre": "Calcio",                     "unidad": "mg",  "ddr": 1000.0},
    {"nombre": "Hierro",                     "unidad": "mg",  "ddr": 18.0},
    {"nombre": "Fósforo",                    "unidad": "mg",  "ddr": 700.0},
    {"nombre": "Yodo",                       "unidad": "µg",  "ddr": 150.0},
    {"nombre": "Magnesio",                   "unidad": "mg",  "ddr": 400.0},
    {"nombre": "Potasio",                    "unidad": "mg",  "ddr": 3500.0},
    {"nombre": "Zinc",                       "unidad": "mg",  "ddr": 11.0},
    {"nombre": "Selenio",                    "unidad": "µg",  "ddr": 55.0},
    {"nombre": "Cobre",                      "unidad": "mg",  "ddr": 0.9},
]


def _construir_perfil_co_res2492() -> dict:
    colorantes_criticos = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_COLORANTE]
    edulcorantes_no_nutritivos = [c for c, (_, t) in DECLARABLES.items()
                                  if t == TIPO_EDULCORANTE]
    polialcoholes = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_POLIALCOHOL]
    ddr = {d["nombre"]: {"unidad": d["unidad"], "ddr": d["ddr"]} for d in _VNR_CO_RES2492}

    def _umbrales(sodio_absoluto):
        return [
            _sello_pct_energia("azucares_totales_g", "Exceso en Azúcares", 4.0, 10.0),
            _sello_pct_energia("grasa_saturada_g", "Exceso en Grasas Saturadas", 9.0, 10.0),
            _sello_pct_energia("acidos_grasos_trans_g", "Exceso en Grasas Trans", 9.0, 1.0),
            _sello_sodio(sodio_absoluto, "Exceso en Sodio"),
        ]

    return {
        "metadata": {
            "codigo": "CO_RES2492",
            "nombre": "Colombia - Res. 810 / Res. 2492",
            "pais": "Colombia",
            "idioma_etiqueta": "es",
        },
        "tabla_nutricional": {
            "base_principal": "100g_y_porcion",
            "estrategia_redondeo": "estandar",
            "mostrar_pct_ddr_macros": False,
            "nutrientes_siempre_visibles": [
                "energia_kcal", "grasa_total_g", "grasa_saturada_g",
                "acidos_grasos_trans_g", "carbohidratos_disp_g", "fibra_dietetica_g",
                "azucares_totales_g", "azucares_anadidos_g", "proteinas_g", "sodio_mg",
            ],
            "reglas_condicionales": [],
            "factores_energia": {"proteinas_g": 4.0, "grasa_total_g": 9.0,
                                 "carbohidratos_disp_g": 4.0, "fibra_dietetica_g": 2.0},
        },
        "sellos_advertencia": {
            "activo": True,
            "base_evaluacion": "100g_100ml",
            "requiere_ingrediente_anadido": True,
            "modo_critico": "cualquiera_habilita_todos",
            "operador": ">=",
            # Colombia no tiene octágono de calorías — solo los 4 de abajo.
            "umbrales_solidos": _umbrales(300.0),
            "umbrales_liquidos": _umbrales(100.0),
            "leyendas_frontales_extra": [
                {"trigger": "edulcorantes_o_polioles", "texto": "CONTIENE EDULCORANTES"},
            ],
        },
        "micronutrientes": {
            "umbral_minimo_declaracion_pct": 5.0,
            "obligatorios_siempre": ["Vitamina A", "Vitamina D", "Hierro", "Calcio", "Zinc"],
            "ddr": ddr,
        },
        "alergenos": {
            "grupos_oficiales": _GRUPOS_ALERGENOS_CO,
            "umbral_sulfitos_mg_kg": 10.0,
            "destacar_en_lista_ingredientes": True,
            "mostrar_bloque_contiene": True,
            "prefijo_contiene": "CONTIENE:",
            "prefijo_trazas": "PUEDE CONTENER:",
        },
        "ingredientes_y_aditivos": {
            "umbral_desglose_compuesto_pct": 5.0,
            "destacar_negrita": {
                "edulcorantes_no_nutritivos": False,
                "colorantes_criticos": False,
                "alergenos": True,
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
            "bloquear_si_tiene_cualquier_sello": True,
            "base_alternativa_bajo_30kcal_porcion": {
                "activo": True, "umbral_kcal_porcion": 30, "factor_base_g": 50,
            },
            "claims": copy.deepcopy(_construir_perfil_cl_rsa()["descriptores_nutricionales"]["claims"]),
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


PERFIL_CO_RES2492: dict = _construir_perfil_co_res2492()


def obtener_perfil_co_res2492() -> dict:
    """Copia profunda de PERFIL_CO_RES2492 — mismo motivo que
    obtener_perfil_cl_rsa()."""
    return copy.deepcopy(PERFIL_CO_RES2492)


# ══════════════════════════════════════════════════════════════════════════════
# PERFIL_AR_LEY27642 — Argentina, Ley 27.642 (Decreto 151/2022 — Etapa 2 /
# Perfil OPS)
#
# Mismo patrón que México/Colombia: modo_critico="cualquiera_habilita_todos",
# sellos "pct_energia"/"compuesto_or", leyendas_frontales_extra
# independientes de críticos añadidos. Diferencias propias de Argentina:
# SÍ tiene octágono de calorías (como México) y de grasas TOTALES (que
# ningún otro perfil usa), pero NO tiene octágono de grasas trans; y sus 8
# grupos de alérgenos se desglosan igual que Chile (cereales con gluten por
# separado + sulfitos), solo con "Soja"/"Frutas Secas" en vez de
# "Soya"/"Frutos Secos".
# ══════════════════════════════════════════════════════════════════════════════

# VDR (Valores Diarios de Referencia) Mercosur / Código Alimentario
# Argentino — distintos de los tres catálogos anteriores.
_VNR_AR_LEY27642: list[dict] = [
    {"nombre": "Vitamina A",                 "unidad": "µg",  "ddr": 600.0},
    {"nombre": "Vitamina C",                 "unidad": "mg",  "ddr": 45.0},
    {"nombre": "Vitamina D",                 "unidad": "µg",  "ddr": 5.0},
    {"nombre": "Vitamina E",                 "unidad": "mg",  "ddr": 10.0},
    {"nombre": "Vitamina K",                 "unidad": "µg",  "ddr": 65.0},
    {"nombre": "Tiamina (Vitamina B1)",      "unidad": "mg",  "ddr": 1.2},
    {"nombre": "Riboflavina (Vitamina B2)",  "unidad": "mg",  "ddr": 1.3},
    {"nombre": "Niacina (Vitamina B3)",      "unidad": "mg",  "ddr": 16.0},
    {"nombre": "Vitamina B6",                "unidad": "mg",  "ddr": 1.3},
    {"nombre": "Ácido Fólico (Vitamina B9)", "unidad": "µg",  "ddr": 240.0},
    {"nombre": "Vitamina B12",               "unidad": "µg",  "ddr": 2.4},
    {"nombre": "Biotina",                    "unidad": "µg",  "ddr": 30.0},
    {"nombre": "Ácido Pantoténico",          "unidad": "mg",  "ddr": 5.0},
    {"nombre": "Calcio",                     "unidad": "mg",  "ddr": 1000.0},
    {"nombre": "Hierro",                     "unidad": "mg",  "ddr": 14.0},
    {"nombre": "Fósforo",                    "unidad": "mg",  "ddr": 700.0},
    {"nombre": "Yodo",                       "unidad": "µg",  "ddr": 130.0},
    {"nombre": "Magnesio",                   "unidad": "mg",  "ddr": 260.0},
    {"nombre": "Potasio",                    "unidad": "mg",  "ddr": 3500.0},
    {"nombre": "Zinc",                       "unidad": "mg",  "ddr": 7.0},
    {"nombre": "Selenio",                    "unidad": "µg",  "ddr": 34.0},
    {"nombre": "Cobre",                      "unidad": "mg",  "ddr": 0.9},
]

# Mismo desglose de DECLARABLES que Chile (gluten por cereal + sulfitos),
# con la terminología argentina del CAA Art. 235 séptimo: "Soja" en vez de
# "Soya" y "Frutas Secas" en vez de "Frutos Secos" — el resto de nombres
# (Maní, Gluten, Trigo, Avena, Cebada, Centeno, Espelta, Huevo, Leche,
# Sulfitos, Crustáceos, Pescado) ya coincide con DECLARABLES.
_RENOMBRES_ALERGENOS_AR: dict[str, str] = {"soya": "Soja", "frutos_secos": "Frutas Secas"}


def _construir_perfil_ar_ley27642() -> dict:
    colorantes_criticos = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_COLORANTE]
    edulcorantes_no_nutritivos = [c for c, (_, t) in DECLARABLES.items()
                                  if t == TIPO_EDULCORANTE]
    polialcoholes = [c for c, (_, t) in DECLARABLES.items() if t == TIPO_POLIALCOHOL]
    ddr = {d["nombre"]: {"unidad": d["unidad"], "ddr": d["ddr"]} for d in _VNR_AR_LEY27642}
    grupos_oficiales = [
        {"nombre": _RENOMBRES_ALERGENOS_AR.get(codigo, nombre), "codigo": codigo}
        for codigo, (nombre, t) in DECLARABLES.items() if t == TIPO_ALERGENO
    ]

    def _umbrales(umbral_calorias, sodio_absoluto):
        return [
            _sello_pct_energia("azucares_totales_g", "Exceso en Azúcares", 4.0, 10.0),
            _sello_pct_energia("grasa_total_g", "Exceso en Grasas Totales", 9.0, 30.0),
            _sello_pct_energia("grasa_saturada_g", "Exceso en Grasas Saturadas", 9.0, 10.0),
            _sello_sodio(sodio_absoluto, "Exceso en Sodio"),
            {"campo": "energia_kcal", "umbral": umbral_calorias, "nombre": "Exceso en Calorías"},
        ]

    return {
        "metadata": {
            "codigo": "AR_LEY27642",
            "nombre": "Argentina - Ley 27.642 (Etiquetado Frontal)",
            "pais": "Argentina",
            "idioma_etiqueta": "es",
        },
        "tabla_nutricional": {
            "base_principal": "100g_y_porcion",
            "estrategia_redondeo": "estandar",
            "mostrar_pct_ddr_macros": True,
            "nutrientes_siempre_visibles": [
                "energia_kcal", "carbohidratos_disp_g", "azucares_totales_g",
                "azucares_anadidos_g", "proteinas_g", "grasa_total_g", "grasa_saturada_g",
                "acidos_grasos_trans_g", "fibra_dietetica_g", "sodio_mg",
            ],
            "reglas_condicionales": [],
            "factores_energia": {"proteinas_g": 4.0, "grasa_total_g": 9.0,
                                 "carbohidratos_disp_g": 4.0, "fibra_dietetica_g": 2.0},
        },
        "sellos_advertencia": {
            "activo": True,
            "base_evaluacion": "100g_100ml",
            "requiere_ingrediente_anadido": True,
            "modo_critico": "cualquiera_habilita_todos",
            "operador": ">=",
            # Argentina SÍ tiene calorías y grasas totales; NO tiene trans.
            "umbrales_solidos": _umbrales(275.0, 300.0),
            "umbrales_liquidos": _umbrales(25.0, 40.0),
            "leyendas_frontales_extra": [
                {"trigger": "edulcorantes_o_polioles",
                 "texto": "CONTIENE EDULCORANTES, NO RECOMENDABLE EN NIÑOS/AS"},
                {"trigger": "cafeina_taurina",
                 "texto": "CONTIENE CAFEÍNA. EVITAR EN NIÑOS/AS"},
            ],
        },
        "micronutrientes": {
            "umbral_minimo_declaracion_pct": 5.0,
            "obligatorios_siempre": [],
            "ddr": ddr,
        },
        "alergenos": {
            "grupos_oficiales": grupos_oficiales,
            "umbral_sulfitos_mg_kg": 10.0,
            "destacar_en_lista_ingredientes": True,
            "mostrar_bloque_contiene": True,
            "prefijo_contiene": "CONTIENE:",
            "prefijo_trazas": "PUEDE CONTENER:",
        },
        "ingredientes_y_aditivos": {
            "umbral_desglose_compuesto_pct": 5.0,
            "destacar_negrita": {
                "edulcorantes_no_nutritivos": False,
                "colorantes_criticos": False,
                "alergenos": True,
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
            "bloquear_si_tiene_cualquier_sello": True,
            "base_alternativa_bajo_30kcal_porcion": {
                "activo": True, "umbral_kcal_porcion": 30, "factor_base_g": 50,
            },
            "claims": copy.deepcopy(_construir_perfil_cl_rsa()["descriptores_nutricionales"]["claims"]),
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


PERFIL_AR_LEY27642: dict = _construir_perfil_ar_ley27642()


def obtener_perfil_ar_ley27642() -> dict:
    """Copia profunda de PERFIL_AR_LEY27642 — mismo motivo que
    obtener_perfil_cl_rsa()."""
    return copy.deepcopy(PERFIL_AR_LEY27642)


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
