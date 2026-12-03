"""
Paleta, fuentes y constantes de presentación compartidas por todos los
mixins de AppNutricion (ver src/ui/app.py) — sin dependencias propias, para
que cualquier módulo de la UI pueda importarlas sin riesgo de ciclos.
"""

# ── Paleta y fuentes ───────────────────────────────────────────────────────────
COLOR_BG     = "#F5F5F5"
COLOR_ACENTO = "#2C7BE5"
COLOR_PELIGRO= "#E53935"
COLOR_EXITO  = "#43A047"
COLOR_TEXTO  = "#212121"
COLOR_WARN   = "#FF8F00"
FONT_TITULO  = ("Segoe UI", 15, "bold")
FONT_NORMAL  = ("Segoe UI", 10)
FONT_PEQUEÑA = ("Segoe UI", 9)
FONT_BOLD    = ("Segoe UI", 10, "bold")

# Valor centinela para "sin categoría asignada" en los combos — nunca es el
# nombre real de una Categoria (ver ComunesMixin._mapa_categorias).
SIN_CATEGORIA = "(Sin categoría)"

# Valor centinela para "usar la normativa global activa" (Producto.normativa_id
# = None) en el selector de Normativa/País del formulario de Producto — nunca
# es el nombre real de una Normativa (ver ComunesMixin._mapa_normativas).
USAR_NORMATIVA_ACTIVA = "Usar normativa global activa"

# Conversión de vida útil: la base de datos siempre guarda días
# (Ingrediente.vida_util_dias / Producto.vida_util_dias_override); esto solo
# convierte lo que se muestra/ingresa según ConfiguracionGlobal.unidad_vida_util.
UNIDAD_ETIQUETA: dict[str, str] = {"dias": "Días", "semanas": "Semanas", "meses": "Meses"}
UNIDAD_DIVISOR:  dict[str, int] = {"dias": 1, "semanas": 7, "meses": 30}
