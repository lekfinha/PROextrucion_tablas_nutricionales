"""
IngredienteMixin — Vista de Detalle y formulario Crear/Editar/Clonar de
Ingrediente: trazabilidad y documentos adjuntos, macronutrientes (con
densidad / modo de ingreso 100 ml), micronutrientes y el catálogo de
alérgenos/colorantes/edulcorantes/polialcoholes/requerimientos.
"""

import os
import sys
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from src.database import engine
from src.models.ingrediente import Ingrediente, IngredienteDocumento
from src.models.producto import NUTRIENTES, ETIQUETAS_NUTRIENTES
from src.models.micronutriente import Micronutriente, IngredienteMicronutriente
from src.etiquetado import (DECLARABLES, SIN_CODES, REQUERIMIENTOS, CODIGOS_FENILALANINA,
                            CODIGOS_GLUTEN, CODIGO_GLUTEN_PADRE, CODIGOS_GLUTEN_FAMILIA,
                            TIPO_ALERGENO, TIPO_COLORANTE, TIPO_EDULCORANTE, TIPO_POLIALCOHOL)
from src.utils.redondeo import redondear_minsal
from src.ui.ayuda import AyudaContextual
from src.ui.placeholder import EntryConPlaceholder
from src.ui.estilos import (COLOR_BG, COLOR_ACENTO, COLOR_PELIGRO, COLOR_EXITO, COLOR_TEXTO,
                            COLOR_WARN, FONT_NORMAL, FONT_PEQUEÑA, FONT_BOLD, SIN_CATEGORIA,
                            UNIDAD_ETIQUETA)


