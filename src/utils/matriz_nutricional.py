"""
Matriz comparativa de aporte nutricional por componente de receta.

Para una receta (lista de componentes directos con su %), calcula cuánto aporta
cada componente de cada nutriente por 100 g del producto final, más el total.

Es independiente de la UI y trabaja con la receta en memoria (aún sin guardar),
para poder refrescarse en tiempo real mientras se edita el formulario.

Consistencia con el modelo (Producto.tabla_nutricional_100g):
    nutriente_final = Σ(prop_i × nutriente_i) × factor_concentracion
El factor de concentración (merma por evaporación en el proceso) se aplica a
cada celda, de modo que la columna Total — la suma horizontal de las columnas
de componentes — coincide exactamente con la tabla nutricional del producto.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from src.models.ingrediente import Ingrediente
from src.models.producto import Producto, NUTRIENTES, ETIQUETAS_NUTRIENTES


def construir_matriz(session: Session, componentes: list[dict],
                     humedad_final: float) -> dict:
    """
    componentes: [{"tipo": "ingrediente"|"producto", "id": int,
                   "nombre": str, "pct": float (0–100)}, ...]
    humedad_final: fracción (0.03 = 3%), igual que Producto.humedad_final.

    Retorna:
        {
          "columnas": [{"tipo", "nombre", "pct"}, ...],
          "filas": [{"clave", "etiqueta", "celdas": [float, ...],
                     "total": float, "max_idx": int | None}, ...],
          "suma_pct": float, "humedad_ponderada": float,
          "merma": float, "factor": float | None,
          "error": str | None,
        }
    `max_idx` es el índice (en `celdas`) del componente que más aporta en la
    fila, o None si nadie aporta o hay un solo componente.
    """
    columnas: list[dict] = []
    aportes: list[dict[str, float]] = []                 # por columna: nutriente → valor/100g
    aportes_micro: list[dict[int, tuple]] = []           # por columna: micro_id → (micro, cant/100g)
    humedad_pond = 0.0

    for c in componentes:
        prop = c["pct"] / 100.0
        if c["tipo"] == "ingrediente":
            ing = session.get(Ingrediente, c["id"])
            if ing is None:
                continue
            valores = {n: getattr(ing, n, 0.0) or 0.0 for n in NUTRIENTES}
            micros = {im.micronutriente.id: (im.micronutriente, im.cantidad_100g)
                      for im in ing.micronutrientes}
            humedad = ing.humedad_porcentaje or 0.0
        else:
            hijo = session.get(Producto, c["id"])
            if hijo is None:
                continue
            valores = hijo.tabla_nutricional_100g()
            micros = {mid: (r["micro"], r["cantidad_100g"])
                      for mid, r in hijo.micronutrientes_efectivos_100g().items()}
            humedad = hijo.humedad_final or 0.0

        humedad_pond += prop * humedad
        columnas.append({"tipo": c["tipo"], "nombre": c["nombre"], "pct": c["pct"]})
        aportes.append({n: prop * v for n, v in valores.items()})
        aportes_micro.append({mid: (m, prop * q) for mid, (m, q) in micros.items()})

    suma_pct = sum(col["pct"] for col in columnas)
    merma = max(0.0, humedad_pond - humedad_final)
    resultado = {
        "columnas": columnas, "filas": [], "suma_pct": suma_pct,
        "humedad_ponderada": humedad_pond, "merma": merma,
        "factor": None, "error": None,
    }
    if merma >= 1.0:
        resultado["error"] = (
            "La merma calculada es ≥ 100%: revisa la humedad final o la receta.")
        return resultado
    factor = 1.0 / (1.0 - merma) if merma > 0 else 1.0
    resultado["factor"] = factor

    def _fila(clave, etiqueta, celdas):
        celdas = [v * factor for v in celdas]
        mayor = max(celdas) if celdas else 0.0
        max_idx = (celdas.index(mayor)
                   if mayor > 0 and len(celdas) > 1 else None)
        return {"clave": clave, "etiqueta": etiqueta, "celdas": celdas,
                "total": sum(celdas), "max_idx": max_idx}

    for n in NUTRIENTES:
        resultado["filas"].append(
            _fila(n, ETIQUETAS_NUTRIENTES[n], [a[n] for a in aportes]))

    # Micronutrientes: solo los que algún componente aporta.
    catalogo = {}
    for am in aportes_micro:
        for mid, (m, _) in am.items():
            catalogo[mid] = m
    for mid, m in sorted(catalogo.items(), key=lambda kv: kv[1].nombre):
        celdas = [am[mid][1] if mid in am else 0.0 for am in aportes_micro]
        if any(v > 0 for v in celdas):
            resultado["filas"].append(
                _fila(f"micro_{mid}", f"{m.nombre} ({m.unidad})", celdas))

    return resultado
