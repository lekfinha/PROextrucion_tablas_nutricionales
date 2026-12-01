"""
Aporte nutricional por componente de receta (base de la matriz comparativa y
del optimizador de fórmulas).

Separa tres pasos para poder reutilizarlos sin tocar la base de datos:

  1. cargar_datos():  lee de la BD los coeficientes de cada componente
                      (valor por 100 g de cada nutriente + humedad). Devuelve
                      solo datos simples (floats/strings), no objetos ORM.
  2. calcular():      función pura: dados los % de la receta y la humedad final
                      calcula merma, factor y el aporte de cada componente.
  3. construir_matriz(): arma las filas listas para mostrar.

Consistencia con el modelo (Producto.tabla_nutricional_100g):
    nutriente_final = Σ(prop_i × nutriente_i) × factor_concentracion
    factor = 1 / (1 − merma),  merma = max(0, Σ(prop_i × humedad_i) − humedad_final)
El factor se aplica a cada celda, de modo que el Total (suma horizontal de los
componentes) coincide exactamente con la tabla nutricional del producto.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from src.models.ingrediente import Ingrediente
from src.models.producto import Producto, NUTRIENTES, ETIQUETAS_NUTRIENTES


def cargar_datos(session: Session, componentes: list[dict]) -> dict:
    """
    componentes: [{"tipo": "ingrediente"|"producto", "id": int,
                   "nombre": str, "pct": float (0–100)}, ...]

    Retorna:
        {
          "columnas":  [{"tipo", "id", "nombre", "pct"}, ...],  # los que existen en BD
          "humedades": [float, ...],                 # fracción, por componente
          "coef":      {clave: [valor por 100 g de cada componente]},
          "etiquetas": {clave: "Etiqueta (unidad)"},
        }
    Las claves son los nutrientes del modelo y "micro_<id>" para micronutrientes
    (solo los que algún componente aporta).
    """
    columnas: list[dict] = []
    humedades: list[float] = []
    valores_comp: list[dict[str, float]] = []
    micros_comp: list[dict[int, float]] = []
    micro_info: dict[int, tuple[str, str]] = {}

    for c in componentes:
        if c["tipo"] == "ingrediente":
            ing = session.get(Ingrediente, c["id"])
            if ing is None:
                continue
            valores = {n: getattr(ing, n, 0.0) or 0.0 for n in NUTRIENTES}
            micros = {}
            for im in ing.micronutrientes:
                micros[im.micronutriente.id] = im.cantidad_100g
                micro_info[im.micronutriente.id] = (
                    im.micronutriente.nombre, im.micronutriente.unidad)
            humedad = ing.humedad_porcentaje or 0.0
        else:
            hijo = session.get(Producto, c["id"])
            if hijo is None:
                continue
            valores = hijo.tabla_nutricional_100g()
            micros = {}
            for mid, r in hijo.micronutrientes_efectivos_100g().items():
                micros[mid] = r["cantidad_100g"]
                micro_info[mid] = (r["micro"].nombre, r["micro"].unidad)
            humedad = hijo.humedad_final or 0.0

        columnas.append({"tipo": c["tipo"], "id": c["id"],
                         "nombre": c["nombre"], "pct": c["pct"]})
        humedades.append(humedad)
        valores_comp.append(valores)
        micros_comp.append(micros)

    coef = {n: [v[n] for v in valores_comp] for n in NUTRIENTES}
    etiquetas = {n: ETIQUETAS_NUTRIENTES[n] for n in NUTRIENTES}
    for mid, (nombre, unidad) in sorted(micro_info.items(), key=lambda kv: kv[1][0]):
        valores = [m.get(mid, 0.0) for m in micros_comp]
        if any(v > 0 for v in valores):
            coef[f"micro_{mid}"] = valores
            etiquetas[f"micro_{mid}"] = f"{nombre} ({unidad})"
    return {"columnas": columnas, "humedades": humedades,
            "coef": coef, "etiquetas": etiquetas}


def calcular(datos: dict, pcts: list[float], humedad_final: float) -> dict:
    """
    Función pura. `pcts` va alineado con datos["columnas"] (en %, 0–100).

    Retorna {"merma", "factor" (None si la merma es ≥ 1), "humedad_ponderada",
             "celdas": {clave: [aporte de cada componente, ya con factor]},
             "totales": {clave: suma}}
    """
    props = [p / 100.0 for p in pcts]
    humedad_pond = sum(p * h for p, h in zip(props, datos["humedades"]))
    merma = max(0.0, humedad_pond - humedad_final)
    res = {"merma": merma, "humedad_ponderada": humedad_pond, "factor": None,
           "celdas": {}, "totales": {}}
    if merma >= 1.0:
        return res
    factor = 1.0 / (1.0 - merma) if merma > 0 else 1.0
    res["factor"] = factor
    for clave, a in datos["coef"].items():
        celdas = [p * ai * factor for p, ai in zip(props, a)]
        res["celdas"][clave] = celdas
        res["totales"][clave] = sum(celdas)
    return res


def construir_matriz(session: Session, componentes: list[dict],
                     humedad_final: float) -> dict:
    """
    Matriz lista para mostrar. humedad_final: fracción (0.03 = 3%).

    Retorna:
        {
          "columnas": [{"tipo", "id", "nombre", "pct"}, ...],
          "filas": [{"clave", "etiqueta", "celdas": [float, ...],
                     "total": float, "max_idx": int | None}, ...],
          "suma_pct": float, "humedad_ponderada": float,
          "merma": float, "factor": float | None,
          "error": str | None,
        }
    `max_idx` es el índice del componente que más aporta en la fila, o None si
    nadie aporta o hay un solo componente.
    """
    datos = cargar_datos(session, componentes)
    columnas = datos["columnas"]
    pcts = [c["pct"] for c in columnas]
    calc = calcular(datos, pcts, humedad_final)
    resultado = {
        "columnas": columnas, "filas": [], "suma_pct": sum(pcts),
        "humedad_ponderada": calc["humedad_ponderada"], "merma": calc["merma"],
        "factor": calc["factor"], "error": None,
    }
    if calc["factor"] is None:
        resultado["error"] = (
            "La merma calculada es ≥ 100%: revisa la humedad final o la receta.")
        return resultado

    for clave, celdas in calc["celdas"].items():
        mayor = max(celdas) if celdas else 0.0
        max_idx = (celdas.index(mayor)
                   if mayor > 0 and len(celdas) > 1 else None)
        resultado["filas"].append({
            "clave": clave, "etiqueta": datos["etiquetas"][clave],
            "celdas": celdas, "total": calc["totales"][clave], "max_idx": max_idx,
        })
    return resultado


# ──────────────────────────────────────────────────────────────────────────────
# Drill-down recursivo: expandir una columna-Producto en las columnas de su
# propia receta, a cualquier profundidad.
#
# Reutiliza cargar_datos()/calcular() sin tocarlos (optimizador.py depende de
# esa firma): cada nivel se calcula con la misma función de un solo nivel de
# siempre, y el único agregado es un `factor_heredado` — el producto de
# (factor de concentración × proporción) de todos los ancestros — que se
# multiplica contra el aporte local de este nivel.
#
# Por qué esto es matemáticamente idéntico a Producto.tabla_nutricional_100g():
# esa función anida  acumulado = (Σ prop_i · valor_i) · factor_propio,  y un
# hijo-Producto ya trae su propio factor incluido en tabla_nutricional_100g().
# Desenrollando la recursión, el aporte de una hoja a profundidad k es
#   (Π factor_ancestro_i) · (Π proporción local_i) · valor_hoja
# — exactamente lo que factor_heredado acumula multiplicativamente bajada tras
# bajada. Sin expansiones (expandidos vacío) el resultado es idéntico al de
# construir_matriz(): un solo nivel, columnas = hijos directos.
# ──────────────────────────────────────────────────────────────────────────────

def _receta_directa(producto: "Producto") -> list[dict]:
    """La receta de un Producto en el formato de `componentes` de cargar_datos()."""
    return ([{"tipo": "ingrediente", "id": r.ingrediente_id,
              "nombre": r.ingrediente.nombre, "pct": r.proporcion * 100.0}
             for r in producto.receta_ingredientes]
            + [{"tipo": "producto", "id": c.hijo_id,
                "nombre": c.hijo.nombre, "pct": c.proporcion * 100.0}
               for c in producto.receta_productos])


def _nodo_arbol(session: Session, componentes: list[dict], humedad_final: float,
                factor_heredado: float, pct_heredado: float, ruta: tuple[str, ...],
                expandidos: set[tuple[str, ...]],
                recetas_override: dict[int, list[dict]] | None) -> dict:
    """
    Un nivel del árbol de drill-down. `ruta` identifica este nivel (vacía
    para la raíz); cada columna hija extiende la ruta con "tipo:id" para que
    el llamador pueda togglear expansiones por un identificador estable.

    `factor_heredado` acumula factor de concentración × proporción de los
    ancestros — para el APORTE NUTRICIONAL (ver nota del módulo). `pct_heredado`
    acumula SOLO las proporciones (sin merma) — para el % EFECTIVO, que es
    composición en masa y no depende de cuánta agua se evapore en el camino.

    `recetas_override`: {id_producto: [componentes]} — recetas editadas en
    memoria (aún no guardadas) que reemplazan lo que habría que leer de la
    BD para ese Producto. Así una edición de % efectivo dentro de un
    sub-producto expandido se refleja de inmediato sin necesitar guardar.
    """
    datos = cargar_datos(session, componentes)
    pcts = [c["pct"] for c in datos["columnas"]]
    calc = calcular(datos, pcts, humedad_final)
    if calc["factor"] is None:
        return {"error": "La merma calculada es ≥ 100%: revisa la humedad final o la receta.",
               "columnas": [], "etiquetas": datos["etiquetas"]}

    columnas = []
    for j, col in enumerate(datos["columnas"]):
        ruta_col = ruta + (f"{col['tipo']}:{col['id']}",)
        aporte = {clave: celdas[j] * factor_heredado
                 for clave, celdas in calc["celdas"].items()}
        pct_efectivo = pct_heredado * (pcts[j] / 100.0) * 100.0
        if col["tipo"] == "producto" and ruta_col in expandidos:
            hijo = session.get(Producto, col["id"])
            if hijo is None:
                columnas.append({"grupo": False, "tipo": col["tipo"], "nombre": col["nombre"],
                                 "pct": col["pct"], "pct_efectivo": pct_efectivo,
                                 "factor_herencia": pct_heredado, "ruta": ruta_col,
                                 "expandible": True, "valores": aporte})
                continue
            override = recetas_override.get(col["id"]) if recetas_override else None
            receta_hijo = override if override is not None else _receta_directa(hijo)
            sub_factor = factor_heredado * calc["factor"] * (pcts[j] / 100.0)
            sub_pct_heredado = pct_heredado * (pcts[j] / 100.0)
            sub = _nodo_arbol(session, receta_hijo, hijo.humedad_final,
                              sub_factor, sub_pct_heredado, ruta_col, expandidos,
                              recetas_override)
            columnas.append({"grupo": True, "nombre": col["nombre"], "ruta": ruta_col,
                             "hijos": sub["columnas"], "error": sub.get("error")})
        else:
            columnas.append({"grupo": False, "tipo": col["tipo"], "nombre": col["nombre"],
                             "pct": col["pct"], "pct_efectivo": pct_efectivo,
                             "factor_herencia": pct_heredado, "ruta": ruta_col,
                             "expandible": col["tipo"] == "producto",
                             "valores": aporte})
    return {"columnas": columnas, "etiquetas": datos["etiquetas"], "error": None}


def construir_arbol_matriz(session: Session, componentes_raiz: list[dict],
                           humedad_final_raiz: float,
                           expandidos: set[tuple[str, ...]] | None = None,
                           bloqueados: set[tuple[str, ...]] | None = None,
                           recetas_override: dict[int, list[dict]] | None = None) -> dict:
    """
    Matriz con drill-down recursivo. `expandidos`: conjunto de rutas
    ("producto:7", "ingrediente:3", ...) actualmente abiertas — una ruta de
    largo 1 es un hijo directo de la raíz, largo 2 un nieto, etc. Sin
    expansiones el resultado equivale a construir_matriz() (un solo nivel).

    `bloqueados`: rutas excluidas del rebalanceo automático — solo se anota
    en cada hoja (ver `rebalancear_grupo`, quien de verdad hace cumplir esto).
    `recetas_override`: ver `_nodo_arbol`.

    Retorna:
      {"hojas": [{"ruta","tipo","nombre","pct","pct_efectivo","factor_herencia",
                  "expandible","bloqueado","nivel","valores"}],
       "niveles": [[{"nombre","ruta","col_inicio","col_fin"}], ...],  # [0] = más
                   cercano a la raíz, el último = justo encima de las hojas,
       "filas": [{"clave","etiqueta","celdas":[...],"total","max_idx"}],
       "profundidad": int, "suma_pct": float, "etiquetas": dict, "error": str|None}
    """
    expandidos = expandidos or set()
    bloqueados = bloqueados or set()
    raiz = _nodo_arbol(session, componentes_raiz, humedad_final_raiz, 1.0, 1.0, (),
                       expandidos, recetas_override)
    vacio = {"hojas": [], "niveles": [], "filas": [], "etiquetas": raiz.get("etiquetas", {}),
            "profundidad": 0, "suma_pct": sum(c["pct"] for c in componentes_raiz)}
    if raiz.get("error"):
        return {**vacio, "error": raiz["error"]}

    hojas: list[dict] = []
    niveles: list[list[dict]] = []

    def _recorrer(columnas: list[dict], nivel: int) -> None:
        for col in columnas:
            if col["grupo"]:
                inicio = len(hojas)
                if col.get("error"):
                    hojas.append({"ruta": col["ruta"], "tipo": "producto",
                                 "nombre": col["nombre"], "pct": None, "pct_efectivo": None,
                                 "factor_herencia": None, "nivel": nivel,
                                 "expandible": True, "bloqueado": False,
                                 "valores": {}, "error": col["error"]})
                    continue
                _recorrer(col["hijos"], nivel + 1)
                while len(niveles) <= nivel:
                    niveles.append([])
                niveles[nivel].append({"nombre": col["nombre"], "ruta": col["ruta"],
                                       "col_inicio": inicio, "col_fin": len(hojas)})
            else:
                col["nivel"] = nivel
                col["bloqueado"] = col["ruta"] in bloqueados
                hojas.append(col)

    _recorrer(raiz["columnas"], 0)

    filas = []
    for clave, etiqueta in raiz["etiquetas"].items():
        celdas = [h["valores"].get(clave, 0.0) for h in hojas]
        total = sum(celdas)
        mayor = max(celdas) if celdas else 0.0
        max_idx = celdas.index(mayor) if mayor > 0 and len(celdas) > 1 else None
        filas.append({"clave": clave, "etiqueta": etiqueta, "celdas": celdas,
                      "total": total, "max_idx": max_idx})

    return {"hojas": hojas, "niveles": niveles, "filas": filas,
           "etiquetas": raiz["etiquetas"], "profundidad": len(niveles),
           "suma_pct": vacio["suma_pct"], "error": None}


# ──────────────────────────────────────────────────────────────────────────────
# Edición directa + rebalanceo proporcional (feature 2 de la matriz interactiva)
# ──────────────────────────────────────────────────────────────────────────────

def rebalancear_grupo(grupo: list[dict], idx_editado: int, nuevo_pct: float,
                      bloqueados_idx: set[int]) -> str | None:
    """
    Ajusta `grupo[idx_editado]["pct"]` a `nuevo_pct` y reescala el resto de
    los componentes del MISMO grupo (misma lista — mismos hermanos bajo un
    mismo padre inmediato) en proporción a sus pesos relativos previos, para
    que el grupo siga sumando exactamente 100%. Los índices en
    `bloqueados_idx` quedan fijos y absorben nada del ajuste.

    Modifica `grupo` in-place. Retorna un mensaje de error (sin tocar nada)
    si la operación no es posible, o None si se aplicó.
    """
    nuevo_pct = max(0.0, min(100.0, nuevo_pct))
    otros_idx = [i for i in range(len(grupo)) if i != idx_editado]
    fijos_idx = [i for i in otros_idx if i in bloqueados_idx]
    libres_idx = [i for i in otros_idx if i not in bloqueados_idx]

    suma_fijos = sum(grupo[i]["pct"] for i in fijos_idx)
    restante = 100.0 - nuevo_pct - suma_fijos
    if restante < -1e-6:
        return (f"Los componentes bloqueados ya suman {suma_fijos:.2f}%; "
               f"no caben junto al {nuevo_pct:.2f}% solicitado.")
    if not libres_idx:
        if abs(restante) > 1e-6:
            return "No hay componentes sin bloquear para absorber la diferencia."
    else:
        suma_libres_previa = sum(grupo[i]["pct"] for i in libres_idx)
        if suma_libres_previa <= 1e-9:
            # Sin pesos previos de dónde partir: reparte el restante en partes iguales.
            for i in libres_idx:
                grupo[i]["pct"] = restante / len(libres_idx)
        else:
            escala = restante / suma_libres_previa
            for i in libres_idx:
                grupo[i]["pct"] = grupo[i]["pct"] * escala
    grupo[idx_editado]["pct"] = nuevo_pct
    return None