class IngredienteMixin:

    TIPOS_DOCUMENTO = ["Ficha Técnica", "Info. Nutricional", "Análisis Lab"]

    def mostrar_detalle_ingrediente(self, ing_id, volver_a=None):
        """
        `volver_a`: a dónde vuelve el botón "← Volver" — por defecto el
        explorador, pero quien abre esta ficha desde un menú contextual (ej.
        clic derecho sobre un componente mientras se edita una receta) puede
        pasar un callback que reabra esa pantalla exacta en vez de perderla.
        """
        volver = volver_a or self.mostrar_menu_principal
        self.limpiar_pantalla()
        with Session(engine) as s:
            ing = s.get(Ingrediente, ing_id)
            if ing is None:
                messagebox.showerror("Error", "Ingrediente no encontrado.")
                volver()
                return

            self._cabecera(
                ing.nombre, volver,
                [("✏️ Editar", lambda: self.mostrar_formulario("modificar", ing_id=ing.id),
                  {"color_bg": COLOR_ACENTO, "color_fg": "white", "ancho": 12}),
                 ("📋 Clonar", lambda: self.mostrar_formulario("crear_desde_existente", ing_id=ing.id),
                  {"ancho": 12})])
            fila_sub = tk.Frame(self.container, bg=COLOR_BG)
            fila_sub.pack(anchor="w", padx=15)
            tk.Label(fila_sub, text=f"Fabricante: {ing.fabricante}",
                    font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575").pack(side="left")
            tk.Label(fila_sub,
                    text=f"  📁 {ing.categoria.nombre if ing.categoria else 'Sin categoría'}",
                    font=FONT_PEQUEÑA, bg=COLOR_BG, fg=COLOR_ACENTO).pack(side="left")

            self._separador(self.container)
            notebook = ttk.Notebook(self.container)
            notebook.pack(fill="both", expand=True, padx=10, pady=(0, 6))

            # ── Pestaña 1: General y Trazabilidad ──
            tab1_outer, tab1, _ = self._crear_scroll_frame(notebook)
            notebook.add(tab1_outer, text="General y Trazabilidad")

            lf = tk.LabelFrame(tab1, text=" Información General ", bg=COLOR_BG,
                               font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf.pack(fill="x", padx=5, pady=5)
            info = [
                ("Costo por kg", f"${ing.costo_kg:,.2f}"),
                ("Crítico",      "Sí" if ing.critico else "No"),
                ("Densidad",     f"{ing.densidad:g} g/ml" if ing.densidad is not None else "—"),
            ]
            for etiqueta, valor in info:
                fila = tk.Frame(lf, bg=COLOR_BG)
                fila.pack(fill="x", padx=8, pady=2)
                tk.Label(fila, text=f"{etiqueta}:", font=FONT_NORMAL, bg=COLOR_BG,
                        width=20, anchor="w").pack(side="left")
                tk.Label(fila, text=valor, font=FONT_NORMAL, bg=COLOR_BG,
                        anchor="w").pack(side="left")

            lf_tz = tk.LabelFrame(tab1, text=" Trazabilidad ", bg=COLOR_BG,
                                  font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf_tz.pack(fill="x", padx=5, pady=5)
            unidad = self._config_global()["unidad_vida_util"]
            info_tz = [
                ("Vida útil",
                 f"{self._dias_a_texto(ing.vida_util_dias, unidad)} "
                 f"{UNIDAD_ETIQUETA.get(unidad, 'Días').lower()}"
                 if ing.vida_util_dias is not None else "—"),
                ("Ingreso de ficha", str(ing.fecha_ingreso_ficha or "—")),
            ]
            for etiqueta, valor in info_tz:
                fila = tk.Frame(lf_tz, bg=COLOR_BG)
                fila.pack(fill="x", padx=8, pady=2)
                tk.Label(fila, text=f"{etiqueta}:", font=FONT_NORMAL, bg=COLOR_BG,
                        width=20, anchor="w").pack(side="left")
                tk.Label(fila, text=valor, font=FONT_NORMAL, bg=COLOR_BG,
                        anchor="w").pack(side="left")

            fila_doc_cab = tk.Frame(lf_tz, bg=COLOR_BG)
            fila_doc_cab.pack(fill="x", padx=8, pady=(2, 0))
            tk.Label(fila_doc_cab, text="Documentos adjuntos:", font=FONT_NORMAL, bg=COLOR_BG,
                    width=20, anchor="w").pack(side="left")
            if not ing.documentos:
                tk.Label(fila_doc_cab, text="Sin documentos adjuntos", font=FONT_NORMAL,
                        bg=COLOR_BG, fg="#757575", anchor="w").pack(side="left")
            for doc in ing.documentos:
                fila_doc = tk.Frame(lf_tz, bg=COLOR_BG)
                fila_doc.pack(fill="x", padx=8, pady=1)
                tk.Label(fila_doc, text="", width=20).pack(side="left")
                if doc.etiqueta_tipo:
                    tk.Label(fila_doc, text=f"[{doc.etiqueta_tipo}] ", font=FONT_PEQUEÑA,
                            bg=COLOR_BG, fg="#757575").pack(side="left")
                self._construir_enlace_archivo(fila_doc, doc.nombre_archivo, doc.ruta_archivo)

            # ── Pestaña 2: Macronutrientes (por 100 g) ──
            tab2_outer, tab2, _ = self._crear_scroll_frame(notebook)
            notebook.add(tab2_outer, text="Macronutrientes")

            fila_hum = tk.Frame(tab2, bg=COLOR_BG)
            fila_hum.pack(fill="x", padx=8, pady=(5, 0))
            tk.Label(fila_hum, text="Humedad:", font=FONT_NORMAL, bg=COLOR_BG,
                    width=20, anchor="w").pack(side="left")
            tk.Label(fila_hum, text=f"{ing.humedad_porcentaje * 100.0:.2f}%",
                    font=FONT_NORMAL, bg=COLOR_BG, anchor="w").pack(side="left")

            lf2 = tk.LabelFrame(tab2, text=" Tabla Nutricional Base (por 100 g) ",
                               bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf2.pack(fill="x", padx=5, pady=5)
            tree_nut = ttk.Treeview(lf2, columns=("nut", "val"), show="headings",
                                    height=len(NUTRIENTES))
            tree_nut.heading("nut", text="Nutriente")
            tree_nut.heading("val", text="Por 100 g")
            tree_nut.column("nut", width=320)
            tree_nut.column("val", width=120, anchor="center")
            tree_nut.pack(fill="x", padx=8, pady=8)
            for key in NUTRIENTES:
                tree_nut.insert("", "end", values=(
                    ETIQUETAS_NUTRIENTES.get(key, key),
                    redondear_minsal(getattr(ing, key, 0.0))))

            # ── Pestaña 3: Micronutrientes declarados ──
            tab3_outer, tab3, _ = self._crear_scroll_frame(notebook)
            notebook.add(tab3_outer, text="Micronutrientes")
            declarados = sorted(
                (im for im in ing.micronutrientes if im.cantidad_100g > 0),
                key=lambda im: im.micronutriente.nombre)
            if not declarados:
                tk.Label(tab3, text="— No hay micronutrientes declarados —",
                        font=FONT_NORMAL, bg=COLOR_BG, fg="#757575").pack(
                            anchor="w", padx=8, pady=10)
            else:
                tree_mic = ttk.Treeview(tab3, columns=("nombre", "cant", "unidad", "ddr"),
                                        show="headings", height=len(declarados))
                tree_mic.heading("nombre", text="Micronutriente")
                tree_mic.heading("cant", text="Por 100 g")
                tree_mic.heading("unidad", text="Unidad")
                tree_mic.heading("ddr", text="% DDR / 100 g")
                tree_mic.column("nombre", width=260)
                tree_mic.column("cant", width=110, anchor="center")
                tree_mic.column("unidad", width=90, anchor="center")
                tree_mic.column("ddr", width=120, anchor="center")
                tree_mic.pack(fill="x", padx=8, pady=8)
                for im in declarados:
                    micro = im.micronutriente
                    pct_ddr = (im.cantidad_100g / micro.ddr * 100.0) if micro.ddr else 0.0
                    tree_mic.insert("", "end", values=(
                        micro.nombre, redondear_minsal(im.cantidad_100g),
                        micro.unidad, f"{pct_ddr:.1f}%"))

            # ── Pestaña 4: Alérgenos, Aditivos y Requerimientos ──
            tab4_outer, tab4, _ = self._crear_scroll_frame(notebook)
            notebook.add(tab4_outer, text="Alérgenos, Aditivos y Requerimientos")

            lf3 = tk.LabelFrame(tab4,
                                text=" Alérgenos, Colorantes, Edulcorantes y Polialcoholes ",
                                bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf3.pack(fill="x", padx=5, pady=5)
            codigos = ing.declarables or []
            if not codigos:
                tk.Label(lf3, text="— No declara ninguno —", font=FONT_NORMAL,
                        bg=COLOR_BG, fg="#757575").pack(anchor="w", padx=8, pady=4)
            else:
                colores_tipo = {TIPO_ALERGENO: "#C62828", TIPO_COLORANTE: "#AD1457",
                               TIPO_EDULCORANTE: "#6A1B9A", TIPO_POLIALCOHOL: "#EF6C00"}
                for codigo in codigos:
                    nombre, tipo = DECLARABLES.get(codigo, (codigo, TIPO_ALERGENO))
                    sin = SIN_CODES.get(codigo)
                    texto = f"• {nombre}" + (f" (SIN {sin})" if sin else "")
                    color = "#B71C1C" if codigo in CODIGOS_FENILALANINA else colores_tipo.get(tipo, COLOR_TEXTO)
                    if codigo in CODIGOS_FENILALANINA:
                        texto += "  ⚠ activa: FENILCETONÚRICOS: CONTIENE FENILALANINA"
                    tk.Label(lf3, text=texto, font=FONT_NORMAL, bg=COLOR_BG,
                            fg=color).pack(anchor="w", padx=8)
            if ing.cafeina_taurina:
                tk.Label(lf3, text="• Cafeína añadida / Taurina", font=FONT_NORMAL,
                        bg=COLOR_BG, fg="#B71C1C").pack(anchor="w", padx=8, pady=(4, 0))

            lf4 = tk.LabelFrame(tab4, text=" Requerimientos Alimentarios ", bg=COLOR_BG,
                               font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf4.pack(fill="x", padx=5, pady=5)
            cumplidos = [etq for campo, etq in REQUERIMIENTOS.items()
                        if getattr(ing, campo, False)]
            no_cumplidos = [etq for campo, etq in REQUERIMIENTOS.items()
                           if not getattr(ing, campo, False)]
            fila_badges = tk.Frame(lf4, bg=COLOR_BG)
            fila_badges.pack(fill="x", padx=8, pady=(8, 2))
            if cumplidos:
                for etq in cumplidos:
                    tk.Label(fila_badges, text=f" ✓ {etq} ", font=FONT_BOLD,
                            bg="#E8F5E9", fg="#2E7D32", relief="solid", bd=1,
                            padx=6, pady=3).pack(side="left", padx=3, pady=2)
            else:
                tk.Label(fila_badges, text="— No cumple ningún requerimiento —",
                        font=FONT_NORMAL, bg=COLOR_BG, fg="#757575").pack(anchor="w")
            if no_cumplidos:
                tk.Label(lf4, text="No cumple: " + ", ".join(no_cumplidos),
                        font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#9E9E9E").pack(
                            anchor="w", padx=8, pady=(2, 8))

    def mostrar_formulario(self, modo, ing_id=None, volver_a=None, on_guardado=None):
        """
        `volver_a`/`on_guardado`: para abrir este formulario desde OTRA
        pantalla con contexto propio (p.ej. "+ Nuevo ingrediente" dentro de
        una receta) — `volver_a` reemplaza el destino por defecto del botón
        "← Volver" (cancelar) y `on_guardado(ing_id_final)` reemplaza la
        navegación por defecto tras guardar con éxito. Si no se pasan, el
        comportamiento es el de siempre (explorador / detalle del ingrediente).
        """
        self.limpiar_pantalla()
        self._critico_var = tk.BooleanVar(value=False)
        self._cafeina_var = tk.BooleanVar(value=False)
        self._azucar_anadido_var = tk.BooleanVar(value=False)
        self._categoria_var = tk.StringVar(value=SIN_CATEGORIA)
        self._unidad_vida_util = self._config_global()["unidad_vida_util"]
        self._ing_on_guardado = on_guardado
        titulos = {
            "crear_nuevo":           "Nuevo Ingrediente",
            "crear_desde_existente": "Clonar Ingrediente",
            "modificar":             "Modificar Ingrediente",
        }

        # Al crear/clonar vuelve al explorador; al modificar vuelve al
        # detalle de este ingrediente — edición in-place, no a un listado.
        destino = volver_a or (self.mostrar_menu_principal if ing_id is None
                               else lambda: self.mostrar_detalle_ingrediente(ing_id))
        self._cabecera(
            titulos[modo], destino,
            [("💾  Guardar Ingrediente", lambda: self.guardar_ingrediente(modo),
              {"color_bg": COLOR_EXITO, "color_fg": "white", "ancho": 22})])

        if modo in ("crear_desde_existente", "modificar"):
            fb = tk.Frame(self.container, bg=COLOR_BG)
            fb.pack(fill="x", padx=20, pady=(0, 6))
            tk.Label(fb, text="🔍  Buscar ingrediente existente:",
                     font=FONT_PEQUEÑA, bg=COLOR_BG).pack(anchor="w")
            self.combo_busqueda = self._crear_combobox_buscable(
                fb, self.cargar_datos_en_formulario)
            self.combo_busqueda.pack(fill="x", pady=4)

        self._separador(self.container)

        # 4 pestañas — ttk.Notebook crea los cuatro frames de una sola vez y
        # solo cambia cuál se muestra, así que el estado de las otras no se
        # pierde al navegar entre ellas (no hay que guardarlo a mano).
        notebook = ttk.Notebook(self.container)
        notebook.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        # ── Pestaña 1: General y Trazabilidad ──
        tab1_outer, tab1, _ = self._crear_scroll_frame(notebook)
        notebook.add(tab1_outer, text="General y Trazabilidad")

        row_crit = tk.Frame(tab1, bg=COLOR_BG)
        row_crit.pack(fill="x", pady=6, padx=4)
        tk.Checkbutton(row_crit, text="  Crítico",
                       variable=self._critico_var,
                       font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_TEXTO,
                       selectcolor="#FFFFFF", activebackground=COLOR_BG).pack(side="left")
        AyudaContextual(
            row_crit, self, "(ingrediente aporta azúcar/sodio/grasa añadida)"
            ).pack(side="left", padx=8)

        row_cat = tk.Frame(tab1, bg=COLOR_BG)
        row_cat.pack(fill="x", pady=(0, 6), padx=4)
        tk.Label(row_cat, text="Categoría:", font=FONT_NORMAL, bg=COLOR_BG,
                 width=26, anchor="w").pack(side="left")
        self.mapa_categorias = self._mapa_categorias()
        self._combo_categoria = ttk.Combobox(
            row_cat, textvariable=self._categoria_var, values=list(self.mapa_categorias),
            state="readonly", font=FONT_NORMAL)
        self._combo_categoria.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self._boton(row_cat, "+", lambda: self._refrescar_combo_categoria(
                    self._combo_categoria, self._categoria_var, self.mapa_categorias),
                   ancho=3).pack(side="left")

        # Identificación y costeo: nombre, fabricante, costo por kg.
        for key in ("nombre", "fabricante", "costo_kg"):
            label_text, _ = self.campos_formulario[key]
            row = tk.Frame(tab1, bg=COLOR_BG)
            row.pack(fill="x", pady=3, padx=4)
            tk.Label(row, text=label_text, font=FONT_NORMAL, bg=COLOR_BG,
                     fg=COLOR_TEXTO, width=26, anchor="w").pack(side="left")
            entry = tk.Entry(row, font=FONT_NORMAL, relief="solid", bd=1)
            entry.pack(side="right", expand=True, fill="x")
            if key == "fabricante" and modo == "crear_nuevo":
                entry.insert(0, "Genérico")
            self.entries[key] = entry

        # Trazabilidad: fecha de ingreso de la ficha, PDF y vida útil
        self._separador(tab1)
        tk.Label(tab1, text="Trazabilidad", font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4)

        row_fv = tk.Frame(tab1, bg=COLOR_BG)
        row_fv.pack(fill="x", pady=3, padx=4)
        tk.Label(row_fv, text="Ingreso ficha (AAAA-MM-DD):", font=FONT_NORMAL,
                 bg=COLOR_BG, width=26, anchor="w").pack(side="left")
        self._e_fecha_ingreso = tk.Entry(row_fv, font=FONT_NORMAL, relief="solid", bd=1)
        self._e_fecha_ingreso.pack(side="right", expand=True, fill="x")

        self._ing_documentos: list[dict] = []
        row_doc_cab = tk.Frame(tab1, bg=COLOR_BG)
        row_doc_cab.pack(fill="x", pady=(3, 0), padx=4)
        tk.Label(row_doc_cab, text="Documentos adjuntos:", font=FONT_NORMAL,
                 bg=COLOR_BG, width=26, anchor="w").pack(side="left")
        self._boton(row_doc_cab, "+ Adjuntar archivo", self._ing_adjuntar_archivos,
                    ancho=18).pack(side="left")
        self._frame_documentos = tk.Frame(tab1, bg=COLOR_BG)
        self._frame_documentos.pack(fill="x", pady=(2, 3), padx=4)
        self._refrescar_documentos()

        row_mc = tk.Frame(tab1, bg=COLOR_BG)
        row_mc.pack(fill="x", pady=3, padx=4)
        tk.Label(row_mc, text=self._etiqueta_vida_util(self._unidad_vida_util) + ":",
                 font=FONT_NORMAL, bg=COLOR_BG, width=26, anchor="w").pack(side="left")
        self._e_vida_util = tk.Entry(row_mc, font=FONT_NORMAL, relief="solid", bd=1)
        self._e_vida_util.pack(side="right", expand=True, fill="x")

        # ── Pestaña 2: Macronutrientes (por 100 g) ──
        tab2_outer, tab2, _ = self._crear_scroll_frame(notebook)
        notebook.add(tab2_outer, text="Macronutrientes")

        self._modo_ingreso_var = tk.StringVar(value="100g")
        self._entries_preview: dict[str, tk.Label] = {}

        fila_densidad = tk.Frame(tab2, bg=COLOR_BG)
        fila_densidad.pack(fill="x", pady=(4, 2), padx=4)
        tk.Label(fila_densidad, text="Densidad (g/ml):", font=FONT_NORMAL, bg=COLOR_BG,
                 width=26, anchor="w").pack(side="left")
        self._e_densidad = tk.Entry(fila_densidad, font=FONT_NORMAL, relief="solid",
                                    bd=1, width=10)
        self._e_densidad.insert(0, "1.00")
        self._e_densidad.pack(side="left")
        self._e_densidad.bind("<KeyRelease>", lambda e: self._ing_refrescar_previsualizacion())

        fila_modo = tk.Frame(tab2, bg=COLOR_BG)
        fila_modo.pack(fill="x", pady=(0, 6), padx=4)
        tk.Label(fila_modo, text="Base de ingreso de la tabla:", font=FONT_NORMAL, bg=COLOR_BG,
                 width=26, anchor="w").pack(side="left")
        for valor, etiqueta in (("100g", "Por 100 g"), ("100ml", "Por 100 ml")):
            tk.Radiobutton(fila_modo, text=etiqueta, variable=self._modo_ingreso_var,
                           value=valor, font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                           selectcolor="#FFFFFF", activebackground=COLOR_BG,
                           command=self._ing_refrescar_previsualizacion
                           ).pack(side="left", padx=(0, 10))
        self._separador(tab2)

        for key, (label_text, _) in self.campos_formulario.items():
            if key in ("nombre", "fabricante", "costo_kg"):
                continue
            row = tk.Frame(tab2, bg=COLOR_BG)
            row.pack(fill="x", pady=3, padx=4)
            tk.Label(row, text=label_text, font=FONT_NORMAL, bg=COLOR_BG,
                     fg=COLOR_TEXTO, width=26, anchor="w").pack(side="left")
            if key != "humedad_porcentaje":
                lbl_preview = tk.Label(row, text="", font=FONT_PEQUEÑA, bg=COLOR_BG,
                                       fg="#757575", width=14, anchor="e")
                lbl_preview.pack(side="right")
                self._entries_preview[key] = lbl_preview
            if key == "humedad_porcentaje":
                entry = EntryConPlaceholder(row, "7.0", color_normal=COLOR_TEXTO,
                                           font=FONT_NORMAL, relief="solid", bd=1)
            else:
                entry = tk.Entry(row, font=FONT_NORMAL, relief="solid", bd=1)
            entry.pack(side="right", expand=True, fill="x")
            entry.bind("<KeyRelease>", lambda e: self._ing_refrescar_previsualizacion())
            self.entries[key] = entry
            if key == "azucares_totales_g":
                row_az = tk.Frame(tab2, bg=COLOR_BG)
                row_az.pack(fill="x", pady=(0, 3), padx=4)
                tk.Checkbutton(row_az,
                               text="      Es azúcar añadido (endulzante agregado a la "
                                    "mezcla, no intrínseco de fruta/jugo natural)",
                               variable=self._azucar_anadido_var,
                               font=FONT_PEQUEÑA, bg=COLOR_BG, fg=COLOR_TEXTO,
                               selectcolor="#FFFFFF", activebackground=COLOR_BG
                               ).pack(anchor="w")

        # ── Pestaña 3: Micronutrientes (vitaminas y minerales) ──
        tab3_outer, tab3, _ = self._crear_scroll_frame(notebook)
        notebook.add(tab3_outer, text="Micronutrientes")
        self._construir_seccion_micronutrientes(tab3)

        # ── Pestaña 4: Alérgenos, Aditivos y Requerimientos ──
        tab4_outer, tab4, _ = self._crear_scroll_frame(notebook)
        notebook.add(tab4_outer, text="Alérgenos, Aditivos y Requerimientos")
        self._construir_seccion_etiquetado(tab4)

        # Llegó desde la vista de detalle con un ingrediente puntual (editar
        # o clonar desde él): precarga sus datos sin obligar a buscarlo de
        # nuevo en el combo.
        if modo in ("modificar", "crear_desde_existente") and ing_id is not None:
            id_unico = next((k for k, v in self.mapa_ingredientes.items() if v == ing_id), None)
            if id_unico:
                self.combo_busqueda.set(id_unico)
            self.cargar_datos_en_formulario(ing_id=ing_id)

    def _grid_declarables(self, parent, tipo, color=None, excluir: frozenset = frozenset()):
        """Grilla de checkboxes para una categoría del catálogo DECLARABLES.
        `excluir`: códigos que ya se dibujaron aparte (ej. la familia de
        Gluten, con su propia jerarquía — ver _grid_alergenos)."""
        grid = tk.Frame(parent, bg=COLOR_BG)
        grid.pack(fill="x", padx=4, pady=(0, 6))
        items = [(c, n) for c, (n, t) in DECLARABLES.items() if t == tipo and c not in excluir]
        for i, (codigo, nombre) in enumerate(items):
            var = tk.BooleanVar(value=False)
            self._declarable_vars[codigo] = var
            sin = SIN_CODES.get(codigo)
            texto = f"  {nombre} (SIN {sin})" if sin else f"  {nombre}"
            # Aspartamo y su sal con acesulfamo disparan la leyenda de
            # fenilcetonúricos — se marca en el propio checkbox, no solo en
            # el aviso general de la categoría, para que no pase inadvertido.
            if codigo in CODIGOS_FENILALANINA:
                texto += "  ⚠ activa: Fenilalanina"
            tk.Checkbutton(grid, text=texto, variable=var,
                           font=FONT_NORMAL,
                           bg=COLOR_BG, fg=("#B71C1C" if codigo in CODIGOS_FENILALANINA
                                           else (color or COLOR_TEXTO)),
                           selectcolor="#FFFFFF", activebackground=COLOR_BG,
                           anchor="w").grid(row=i // 2, column=i % 2,
                                            sticky="w", padx=4)

    def _grid_alergenos(self, parent):
        """
        Gluten es el alérgeno principal con sub-opciones (origen del
        cereal): marcar cualquier cereal marca Gluten automáticamente;
        desmarcar Gluten con algún cereal activo los desmarca a todos — no
        se puede dejar un cereal sin su padre. El resto de alérgenos
        oficiales quedan en la grilla plana de siempre, debajo.
        """
        var_gluten = tk.BooleanVar(value=False)
        self._declarable_vars[CODIGO_GLUTEN_PADRE] = var_gluten
        vars_cereales = {c: tk.BooleanVar(value=False) for c in DECLARABLES if c in CODIGOS_GLUTEN}
        for codigo, var in vars_cereales.items():
            self._declarable_vars[codigo] = var

        def _cereal_cambiado():
            if any(v.get() for v in vars_cereales.values()):
                var_gluten.set(True)

        def _gluten_cambiado():
            if not var_gluten.get():
                for v in vars_cereales.values():
                    v.set(False)

        tk.Checkbutton(parent, text="  Gluten", variable=var_gluten,
                       font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                       selectcolor="#FFFFFF", activebackground=COLOR_BG,
                       command=_gluten_cambiado, anchor="w").pack(anchor="w", padx=4)

        grid_cereales = tk.Frame(parent, bg=COLOR_BG)
        grid_cereales.pack(fill="x", padx=4, pady=(0, 4))
        for i, codigo in enumerate(vars_cereales):
            nombre = DECLARABLES[codigo][0]
            tk.Checkbutton(grid_cereales, text=f"      ↳ {nombre}", variable=vars_cereales[codigo],
                           font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                           selectcolor="#FFFFFF", activebackground=COLOR_BG,
                           command=_cereal_cambiado, anchor="w"
                           ).grid(row=i // 2, column=i % 2, sticky="w", padx=4)

        self._grid_declarables(parent, TIPO_ALERGENO, excluir=CODIGOS_GLUTEN_FAMILIA)

    def _construir_seccion_etiquetado(self, frame_form):
        """
        Catálogos oficiales RSA (D.S. 977/1996) y Res. Ex. 427/2010 que el
        producto final hereda del árbol: alérgenos, colorantes destacados,
        edulcorantes no nutritivos y polialcoholes (unión), cafeína/taurina
        (propagación), requerimientos alimentarios (intersección). Las
        trazas de contaminación cruzada ya no se declaran por ingrediente
        aquí — se gestionarán desde la Configuración Global de Fábrica.
        """
        tk.Label(frame_form, text="A. Alérgenos Oficiales (Res. Ex. 427/2010, Art. 107 h)",
                 font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4)
        AyudaContextual(
            frame_form, self, "Marcar solo lo que la ficha técnica declara como presente."
            ).pack(anchor="w", padx=4, pady=(0, 2))
        self._grid_alergenos(frame_form)

        tk.Label(frame_form, text="B. Colorantes de Rotulación Destacada (Art. 136)",
                 font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4, pady=(4, 0))
        AyudaContextual(
            frame_form, self, "Exigen negrilla en la lista de ingredientes."
            ).pack(anchor="w", padx=4, pady=(0, 2))
        self._grid_declarables(frame_form, TIPO_COLORANTE, color="#C62828")

        tk.Label(frame_form, text="C. Edulcorantes No Nutritivos (Art. 146)",
                 font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4, pady=(4, 0))
        AyudaContextual(
            frame_form, self,
            "Exigen MAYÚSCULAS y negrilla. El aspartamo y su sal con "
            "acesulfamo agregan la leyenda de fenilcetonúricos."
            ).pack(anchor="w", padx=4, pady=(0, 2))
        self._grid_declarables(frame_form, TIPO_EDULCORANTE, color="#AD1457")

        tk.Label(frame_form, text="D. Polialcoholes / Polioles (Art. 151)",
                 font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4, pady=(4, 0))
        AyudaContextual(
            frame_form, self, "Cualquiera de estos agrega la advertencia de efecto laxante."
            ).pack(anchor="w", padx=4, pady=(0, 2))
        self._grid_declarables(frame_form, TIPO_POLIALCOHOL, color="#EF6C00")

        tk.Label(frame_form, text="E. Otros Compuestos con Advertencia",
                 font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4, pady=(4, 0))
        tk.Checkbutton(frame_form, text="  Cafeína añadida / Taurina (bebidas energéticas)",
                       variable=self._cafeina_var,
                       font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                       selectcolor="#FFFFFF", activebackground=COLOR_BG,
                       anchor="w").pack(anchor="w", padx=4, pady=(2, 4))

        tk.Label(frame_form, text="Requerimientos alimentarios",
                 font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4, pady=(10, 0))
        AyudaContextual(
            frame_form, self,
            "El producto final los hereda solo si TODAS sus materias primas los cumplen."
            ).pack(anchor="w", padx=4)

        grid_req = tk.Frame(frame_form, bg=COLOR_BG)
        grid_req.pack(fill="x", padx=4, pady=(2, 0))
        for i, (campo, etiqueta) in enumerate(REQUERIMIENTOS.items()):
            var = tk.BooleanVar(value=False)
            self._req_vars[campo] = var
            tk.Checkbutton(grid_req, text=f"  {etiqueta}", variable=var,
                           font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                           selectcolor="#FFFFFF", activebackground=COLOR_BG,
                           anchor="w").grid(row=i // 2, column=i % 2,
                                            sticky="w", padx=4)

    def _construir_seccion_micronutrientes(self, frame_form):
        """
        Campos de micronutrientes del ingrediente, uno por entrada del catálogo.

        Se dejan en blanco los que la ficha técnica del proveedor no declara;
        solo se guardan los que tengan un valor mayor a cero.
        """
        tk.Label(frame_form, text="Micronutrientes (por 100 g)",
                 font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w", padx=4)
        AyudaContextual(
            frame_form, self,
            "Se declaran en la tabla nutricional solo si aportan ≥5% "
            "de la DDR por porción (RSA Art 118).\n"
            "Deja en blanco los que la ficha técnica no informe."
            ).pack(anchor="w", padx=4, pady=(0, 4))

        with Session(engine) as s:
            catalogo = [
                {"id": m.id, "nombre": m.nombre, "unidad": m.unidad, "ddr": m.ddr}
                for m in s.query(Micronutriente).order_by(Micronutriente.id).all()
            ]

        if not catalogo:
            tk.Label(frame_form,
                     text=("⚠️  El catálogo de micronutrientes está vacío. "
                           "Ejecuta scripts/seed_welliz_canela.py para cargarlo."),
                     font=FONT_PEQUEÑA, bg=COLOR_BG, fg=COLOR_WARN,
                     justify="left").pack(anchor="w", padx=4, pady=4)
            return

        for m in catalogo:
            row = tk.Frame(frame_form, bg=COLOR_BG)
            row.pack(fill="x", pady=2, padx=4)
            tk.Label(row, text=f"{m['nombre']} ({m['unidad']})",
                     font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                     width=26, anchor="w").pack(side="left")
            entry = tk.Entry(row, font=FONT_NORMAL, relief="solid", bd=1)
            entry.pack(side="left", expand=True, fill="x")
            tk.Label(row, text=f"DDR {m['ddr']:g} {m['unidad']}",
                     font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#9E9E9E",
                     width=16, anchor="e").pack(side="right", padx=(6, 0))
            self._entries_micro[m["id"]] = entry
            self._nombres_micro[m["id"]] = m["nombre"]

    def _ing_adjuntar_archivos(self):
        """'+ Adjuntar archivo': permite elegir varios PDFs/imágenes a la
        vez — cada uno se agrega como un documento nuevo a la lista en
        memoria, sin tipo asignado (se puede elegir después en su fila)."""
        rutas = filedialog.askopenfilenames(
            title="Adjuntar documentos (ficha técnica, info nutricional, análisis...)",
            filetypes=[("PDF e imágenes", "*.pdf *.png *.jpg *.jpeg"),
                      ("Todos", "*.*")],
            initialdir="data/fichas_tecnicas")
        if not rutas:
            return
        for ruta in rutas:
            self._ing_documentos.append({
                "id": None, "nombre_archivo": os.path.basename(ruta),
                "ruta_archivo": ruta, "etiqueta_tipo": None,
            })
            if not self._e_fecha_ingreso.get().strip():
                from datetime import date
                st = os.stat(ruta)
                ts = getattr(st, "st_birthtime", st.st_mtime)
                self._e_fecha_ingreso.insert(0, str(date.fromtimestamp(ts)))
        self._refrescar_documentos()

    def _ing_quitar_documento(self, idx: int):
        del self._ing_documentos[idx]
        self._refrescar_documentos()

    def _ing_etiqueta_documento_cambiada(self, idx: int, var: tk.StringVar):
        self._ing_documentos[idx]["etiqueta_tipo"] = var.get().strip() or None

    def _ing_refrescar_previsualizacion(self):
        """
        En modo 'Por 100 ml': muestra junto a cada campo numérico (salvo
        Humedad, que ya es un % sin dimensión de masa/volumen) el valor
        equivalente por 100 g = valor_100ml / densidad, en tiempo real. En
        modo 'Por 100 g' no hay nada que convertir — los campos ya son el
        valor final — así que la columna de vista previa queda en blanco.
        """
        if self._modo_ingreso_var.get() != "100ml":
            for lbl in self._entries_preview.values():
                lbl.config(text="")
            return
        try:
            densidad = float(self._e_densidad.get().strip().replace(",", ".") or "1.0")
            if densidad <= 0:
                raise ValueError
        except ValueError:
            for lbl in self._entries_preview.values():
                lbl.config(text="⚠️ densidad inválida")
            return
        for key, lbl in self._entries_preview.items():
            texto = self.entries[key].get().strip().replace(",", ".")
            if not texto:
                lbl.config(text="")
                continue
            try:
                valor = float(texto)
            except ValueError:
                lbl.config(text="")
                continue
            lbl.config(text=f"≈ {valor / densidad:.4g} /100g")

    def _refrescar_documentos(self):
        """Redibuja la lista compacta de documentos adjuntos del formulario
        de Ingrediente: nombre clicable + tipo (editable) + 🗑 por fila."""
        for w in self._frame_documentos.winfo_children():
            w.destroy()
        if not self._ing_documentos:
            tk.Label(self._frame_documentos, text="Sin documentos adjuntos",
                    font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575",
                    anchor="w").pack(anchor="w")
            return
        for idx, doc in enumerate(self._ing_documentos):
            fila = tk.Frame(self._frame_documentos, bg=COLOR_BG)
            fila.pack(fill="x", pady=1)
            self._construir_enlace_archivo(fila, doc["nombre_archivo"], doc["ruta_archivo"])
            var = tk.StringVar(value=doc["etiqueta_tipo"] or "")
            combo = ttk.Combobox(fila, textvariable=var, values=self.TIPOS_DOCUMENTO,
                                 font=FONT_PEQUEÑA, width=16)
            combo.pack(side="left", padx=6)
            combo.bind("<<ComboboxSelected>>",
                      lambda e, i=idx, v=var: self._ing_etiqueta_documento_cambiada(i, v))
            combo.bind("<FocusOut>",
                      lambda e, i=idx, v=var: self._ing_etiqueta_documento_cambiada(i, v))
            self._boton(fila, "🗑", lambda i=idx: self._ing_quitar_documento(i),
                       color_bg=COLOR_PELIGRO, color_fg="white", ancho=3).pack(side="right")

    def _construir_enlace_archivo(self, parent, nombre_archivo: str, ruta_archivo: str):
        """Nombre de un documento adjunto como enlace clicable (abre con el
        visor del sistema al hacer clic)."""
        fuente_subrayada = (FONT_NORMAL[0], FONT_NORMAL[1], "underline")
        lbl = tk.Label(parent, text=f"📄 {nombre_archivo}", font=fuente_subrayada,
                      bg=COLOR_BG, fg=COLOR_ACENTO, cursor="hand2", anchor="w")
        lbl.pack(side="left")
        lbl.bind("<Button-1>", lambda _e: self._abrir_archivo(ruta_archivo))

    def _abrir_archivo(self, ruta: str):
        """
        Abre `ruta` con el visor predeterminado del sistema (os.startfile en
        Windows, open en macOS, xdg-open en Linux). Verifica que el archivo
        exista antes de intentarlo — un documento movido o borrado avisa en
        vez de lanzar una excepción sin control.
        """
        if not os.path.isfile(ruta):
            messagebox.showwarning(
                "Archivo no encontrado",
                f"No se encontró el archivo en:\n{ruta}\n\n"
                "Puede que se haya movido, renombrado o eliminado.")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(ruta)
            elif sys.platform == "darwin":
                subprocess.run(["open", ruta], check=True)
            else:
                subprocess.run(["xdg-open", ruta], check=True)
        except Exception as exc:
            messagebox.showerror("No se pudo abrir el archivo", str(exc))

    def cargar_datos_en_formulario(self, event=None, ing_id=None):
        if ing_id is None:
            seleccion = self.combo_busqueda.get()
            if not seleccion or seleccion not in self.mapa_ingredientes:
                return
            ing_id = self.mapa_ingredientes[seleccion]
        self.ingrediente_actual_id = ing_id
        with Session(engine) as s:
            ing = s.get(Ingrediente, self.ingrediente_actual_id)
            if ing is None:
                return
            self._critico_var.set(ing.critico)
            self._azucar_anadido_var.set(bool(ing.es_azucar_anadido))
            self._categoria_var.set(ing.categoria.nombre if ing.categoria else SIN_CATEGORIA)
            for key, entry in self.entries.items():
                valor = getattr(ing, key)
                if key in self._campos_en_fraccion:
                    valor = round(valor * 100.0, 6)
                entry.delete(0, tk.END)
                entry.insert(0, str(valor))
            # Trazabilidad
            self._e_fecha_ingreso.delete(0, tk.END)
            if ing.fecha_ingreso_ficha:
                self._e_fecha_ingreso.insert(0, str(ing.fecha_ingreso_ficha))
            # Lo guardado en la BD siempre es por 100 g (ver densidad en el
            # modelo) — al cargar, el modo de ingreso vuelve a "Por 100 g".
            self._modo_ingreso_var.set("100g")
            self._e_densidad.delete(0, tk.END)
            self._e_densidad.insert(0, f"{ing.densidad:g}" if ing.densidad is not None else "1.00")
            self._ing_refrescar_previsualizacion()
            self._ing_documentos = [
                {"id": d.id, "nombre_archivo": d.nombre_archivo,
                 "ruta_archivo": d.ruta_archivo, "etiqueta_tipo": d.etiqueta_tipo}
                for d in ing.documentos]
            self._refrescar_documentos()
            self._e_vida_util.delete(0, tk.END)
            self._e_vida_util.insert(
                0, self._dias_a_texto(ing.vida_util_dias, self._unidad_vida_util))
            # Etiquetado
            codigos_decl = set(ing.declarables or [])
            for codigo, var in self._declarable_vars.items():
                var.set(codigo in codigos_decl)
            self._cafeina_var.set(bool(ing.cafeina_taurina))
            for campo, var in self._req_vars.items():
                var.set(bool(getattr(ing, campo, False)))
            # Micronutrientes nativos: queda en blanco lo que el ingrediente no declara
            declarados = {im.micronutriente_id: im.cantidad_100g
                          for im in ing.micronutrientes}
            for mid, entry in self._entries_micro.items():
                entry.delete(0, tk.END)
                cantidad = declarados.get(mid)
                if cantidad:
                    entry.insert(0, f"{cantidad:g}")

    def _leer_micronutrientes_formulario(self) -> dict[int, float]:
        """
        Lee los campos de micronutrientes del formulario de ingredientes.

        Un campo en blanco no genera fila: que la ficha tecnica no informe un
        micronutriente no es lo mismo que declarar que vale cero. Por eso el
        cero tambien se descarta, en vez de guardarse como aporte nulo.
        """
        valores: dict[int, float] = {}
        for mid, entry in self._entries_micro.items():
            texto = entry.get().strip().replace(",", ".")
            if not texto:
                continue
            nombre = self._nombres_micro.get(mid, f"micronutriente {mid}")
            try:
                cantidad = float(texto)
            except ValueError:
                raise ValueError(f"El valor de '{nombre}' no es un numero valido.")
            if cantidad < 0:
                raise ValueError(f"El valor de '{nombre}' no puede ser negativo.")
            if cantidad > 0:
                valores[mid] = cantidad
        return valores

    def _sincronizar_micronutrientes(self, ing, micros: dict[int, float]):
        """
        Deja ingrediente_micronutriente igual a lo que muestra el formulario:
        actualiza las cantidades que cambiaron, agrega las nuevas y quita las
        que el usuario borro (delete-orphan emite el DELETE).
        """
        existentes = {im.micronutriente_id: im for im in ing.micronutrientes}
        for mid, cantidad in micros.items():
            if mid in existentes:
                existentes[mid].cantidad_100g = cantidad
            else:
                ing.micronutrientes.append(
                    IngredienteMicronutriente(micronutriente_id=mid,
                                              cantidad_100g=cantidad))
        for mid, im in existentes.items():
            if mid not in micros:
                ing.micronutrientes.remove(im)

    def guardar_ingrediente(self, modo):
        try:
            modo_ingreso = self._modo_ingreso_var.get()
            densidad_str = self._e_densidad.get().strip().replace(",", ".")
            try:
                densidad = float(densidad_str) if densidad_str else 1.0
                if densidad <= 0:
                    raise ValueError()
            except ValueError:
                raise ValueError("La densidad debe ser un número mayor que 0.")

            datos = {}
            for key, (label_text, tipo_dato) in self.campos_formulario.items():
                valor_str = self.entries[key].get().strip()
                if key == "fabricante" and not valor_str:
                    valor_str = "Genérico"
                if not valor_str:
                    if tipo_dato is str:
                        raise ValueError(f"El campo '{label_text}' no puede estar vacío.")
                    valor_str = "0.0"
                if tipo_dato is float:
                    valor_str = valor_str.replace(",", ".")
                valor = tipo_dato(valor_str)
                if key in self._campos_en_fraccion and tipo_dato is float:
                    valor = valor / 100.0
                elif modo_ingreso == "100ml" and tipo_dato is float and key != "costo_kg":
                    # La ficha venía por 100 ml: lo que se guarda siempre es
                    # por 100 g, para que receta/merma/Solver no cambien.
                    valor = valor / densidad
                datos[key] = valor
            datos["densidad"] = densidad
            datos["critico"] = self._critico_var.get()
            datos["es_azucar_anadido"] = self._azucar_anadido_var.get()
            datos["categoria_id"] = self.mapa_categorias.get(self._categoria_var.get())

            # Trazabilidad
            fv_str = self._e_fecha_ingreso.get().strip()
            if fv_str:
                from datetime import date
                datos["fecha_ingreso_ficha"] = date.fromisoformat(fv_str)
            else:
                datos["fecha_ingreso_ficha"] = None
            datos["vida_util_dias"] = self._texto_a_dias(
                self._e_vida_util.get(), self._unidad_vida_util)

            # Etiquetado (lista nueva: la columna JSON no detecta mutaciones)
            datos["declarables"] = [c for c, v in self._declarable_vars.items() if v.get()]
            datos["cafeina_taurina"] = self._cafeina_var.get()
            # "trazas" ya no se edita desde aquí (ver Configuración Global de
            # Fábrica); al no incluirse en `datos`, un ingrediente existente
            # conserva el valor que ya tenía y uno nuevo nace sin trazas.
            for campo, var in self._req_vars.items():
                datos[campo] = var.get()

            micros = self._leer_micronutrientes_formulario()

            with Session(engine) as s:
                if modo == "modificar":
                    if not self.ingrediente_actual_id:
                        raise ValueError("Debes seleccionar un ingrediente para modificar.")
                    ing = s.get(Ingrediente, self.ingrediente_actual_id)
                    for k, v in datos.items():
                        setattr(ing, k, v)
                    self._sincronizar_micronutrientes(ing, micros)
                else:
                    ing = Ingrediente(**datos)
                    for mid, cantidad in micros.items():
                        ing.micronutrientes.append(
                            IngredienteMicronutriente(micronutriente_id=mid,
                                                      cantidad_100g=cantidad))
                    s.add(ing)
                # Reemplaza la lista completa de documentos (igual que la
                # receta de un Producto): más simple que diferenciar
                # altas/bajas/ediciones fila por fila.
                ing.documentos = [
                    IngredienteDocumento(nombre_archivo=d["nombre_archivo"],
                                        ruta_archivo=d["ruta_archivo"],
                                        etiqueta_tipo=d["etiqueta_tipo"])
                    for d in self._ing_documentos]
                s.commit()
                ing_id_final = ing.id

            messagebox.showinfo("✅ Éxito", "Ingrediente guardado correctamente.")
            if self._ing_on_guardado is not None:
                self._ing_on_guardado(ing_id_final)
            else:
                self.mostrar_detalle_ingrediente(ing_id_final)
        except ValueError as exc:
            messagebox.showerror("Error de validación", str(exc))
        except IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe un ingrediente con ese nombre y fabricante.")
        except Exception as exc:
            messagebox.showerror("Error inesperado", str(exc))
