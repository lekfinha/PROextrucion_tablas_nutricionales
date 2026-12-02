"""
Interfaz gráfica principal — Gestor Nutricional Pro Extrusion.

Usa el modelo unificado Producto: no hay distinción entre producto
intermedio y terminado, cualquiera puede etiquetarse o componer a otro.

AppNutricion se compone de mixins (uno por área funcional, en sus propios
módulos) en vez de llevar todos los métodos en este único archivo — ver
cada uno para el detalle de qué pantallas/flujos cubre:

- ComunesMixin: botones/cabecera/scroll estándar, combobox buscable, menús
  contextuales de componente, selector de reemplazo en árbol ("Permutar
  componente"), diálogos modales reutilizables, categorías y Configuración
  Global.
- TablaNutricionalMixin: la ventana de Tabla Nutricional, sellos, el
  bloque de etiquetado, copiar al portapapeles, desglose de vida útil.
- ExploradorMixin: el árbol principal (pantalla de inicio).
- IngredienteMixin: Vista de Detalle y formulario Crear/Editar/Clonar de
  Ingrediente.
- ProductoMixin: Vista de Detalle y Editor completo de Producto (matriz,
  Solver, Deshacer/Rehacer, versiones, costos, borradores).
- NormativaMixin: gestión de Normativas (lista, clonar, activar, eliminar,
  editor dual Visual/JSON del perfil de etiquetado por país).
"""

import tkinter as tk

from src.ui.comunes_mixin import ComunesMixin
from src.ui.tabla_nutricional_mixin import TablaNutricionalMixin
from src.ui.explorador_mixin import ExploradorMixin
from src.ui.ingrediente_mixin import IngredienteMixin
from src.ui.producto_mixin import ProductoMixin
from src.ui.normativa_mixin import NormativaMixin
from src.ui.estilos import COLOR_BG, SIN_CATEGORIA


class AppNutricion(tk.Tk, ComunesMixin, TablaNutricionalMixin, ExploradorMixin,
                   IngredienteMixin, ProductoMixin, NormativaMixin):
    """Aplicación principal — Gestor Nutricional Pro Extrusion."""

    def __init__(self):
        super().__init__()
        self.title("Gestor Nutricional — Pro Extrusion")
        self.geometry("760x800")
        self.minsize(560, 640)
        self.config(bg=COLOR_BG)
        self.resizable(True, True)

        # ── Campos del formulario de Ingredientes ──
        self.campos_formulario = {
            "nombre":                 ("Nombre del Ingrediente",         str),
            "fabricante":             ("Fabricante / Proveedor",         str),
            "costo_kg":               ("Costo por Kg ($)",               float),
            "energia_kcal":           ("Energía (Kcal/100g)",            float),
            "proteinas_g":            ("Proteínas (g/100g)",             float),
            "grasa_total_g":          ("Grasa Total (g)",                float),
            "grasa_saturada_g":       ("  └ Grasa Saturada (g)",         float),
            "grasa_monoinsaturada_g": ("  └ Grasa Monoinsat. (g)",       float),
            "grasa_poliinsaturada_g": ("  └ Grasa Poliinsat. (g)",       float),
            "acidos_grasos_trans_g":  ("  └ Ácidos Grasos Trans (g)",    float),
            "colesterol_mg":          ("  └ Colesterol (mg)",            float),
            "carbohidratos_disp_g":   ("H. de Carbono Disp. (g)",        float),
            "azucares_totales_g":     ("  └ Azúcares Totales (g)",       float),
            "sorbitol_g":             ("  └ Sorbitol (g)",               float),
            "maltitol_g":             ("  └ Maltitol (g)",               float),
            "fibra_dietetica_g":      ("Fibra Dietética (g)",            float),
            "fibra_soluble_g":        ("  └ Fibra Soluble (g)",          float),
            "fibra_insoluble_g":      ("  └ Fibra Insoluble (g)",        float),
            "sodio_mg":               ("Sodio (mg)",                     float),
            "humedad_porcentaje":     ("Humedad (%)",                    float),
        }
        self._campos_en_fraccion = {"humedad_porcentaje"}

        self.entries: dict[str, tk.Entry] = {}
        # Checkboxes de etiquetado del ingrediente: {código → BooleanVar}
        self._declarable_vars: dict[str, tk.BooleanVar] = {}
        self._req_vars: dict[str, tk.BooleanVar] = {}
        self._cafeina_var = tk.BooleanVar(value=False)
        self._azucar_anadido_var = tk.BooleanVar(value=False)
        # Entries de micronutrientes del ingrediente: {micronutriente_id: Entry}
        self._entries_micro: dict[int, tk.Entry] = {}
        self._nombres_micro: dict[int, str] = {}
        self.mapa_ingredientes: dict[str, int] = {}
        self.ingrediente_actual_id: int | None = None
        self._critico_var = tk.BooleanVar(value=False)
        self.mapa_categorias: dict[str, int | None] = {}
        self._categoria_var = tk.StringVar(value=SIN_CATEGORIA)
        # AyudaContextual vivas en pantalla — ver _actualizar_ayudas_global().
        self._ayudas_activas: list = []

        self.container = tk.Frame(self, bg=COLOR_BG)
        self.container.pack(fill="both", expand=True)
        self.mostrar_menu_principal()
