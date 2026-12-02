"""
Interfaz gráfica principal — Gestor Nutricional Pro Extrusion.

Usa el modelo unificado Producto: no hay distinción entre producto
intermedio y terminado, cualquiera puede etiquetarse o componer a otro.
"""
import os
import re
import subprocess
import sys
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.exc import IntegrityError
from src.database import engine
from src.models.ingrediente import Ingrediente, IngredienteDocumento
from src.models.producto import (Producto, RecetaIngrediente, RecetaProducto,
                                  CostoOperativo, NUTRIENTES, ETIQUETAS_NUTRIENTES,
                                  TIPOS_ALIMENTO, clonar_version, arbol_contiene)
from src.models.micronutriente import (Micronutriente, ProductoMicronutriente,
                                        IngredienteMicronutriente)
from src.models.categoria import Categoria
from src.models.configuracion import ConfiguracionGlobal, UNIDADES_VIDA_UTIL
from src.normativas import (calcular_sellos, listar_normativas, validar_alimento_infantil,
                           validar_certificaciones_planta)
from src.etiquetado import (consolidar_etiquetado, DECLARABLES, SIN_CODES,
                            REQUERIMIENTOS, CODIGOS_FENILALANINA,
                            CODIGOS_GLUTEN, CODIGO_GLUTEN_PADRE, CODIGOS_GLUTEN_FAMILIA,
                            TIPO_ALERGENO, TIPO_COLORANTE, TIPO_EDULCORANTE,
                            TIPO_POLIALCOHOL, TIPO_ADVERTENCIA, TIPO_TRAZA)
from src.utils.redondeo import redondear_minsal
from src.utils.matriz_nutricional import (construir_arbol_matriz, rebalancear_grupo,
                                          buscar_objetivo, cargar_datos, _receta_directa)
from src.ui.matriz_widget import MatrizNutricional
from src.ui.ayuda import AyudaContextual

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
# nombre real de una Categoria (ver AppNutricion._mapa_categorias).
SIN_CATEGORIA = "(Sin categoría)"

# Conversión de vida útil: la base de datos siempre guarda días
# (Ingrediente.vida_util_dias / Producto.vida_util_dias_override); esto solo
# convierte lo que se muestra/ingresa según ConfiguracionGlobal.unidad_vida_util.
UNIDAD_ETIQUETA: dict[str, str] = {"dias": "Días", "semanas": "Semanas", "meses": "Meses"}
UNIDAD_DIVISOR:  dict[str, int] = {"dias": 1, "semanas": 7, "meses": 30}


class AppNutricion(tk.Tk):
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
            "humedad_porcentaje":     ("Humedad (%, ej: 7.0)",           float),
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

    # ══════════════════════════════════════════════════════════════════════════
    # UTILIDADES GENERALES
    # ══════════════════════════════════════════════════════════════════════════

    def limpiar_pantalla(self):
        for w in self.container.winfo_children():
            w.destroy()
        self.entries.clear()
        self._declarable_vars.clear()
        self._req_vars.clear()
        self._entries_micro.clear()
        self._nombres_micro.clear()
        self.ingrediente_actual_id = None

    def _boton(self, parent, texto, comando,
               color_bg="#E0E0E0", color_fg=COLOR_TEXTO, ancho=28):
        return tk.Button(parent, text=texto, command=comando,
                         bg=color_bg, fg=color_fg, font=FONT_NORMAL,
                         width=ancho, relief="flat", cursor="hand2",
                         activebackground=color_bg, activeforeground=color_fg,
                         pady=6)

    def _separador(self, parent):
        tk.Frame(parent, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=6)

    def _crear_scroll_frame(self, parent):
        outer = tk.Frame(parent, bg=COLOR_BG)
        canvas = tk.Canvas(outer, bg=COLOR_BG, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=COLOR_BG)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(win_id, width=e.width))
        # La rueda se liga a esta ventana y no con bind_all: si no, el último
        # canvas creado (p.ej. el de la tabla nutricional) se queda con la
        # rueda de toda la app y el formulario de atrás deja de scrollear.
        raiz = parent.winfo_toplevel()
        raiz.bind("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
        raiz.bind("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))
        raiz.bind("<MouseWheel>",
                  lambda e: canvas.yview_scroll(int(-1*(e.delta/120)), "units"))
        return outer, inner, canvas

    def _cabecera(self, titulo, volver_cmd, acciones=(), parent=None):
        """
        Cabecera estándar de toda vista secundaria (todo lo que no sea el
        explorador/menú raíz): el botón ← Volver siempre en la esquina
        superior izquierda, el título a su lado, y las acciones propias de
        la vista (Guardar, Editar, Ver Tabla Nutricional...) a la derecha.
        Un solo layout para las seis vistas — nadie tiene que reaprender
        dónde está "volver" al cambiar de pantalla.

        `acciones`: lista de (texto, comando, kwargs_de_boton); el primer
        elemento queda más a la derecha (es la acción principal de la vista).
        `parent`: por defecto self.container; la Tabla Nutricional vive en
        su propio Toplevel y pasa ese como parent.
        """
        fila = tk.Frame(parent or self.container, bg=COLOR_BG)
        fila.pack(fill="x", padx=15, pady=(14, 4))
        # "Volver" y los botones de acción se empacan PRIMERO para que
        # reserven su espacio real (ancho fijo, nunca se aplastan); el
        # título se empaca AL FINAL con el ancho que quede libre, así que
        # un nombre largo envuelve en vez de invadir los botones.
        self._boton(fila, "← Volver", volver_cmd, ancho=12).pack(side="left")
        if acciones:
            botonera = tk.Frame(fila, bg=COLOR_BG)
            botonera.pack(side="right")
            for texto, comando, kwargs in acciones:
                self._boton(botonera, texto, comando, **kwargs).pack(side="right", padx=(6, 0))
        titulo_lbl = tk.Label(fila, text=titulo, font=FONT_TITULO, bg=COLOR_BG,
                              justify="left", anchor="w")
        titulo_lbl.pack(side="left", fill="both", expand=True, padx=(14, 10))
        # El ancho real que le toca solo se sabe en tiempo de ejecución (el
        # resto del layout, incluida la ventana, puede cambiar); recalcular
        # el wraplength en cada <Configure> es el mismo truco que usa el
        # canvas de _crear_scroll_frame para su ancho interno.
        titulo_lbl.bind("<Configure>",
                        lambda e: titulo_lbl.config(wraplength=max(e.width - 4, 50)))
        return fila

    def _combobox_buscable(self, parent, opciones, callback):
        var = tk.StringVar()
        combo = ttk.Combobox(parent, textvariable=var, width=45, font=FONT_NORMAL)
        combo['values'] = opciones

        def _filter(event):
            if event.keysym in ("Down", "Up", "Return", "Escape"):
                return
            texto = var.get().lower().strip()
            filtradas = [o for o in opciones if texto in o.lower()] if texto else opciones
            combo['values'] = filtradas
            if filtradas:
                try:
                    combo.tk.eval(f"ttk::combobox::Post {combo}")
                    # El popdown es una ventana propia que recién le roba el
                    # foco al Entry al terminar de mapearse — update_idletasks
                    # fuerza ese mapeo ahora mismo para devolverle el foco
                    # enseguida, sin tocar cursor/selección, en vez de que
                    # cada tecla obligue a volver a hacer clic para seguir.
                    combo.update_idletasks()
                    combo.focus_set()
                except Exception:
                    pass

        combo.bind('<KeyRelease>', _filter)
        combo.bind('<<ComboboxSelected>>', callback)
        return combo

    def _recargar_mapa_ingredientes(self):
        with Session(engine) as s:
            ings = s.query(Ingrediente).order_by(Ingrediente.nombre).all()
            self.mapa_ingredientes = {ing.id_unico: ing.id for ing in ings}

    def _crear_combobox_buscable(self, parent, callback):
        self._recargar_mapa_ingredientes()
        return self._combobox_buscable(parent, sorted(self.mapa_ingredientes), callback)

    # Badges que distinguen el origen de cada componente de receta.
    BADGE_ING  = "[Ingrediente]"
    BADGE_PROD = "[Producto]"

    def _ver_ficha_componente(self, tipo: str, comp_id: int, volver_a=None):
        """Abre la Vista de Detalle del componente — Ingrediente o Producto
        (ya con el id exacto de la versión referenciada)."""
        if tipo == "ingrediente":
            self.mostrar_detalle_ingrediente(comp_id, volver_a=volver_a)
        else:
            self.mostrar_detalle_producto(comp_id, volver_a=volver_a)

    def _menu_contextual_componente(self, event, tipo: str, comp_id: int, preparar_volver=None,
                                    permutar_factory=None, ruta=None, solver_cb=None):
        """
        Menú flotante de clic derecho sobre un componente (Ingrediente o
        Producto) en cualquier tabla/matriz de receta: "Ver ficha" y,
        opcionalmente, "Permutar componente" y "Solver / Buscar objetivo"
        (esta última solo sobre una celda de nutriente, nunca sobre un
        encabezado de columna — ver _menu_contextual_desde_celda).

        `preparar_volver()`: se llama AHORA, con la pantalla actual todavía
        viva (antes de navegar a la ficha) — ahí es donde quien la pasó
        puede fotografiar lo que haga falta (ej. un formulario de receta en
        curso, que mostrar_formulario_producto() reiniciaría si se reabriera
        tal cual) y retornar el callback real que "← Volver" va a ejecutar.
        Sin esto, "← Volver" cae al explorador por defecto.

        `permutar_factory(tipo, comp_id, ruta) -> callable|None`: igual de
        inmediato — construye AHORA el callback de "Permutar componente"
        (sabe a qué lista pertenece `ruta`, None para una fila directa).
        Si no se pasa, esa opción no aparece.

        `solver_cb`: callback YA resuelto (sin argumentos) de "Solver /
        Buscar objetivo" — None la oculta.
        """
        volver_a = preparar_volver() if preparar_volver is not None else None
        permutar_cb = (permutar_factory(tipo, comp_id, ruta)
                       if permutar_factory is not None else None)
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Ver ficha",
                         command=lambda: self._ver_ficha_componente(tipo, comp_id, volver_a))
        if permutar_cb is not None:
            menu.add_command(label="Permutar componente", command=permutar_cb)
        if solver_cb is not None:
            menu.add_command(label="Solver / Buscar objetivo", command=solver_cb)
        menu.tk_popup(event.x_root, event.y_root)

    def _menu_contextual_desde_ruta(self, ruta, event, preparar_volver=None, permutar_factory=None):
        """
        Para MatrizNutricional (on_menu_contextual, encabezados de columna):
        su `ruta` siempre termina en "tipo:id" (ver construir_arbol_matriz)
        — de ahí se identifica el componente exacto, encabezado de hoja o
        de grupo. Nunca incluye "Solver" (solo tiene sentido sobre una
        celda de nutriente concreta).
        """
        if not ruta:
            return
        tipo, id_str = ruta[-1].split(":")
        self._menu_contextual_componente(event, tipo, int(id_str), preparar_volver,
                                         permutar_factory, ruta)

    def _menu_contextual_desde_celda(self, ruta, clave_nutriente, valor_total, pct_efectivo,
                                     nombre, event, preparar_volver=None, permutar_factory=None,
                                     accion_solver=None):
        """
        Para MatrizNutricional (on_menu_contextual_celda): clic derecho
        sobre una celda de nutriente (fila × columna) — el mismo menú de
        "Ver ficha"/"Permutar componente" de cualquier columna, más una
        tercera opción, "Solver / Buscar objetivo", con la fila (nutriente)
        y la columna (componente) de esa celda ya preseleccionadas.

        `accion_solver(ruta, clave_nutriente, valor_total, pct_efectivo,
        nombre, event)`: se llama solo si el usuario elige esa opción —
        abre el modal rápido de valor deseado y resuelve/aplica.
        """
        if not ruta:
            return
        tipo, id_str = ruta[-1].split(":")
        solver_cb = ((lambda: accion_solver(ruta, clave_nutriente, valor_total,
                                            pct_efectivo, nombre, event))
                    if accion_solver is not None else None)
        self._menu_contextual_componente(event, tipo, int(id_str), preparar_volver,
                                         permutar_factory, ruta, solver_cb)

    def _bind_menu_contextual_treeview(self, tree, resolver, preparar_volver=None,
                                       permutar_factory=None):
        """
        Activa el clic derecho (<Button-3>, y <Button-2> para macOS) sobre
        las filas de `tree`: selecciona la fila bajo el cursor
        (identify_row) y abre "Ver ficha" si `resolver(iid) -> (tipo, id)`
        identifica un componente para esa fila (None = fila sin componente,
        ej. "Sin componentes").
        """
        def _clic_derecho(event):
            iid = tree.identify_row(event.y)
            if not iid:
                return
            tree.selection_set(iid)
            resultado = resolver(iid)
            if resultado is None:
                return
            tipo, comp_id = resultado
            self._menu_contextual_componente(event, tipo, comp_id, preparar_volver,
                                             permutar_factory)
        tree.bind("<Button-3>", _clic_derecho)
        tree.bind("<Button-2>", _clic_derecho)

    def _reemplazar_en_lista(self, lista, tipo_viejo, id_viejo, nuevo_tipo, nuevo_id, nuevo_nombre) -> bool:
        """
        En `lista` (formato de receta: [{"tipo","id","nombre","pct"}, ...]),
        reemplaza el componente (tipo_viejo, id_viejo) por (nuevo_tipo,
        nuevo_id, nuevo_nombre) conservando su % exacto. Si el reemplazo ya
        estaba en la misma lista, suma ambas proporciones en una sola fila
        en vez de dejar una fila duplicada. Retorna False si no encontró
        el componente a reemplazar.
        """
        idx_viejo = next((i for i, f in enumerate(lista)
                         if f["tipo"] == tipo_viejo and f["id"] == id_viejo), None)
        if idx_viejo is None:
            return False
        pct = lista[idx_viejo]["pct"]
        idx_existente = next((i for i, f in enumerate(lista)
                             if i != idx_viejo and f["tipo"] == nuevo_tipo
                             and f["id"] == nuevo_id), None)
        del lista[idx_viejo]
        if idx_existente is not None:
            if idx_existente > idx_viejo:
                idx_existente -= 1
            lista[idx_existente]["pct"] += pct
        else:
            lista.append({"tipo": nuevo_tipo, "id": nuevo_id, "nombre": nuevo_nombre, "pct": pct})
        return True

    def _mostrar_selector_reemplazo(self, excluir_tipo, excluir_id, validar_ciclo=None):
        """
        Modal bloqueante para "Permutar componente": la MISMA estructura de
        árbol que el explorador principal (Ingredientes agrupados por
        categoría; Productos en Vendibles/Uso Interno, también por
        categoría — Borradores no aparece porque no son elegibles como
        componente), con buscador en tiempo real encima. Excluye el propio
        componente que se está reemplazando (no consigo mismo).

        `validar_ciclo(comp_id) -> str|None`: solo se invoca si el elegido
        es un Producto — si retorna un mensaje, se muestra como error y el
        modal sigue abierto (no se puede confirmar esa elección).

        Retorna (tipo, id, nombre) o None si se cancela.
        """
        with Session(engine) as s:
            ingredientes_validos = [
                i for i in s.query(Ingrediente).order_by(Ingrediente.nombre).all()
                if not (excluir_tipo == "ingrediente" and i.id == excluir_id)]
            productos_validos = [
                p for p in self._productos_catalogo(s, incluir_borradores=False)
                if not (excluir_tipo == "producto" and p.id == excluir_id)]
            for i in ingredientes_validos:
                _ = i.categoria
            for p in productos_validos:
                _ = p.categoria

        mapa_items: dict[str, tuple[str, int, str]] = {}   # iid de hoja -> (tipo, id, nombre)

        ventana = tk.Toplevel(self)
        ventana.title("Permutar componente")
        ventana.geometry("520x560")
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()

        tk.Label(ventana, text="Reemplazar por:", font=FONT_TITULO, bg=COLOR_BG).pack(
            anchor="w", padx=15, pady=(14, 4))

        e_buscar = tk.Entry(ventana, font=FONT_NORMAL, relief="solid", bd=1)
        e_buscar.pack(fill="x", padx=15, pady=(0, 6))

        frame_arbol = tk.Frame(ventana, bg=COLOR_BG)
        frame_arbol.pack(fill="both", expand=True, padx=15, pady=(0, 8))
        tree = ttk.Treeview(frame_arbol, show="tree", selectmode="browse")
        sb = ttk.Scrollbar(frame_arbol, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        def _quitar_si_vacio(nodo):
            if not tree.get_children(nodo):
                tree.delete(nodo)

        def _reconstruir(filtro=""):
            tree.delete(*tree.get_children())
            mapa_items.clear()
            f = filtro.strip().lower()

            nodo_ing = tree.insert("", "end", text="📦 Ingredientes", open=bool(f))
            ings = [i for i in ingredientes_validos
                   if not f or f in i.nombre.lower() or f in (i.fabricante or "").lower()]
            for iid, i in self._insertar_agrupado_por_categoria(
                    tree, nodo_ing, ings, lambda i: f"{i.nombre} — {i.fabricante}", bool(f)):
                mapa_items[iid] = ("ingrediente", i.id, i.id_unico)

            nodo_prod = tree.insert("", "end", text="🧪 Productos", open=bool(f))
            nodo_vend = tree.insert(nodo_prod, "end", text="✅ Productos Vendibles", open=bool(f))
            nodo_interno = tree.insert(nodo_prod, "end",
                                       text="🔧 Preparaciones / Uso Interno", open=bool(f))
            prods = [p for p in productos_validos if not f or f in p.nombre.lower()]
            for iid, p in self._insertar_agrupado_por_categoria(
                    tree, nodo_vend, [p for p in prods if p.es_vendible],
                    lambda p: p.nombre, bool(f)):
                mapa_items[iid] = ("producto", p.id, p.nombre)
            for iid, p in self._insertar_agrupado_por_categoria(
                    tree, nodo_interno, [p for p in prods if not p.es_vendible],
                    lambda p: p.nombre, bool(f)):
                mapa_items[iid] = ("producto", p.id, p.nombre)

            if f:   # con texto buscado: las ramas que quedaron sin nada se ocultan
                _quitar_si_vacio(nodo_vend)
                _quitar_si_vacio(nodo_interno)
                _quitar_si_vacio(nodo_prod)
                _quitar_si_vacio(nodo_ing)

        def _filtrar(_event=None):
            _reconstruir(e_buscar.get())

        e_buscar.bind("<KeyRelease>", _filtrar)
        _reconstruir()

        resultado = {"valor": None}

        def _confirmar(_event=None):
            sel = tree.selection()
            if not sel or sel[0] not in mapa_items:
                return   # nada seleccionado o es una carpeta: no hay nada que confirmar
            tipo, comp_id, nombre = mapa_items[sel[0]]
            if tipo == "producto" and validar_ciclo is not None:
                error = validar_ciclo(comp_id)
                if error:
                    messagebox.showerror("No se puede permutar", error)
                    return
            resultado["valor"] = (tipo, comp_id, nombre)
            ventana.destroy()

        tree.bind("<Double-1>", _confirmar)

        fila_botones = tk.Frame(ventana, bg=COLOR_BG)
        fila_botones.pack(fill="x", padx=15, pady=(0, 12))
        self._boton(fila_botones, "Cancelar", ventana.destroy, ancho=14).pack(side="left")
        self._boton(fila_botones, "✓ Permutar", _confirmar,
                   color_bg=COLOR_EXITO, color_fg="white", ancho=16).pack(side="right")

        self.wait_window(ventana)
        return resultado["valor"]

    def _preguntar_modo_guardado_permuta(self, nombre_dueño) -> str | None:
        """
        Modal bloqueante de 3 botones para cambios hechos desde la Vista de
        Detalle (fuera del editor, escriben directo a la base) — "Permutar
        componente" y "Solver / Buscar objetivo": ¿modificar la receta
        actual (afecta a cualquier otro producto que también la use) o
        crear una nueva versión (no afecta a nadie más)?
        Retorna "actual" | "nueva" | None (canceló).
        """
        ventana = tk.Toplevel(self)
        ventana.title("Guardar cambio")
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()
        tk.Label(ventana, text=f"¿Cómo guardar el cambio en '{nombre_dueño}'?",
                font=FONT_NORMAL, bg=COLOR_BG, wraplength=420,
                justify="left").pack(padx=15, pady=(14, 10))

        resultado = {"valor": None}

        def _elegir(valor):
            resultado["valor"] = valor
            ventana.destroy()

        fila = tk.Frame(ventana, bg=COLOR_BG)
        fila.pack(padx=15, pady=(0, 14))
        self._boton(fila, "Cancelar", ventana.destroy, ancho=12).pack(side="left", padx=4)
        self._boton(fila, "Receta actual", lambda: _elegir("actual"), ancho=16
                   ).pack(side="left", padx=4)
        self._boton(fila, "Nueva versión", lambda: _elegir("nueva"),
                   color_bg=COLOR_EXITO, color_fg="white", ancho=16).pack(side="left", padx=4)

        ventana.update_idletasks()
        ventana.geometry(f"{max(ventana.winfo_reqwidth() + 20, 460)}x{ventana.winfo_reqheight()}")
        self.wait_window(ventana)
        return resultado["valor"]

    def _preguntar_destino_definitivo(self, nombre_producto) -> bool | None:
        """
        Modal bloqueante al guardar en definitiva un Producto que venía de
        Borradores: exige elegir destino antes de dejar Borradores, en vez
        de caer en silencio al valor que tuviera el checkbox del formulario.
        Retorna True (Vendible) | False (Uso Interno) | None (canceló).
        """
        ventana = tk.Toplevel(self)
        ventana.title("Destino del producto")
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()
        tk.Label(ventana,
                text=f"'{nombre_producto}' sale de Borradores. ¿Es un Producto Vendible "
                     "(Producto Terminado) o de Uso Interno?",
                font=FONT_NORMAL, bg=COLOR_BG, wraplength=420,
                justify="left").pack(padx=15, pady=(14, 10))

        resultado = {"valor": None}

        def _elegir(valor):
            resultado["valor"] = valor
            ventana.destroy()

        fila = tk.Frame(ventana, bg=COLOR_BG)
        fila.pack(padx=15, pady=(0, 14))
        self._boton(fila, "Cancelar", ventana.destroy, ancho=12).pack(side="left", padx=4)
        self._boton(fila, "Uso Interno", lambda: _elegir(False), ancho=14
                   ).pack(side="left", padx=4)
        self._boton(fila, "✅ Vendible", lambda: _elegir(True),
                   color_bg=COLOR_EXITO, color_fg="white", ancho=14).pack(side="left", padx=4)

        ventana.update_idletasks()
        ventana.geometry(f"{max(ventana.winfo_reqwidth() + 20, 460)}x{ventana.winfo_reqheight()}")
        self.wait_window(ventana)
        return resultado["valor"]

    def _mostrar_dialogo_rapido_objetivo(self, nombre_nutriente, valor_actual_total,
                                         nombre_componente, pct_actual_componente,
                                         on_confirmar, event=None):
        """
        Modal compacto para "Solver / Buscar objetivo" desde el menú
        contextual de una celda de la matriz: fila y columna ya vienen
        preseleccionadas (se muestran, no se eligen), un único campo
        editable con foco automático y Enter para confirmar.
        `on_confirmar(valor_deseado: float)` se llama al confirmar.
        """
        ventana = tk.Toplevel(self)
        ventana.title("Buscar Objetivo")
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()
        if event is not None:
            ventana.geometry(f"+{max(event.x_root - 20, 0)}+{max(event.y_root - 20, 0)}")

        tk.Label(ventana, text=f"Nutriente objetivo: {nombre_nutriente}", font=FONT_BOLD,
                bg=COLOR_BG, wraplength=360, justify="left").pack(
                    anchor="w", padx=15, pady=(14, 0))
        tk.Label(ventana, text=f"Actual: {valor_actual_total:.3f} / 100 g",
                font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575").pack(anchor="w", padx=15)

        tk.Label(ventana, text=f"Componente a ajustar: {nombre_componente}", font=FONT_BOLD,
                bg=COLOR_BG, wraplength=360, justify="left").pack(
                    anchor="w", padx=15, pady=(8, 0))
        tk.Label(ventana, text=f"% actual: {pct_actual_componente:.2f}%",
                font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575").pack(anchor="w", padx=15)

        fila_valor = tk.Frame(ventana, bg=COLOR_BG)
        fila_valor.pack(fill="x", padx=15, pady=(10, 4))
        tk.Label(fila_valor, text="Valor deseado (/100g):", font=FONT_NORMAL,
                bg=COLOR_BG).pack(side="left")
        e_valor = tk.Entry(fila_valor, font=FONT_NORMAL, width=12, relief="solid", bd=1)
        e_valor.pack(side="left", padx=(6, 0))
        e_valor.insert(0, f"{valor_actual_total:.4g}")
        e_valor.select_range(0, tk.END)
        e_valor.focus_set()

        def _confirmar(_event=None):
            try:
                valor = float(e_valor.get().strip().replace(",", "."))
            except ValueError:
                messagebox.showerror("Error", "Ingresa un valor numérico válido.")
                return
            ventana.destroy()
            on_confirmar(valor)

        e_valor.bind("<Return>", _confirmar)

        fila_botones = tk.Frame(ventana, bg=COLOR_BG)
        fila_botones.pack(fill="x", padx=15, pady=(8, 14))
        self._boton(fila_botones, "Cancelar", ventana.destroy, ancho=12).pack(side="left")
        self._boton(fila_botones, "🎯 Calcular y aplicar", _confirmar,
                   color_bg=COLOR_ACENTO, color_fg="white", ancho=20).pack(side="right")

        ventana.update_idletasks()
        ventana.geometry(f"{max(ventana.winfo_reqwidth() + 20, 380)}x{ventana.winfo_reqheight()}")

    def _productos_catalogo(self, s, incluir_borradores: bool = True) -> list[Producto]:
        """
        Un Producto por familia — el de mayor version_numero ("activa" por
        defecto) — para el árbol explorador y el selector de componentes.
        Las versiones anteriores quedan encapsuladas: solo se navegan desde
        el selector de versión de su propia ficha/editor, no aparecen
        sueltas en estas listas (evita ensuciar el catálogo principal).

        `incluir_borradores=False`: para el selector de componentes de una
        receta — un borrador (suma de % puede no ser 100%, puede borrarse
        en cualquier momento) no debería poder usarse como ingrediente de
        OTRO producto todavía.
        """
        activa_por_familia: dict[int, Producto] = {}
        for p in s.query(Producto).all():
            if not incluir_borradores and p.es_borrador:
                continue
            actual = activa_por_familia.get(p.familia_id)
            if actual is None or p.version_numero > actual.version_numero:
                activa_por_familia[p.familia_id] = p
        return sorted(activa_por_familia.values(), key=lambda p: p.nombre.lower())

    def _opciones_componentes(self, excluir_prod_id=None):
        """
        Lista única de componentes elegibles para una receta: todos los
        Ingredientes y la versión activa de cada Producto (vendible o de uso
        interno), excepto la familia completa del propio Producto en edición
        (evita auto-referencia directa, incluso contra otra de sus versiones).

        Cada etiqueta cierra con "[Tipo · Categoría]" (ej. "Harina de Avena
        - Molino XYZ [Ingrediente · Harinas]") para que el buscador deje ver
        la categoría sin tener que abrir cada ficha.

        Retorna {etiqueta: (tipo, id, nombre_sin_badge)}.
        """
        opciones = {}
        with Session(engine) as s:
            for ing in s.query(Ingrediente).order_by(Ingrediente.nombre).all():
                cat = ing.categoria.nombre if ing.categoria else "Sin categoría"
                opciones[f"{ing.id_unico} [Ingrediente · {cat}]"] = (
                    "ingrediente", ing.id, ing.id_unico)
            familia_excluida = None
            if excluir_prod_id is not None:
                excluido = s.get(Producto, excluir_prod_id)
                if excluido is not None:
                    familia_excluida = excluido.familia_id
            for p in self._productos_catalogo(s, incluir_borradores=False):
                if p.familia_id == familia_excluida:
                    continue
                cat = p.categoria.nombre if p.categoria else "Sin categoría"
                opciones[f"{p.nombre} [Producto · {cat}]"] = (
                    "producto", p.id, p.nombre)
        return opciones

    def _config_global(self) -> dict:
        """
        {"unidad_vida_util", "texto_trazas_planta", "planta_certificada_kosher",
        "planta_certificada_halal", "planta_certificada_sin_gluten"} del
        registro único (id=1) de ConfiguracionGlobal. main.py ya lo asegura
        al iniciar la app; si de todos modos no existe (ej. un script que
        no pasó por ahí), se crea aquí con los valores por defecto.
        """
        with Session(engine) as s:
            cfg = s.get(ConfiguracionGlobal, 1)
            if cfg is None:
                cfg = ConfiguracionGlobal(id=1)
                s.add(cfg)
                s.commit()
            return {"unidad_vida_util": cfg.unidad_vida_util,
                    "texto_trazas_planta": cfg.texto_trazas_planta,
                    "planta_certificada_kosher": cfg.planta_certificada_kosher,
                    "planta_certificada_halal": cfg.planta_certificada_halal,
                    "planta_certificada_sin_gluten": cfg.planta_certificada_sin_gluten,
                    "mostrar_ayudas": cfg.mostrar_ayudas}

    def _actualizar_ayudas_global(self):
        """Tras guardar Configuración Global: aplica el nuevo
        mostrar_ayudas de inmediato a toda AyudaContextual viva en
        pantalla (de paso descarta las que ya no existen), sin reiniciar."""
        vivas = [a for a in self._ayudas_activas if a.winfo_exists()]
        self._ayudas_activas = vivas
        for a in vivas:
            a.actualizar()

    def _etiqueta_vida_util(self, unidad: str, manual: bool = False) -> str:
        """"Vida útil (días)" / "Vida útil manual (semanas, opcional)" etc."""
        unidad_txt = UNIDAD_ETIQUETA.get(unidad, "Días").lower()
        if manual:
            return f"Vida útil manual ({unidad_txt}, opcional)"
        return f"Vida útil ({unidad_txt})"

    def _dias_a_texto(self, dias: int | None, unidad: str) -> str:
        """Días (como se guardan) -> texto en la unidad activa, para mostrar
        o precargar un campo (sin decimales innecesarios: "2", no "2.0")."""
        if dias is None:
            return ""
        return f"{dias / UNIDAD_DIVISOR.get(unidad, 1):g}"

    def _texto_a_dias(self, texto: str, unidad: str) -> int | None:
        """Texto ingresado en la unidad activa -> días, para guardar en la base."""
        texto = texto.strip()
        if not texto:
            return None
        valor = float(texto.replace(",", "."))
        return round(valor * UNIDAD_DIVISOR.get(unidad, 1))

    def _mapa_categorias(self) -> dict[str, int | None]:
        """{etiqueta: id} para los combos de categoría — siempre empieza con
        el centinela SIN_CATEGORIA -> None."""
        with Session(engine) as s:
            cats = s.query(Categoria).order_by(Categoria.nombre).all()
        mapa: dict[str, int | None] = {SIN_CATEGORIA: None}
        mapa.update({c.nombre: c.id for c in cats})
        return mapa

    def _refrescar_combo_categoria(self, combo, var, mapa: dict):
        """
        Abre el gestor de categorías (modal, bloquea hasta cerrarse) y, al
        volver, refresca `combo`/`mapa` en el sitio con lo que haya quedado
        — así el '+' de un formulario no obliga a cerrarlo y reabrirlo para
        ver una categoría nueva/renombrada/eliminada.
        """
        self.mostrar_gestor_categorias()
        mapa.clear()
        mapa.update(self._mapa_categorias())
        combo["values"] = list(mapa)
        if var.get() not in mapa:
            var.set(SIN_CATEGORIA)

    def _insertar_agrupado_por_categoria(self, tree, nodo_padre, items, texto_item, abrir):
        """
        Inserta `items` bajo `nodo_padre` del árbol explorador, agrupados en
        subcarpetas colapsables por categoría (alfabético; "Sin Categoría"
        al final). Cada item debe tener `.categoria` (o None).

        Retorna [(iid_hoja, item), ...] para que el llamador registre sus
        propios nodos en self._tree_nodos.
        """
        grupos: dict[str, list] = {}
        for item in items:
            nombre_cat = item.categoria.nombre if item.categoria else "Sin Categoría"
            grupos.setdefault(nombre_cat, []).append(item)

        resultado = []
        for nombre_cat in sorted(grupos, key=lambda n: (n == "Sin Categoría", n.lower())):
            nodo_cat = tree.insert(nodo_padre, "end", text=f"📁 {nombre_cat}", open=abrir)
            for item in grupos[nombre_cat]:
                iid = tree.insert(nodo_cat, "end", text=texto_item(item))
                resultado.append((iid, item))
        return resultado

    def _categoria_crear(self, nombre: str) -> bool:
        """Crea una categoría nueva. False (con aviso) si vacía o duplicada."""
        nombre = nombre.strip()
        if not nombre:
            messagebox.showerror("Error de validación",
                                 "El nombre de la categoría no puede quedar vacío.")
            return False
        with Session(engine) as s:
            s.add(Categoria(nombre=nombre))
            try:
                s.commit()
            except IntegrityError:
                messagebox.showerror("Duplicado", "Ya existe una categoría con ese nombre.")
                return False
        return True

    def _categoria_renombrar(self, cat_id: int, nuevo: str) -> bool:
        """Renombra una categoría existente. False (con aviso) si vacío o duplicado."""
        nuevo = nuevo.strip()
        if not nuevo:
            messagebox.showerror("Error de validación", "El nombre no puede quedar vacío.")
            return False
        with Session(engine) as s:
            duplicado = (s.query(Categoria)
                        .filter(Categoria.nombre == nuevo, Categoria.id != cat_id).first())
            if duplicado:
                messagebox.showerror("Duplicado", "Ya existe una categoría con ese nombre.")
                return False
            cat = s.get(Categoria, cat_id)
            if cat is None:
                return False
            cat.nombre = nuevo
            s.commit()
        return True

    def _categoria_eliminar(self, cat_id: int, confirmar: bool = True) -> bool:
        """
        Elimina una categoría. Los Ingrediente/Producto que la usaban quedan
        con categoria_id=NULL ("Sin categoría") — nunca se borran. Se
        desclasifican ANTES del DELETE porque esta base no activa el
        pragma foreign_keys, así que un ON DELETE declarado en el modelo no
        se ejecutaría solo.
        """
        with Session(engine) as s:
            cat = s.get(Categoria, cat_id)
            if cat is None:
                return False
            nombre = cat.nombre
            n_ing = s.query(Ingrediente).filter_by(categoria_id=cat_id).count()
            n_prod = s.query(Producto).filter_by(categoria_id=cat_id).count()
        if confirmar:
            aviso = f"¿Eliminar la categoría '{nombre}'?"
            if n_ing or n_prod:
                aviso += (f"\n\n{n_ing + n_prod} ítem(s) quedarán como "
                         "\"Sin categoría\" (no se borran).")
            if not messagebox.askyesno("Confirmar eliminación", aviso):
                return False
        with Session(engine) as s:
            s.query(Ingrediente).filter_by(categoria_id=cat_id).update({"categoria_id": None})
            s.query(Producto).filter_by(categoria_id=cat_id).update({"categoria_id": None})
            cat = s.get(Categoria, cat_id)
            if cat is not None:
                s.delete(cat)
            s.commit()
        return True

    def mostrar_gestor_categorias(self):
        """
        CRUD de categorías en un modal bloqueante (grab_set + wait_window) —
        la lógica vive en _categoria_crear/_renombrar/_eliminar, esto solo
        conecta los widgets.
        """
        ventana = tk.Toplevel(self)
        ventana.title("Gestor de Categorías")
        ventana.geometry("420x420")
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()

        tk.Label(ventana, text="Categorías", font=FONT_TITULO, bg=COLOR_BG).pack(
            anchor="w", padx=15, pady=(14, 4))

        frame_lista = tk.Frame(ventana, bg=COLOR_BG)
        frame_lista.pack(fill="both", expand=True, padx=15, pady=4)
        lista = tk.Listbox(frame_lista, font=FONT_NORMAL, activestyle="none",
                           selectbackground=COLOR_ACENTO)
        sb = ttk.Scrollbar(frame_lista, orient="vertical", command=lista.yview)
        lista.configure(yscrollcommand=sb.set)
        lista.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        ids_por_fila: list[int] = []

        def _recargar():
            lista.delete(0, tk.END)
            ids_por_fila.clear()
            with Session(engine) as s:
                for c in s.query(Categoria).order_by(Categoria.nombre).all():
                    lista.insert(tk.END, c.nombre)
                    ids_por_fila.append(c.id)

        fila_nueva = tk.Frame(ventana, bg=COLOR_BG)
        fila_nueva.pack(fill="x", padx=15, pady=(4, 8))
        e_nueva = tk.Entry(fila_nueva, font=FONT_NORMAL, relief="solid", bd=1)
        e_nueva.pack(side="left", fill="x", expand=True)

        def _agregar():
            if self._categoria_crear(e_nueva.get()):
                e_nueva.delete(0, tk.END)
                _recargar()
        self._boton(fila_nueva, "➕ Agregar", _agregar,
                   color_bg=COLOR_ACENTO, color_fg="white", ancho=12).pack(side="left", padx=(6, 0))

        def _renombrar():
            sel = lista.curselection()
            if not sel:
                messagebox.showerror("Sin selección", "Selecciona una categoría para renombrar.")
                return
            cat_id = ids_por_fila[sel[0]]
            nuevo = simpledialog.askstring("Renombrar categoría", "Nuevo nombre:",
                                           initialvalue=lista.get(sel[0]), parent=ventana)
            if nuevo is None:
                return
            if self._categoria_renombrar(cat_id, nuevo):
                _recargar()

        def _eliminar():
            sel = lista.curselection()
            if not sel:
                messagebox.showerror("Sin selección", "Selecciona una categoría para eliminar.")
                return
            if self._categoria_eliminar(ids_por_fila[sel[0]]):
                _recargar()

        fila_acciones = tk.Frame(ventana, bg=COLOR_BG)
        fila_acciones.pack(fill="x", padx=15, pady=(0, 8))
        self._boton(fila_acciones, "✎ Renombrar", _renombrar, ancho=14).pack(side="left")
        self._boton(fila_acciones, "🗑️ Eliminar", _eliminar,
                   color_bg=COLOR_PELIGRO, color_fg="white", ancho=14).pack(side="left", padx=(6, 0))

        self._boton(ventana, "Cerrar", ventana.destroy, ancho=14).pack(pady=(0, 12))

        _recargar()
        self.wait_window(ventana)

    def mostrar_configuracion_global(self):
        """
        Modal bloqueante: unidad de visualización/ingreso de vida útil (la
        base de datos siempre guarda en días) y la leyenda única de trazas
        de contaminación cruzada de toda la planta.
        """
        cfg = self._config_global()

        ventana = tk.Toplevel(self)
        ventana.title("Configuración Global")
        ventana.geometry("560x680")
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()

        tk.Label(ventana, text="Configuración Global de Planta", font=FONT_TITULO,
                 bg=COLOR_BG).pack(anchor="w", padx=15, pady=(14, 6))

        lf_ayudas = tk.LabelFrame(ventana, text=" Ayudas en Pantalla ", bg=COLOR_BG,
                                 font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf_ayudas.pack(fill="x", padx=15, pady=5)
        var_mostrar_ayudas = tk.BooleanVar(value=cfg["mostrar_ayudas"])
        tk.Checkbutton(lf_ayudas,
                       text="  Mostrar textos de ayuda desplegados en los formularios",
                       variable=var_mostrar_ayudas,
                       font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                       selectcolor="#FFFFFF", activebackground=COLOR_BG,
                       anchor="w").pack(anchor="w", padx=4, pady=6)

        lf_unidad = tk.LabelFrame(ventana, text=" Unidad de Vida Útil ", bg=COLOR_BG,
                                  font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf_unidad.pack(fill="x", padx=15, pady=5)
        AyudaContextual(
            lf_unidad, self,
            "La base de datos siempre guarda la vida útil en días; esto solo "
            "cambia cómo se muestra y se ingresa en formularios y fichas.",
            wraplength=500).pack(anchor="w", padx=8, pady=(6, 2))
        unidad_var = tk.StringVar(value=cfg["unidad_vida_util"])
        fila_unidad = tk.Frame(lf_unidad, bg=COLOR_BG)
        fila_unidad.pack(fill="x", padx=8, pady=(0, 8))
        for valor in UNIDADES_VIDA_UTIL:
            tk.Radiobutton(fila_unidad, text=UNIDAD_ETIQUETA.get(valor, valor.capitalize()),
                           variable=unidad_var, value=valor, font=FONT_NORMAL, bg=COLOR_BG,
                           fg=COLOR_TEXTO, selectcolor="#FFFFFF", activebackground=COLOR_BG
                           ).pack(side="left", padx=(0, 14))

        lf_cert = tk.LabelFrame(ventana, text=" Certificaciones Vigentes de la Planta ",
                               bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf_cert.pack(fill="x", padx=15, pady=5)
        AyudaContextual(
            lf_cert, self,
            "Cumplir con los insumos no basta para declarar estas propiedades "
            "en el etiquetado sin la certificación de planta correspondiente.",
            wraplength=500).pack(anchor="w", padx=8, pady=(6, 2))
        var_kosher = tk.BooleanVar(value=cfg["planta_certificada_kosher"])
        var_halal = tk.BooleanVar(value=cfg["planta_certificada_halal"])
        var_sin_gluten = tk.BooleanVar(value=cfg["planta_certificada_sin_gluten"])
        for var, texto in ((var_kosher, "Planta con certificación Kosher vigente"),
                           (var_halal, "Planta con certificación Halal vigente"),
                           (var_sin_gluten,
                            "Planta certificada / validada Libre de Gluten (Sin TACC)")):
            tk.Checkbutton(lf_cert, text=f"  {texto}", variable=var,
                           font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                           selectcolor="#FFFFFF", activebackground=COLOR_BG,
                           anchor="w").pack(anchor="w", padx=4, pady=(0, 4))

        lf_trazas = tk.LabelFrame(ventana, text=" Trazas de Contaminación Cruzada (Planta) ",
                                  bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf_trazas.pack(fill="both", expand=True, padx=15, pady=5)
        AyudaContextual(
            lf_trazas, self,
            "Leyenda única que se agrega a la etiqueta de TODOS los productos.",
            wraplength=500).pack(anchor="w", padx=8, pady=(6, 2))

        txt_trazas = tk.Text(lf_trazas, font=FONT_NORMAL, height=4, wrap="word",
                             relief="solid", bd=1)
        txt_trazas.pack(fill="x", padx=8, pady=(0, 4))
        txt_trazas.insert("1.0", cfg["texto_trazas_planta"] or "")

        tk.Label(lf_trazas, text="Agregar rápido (alérgenos oficiales):",
                 font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575").pack(
                     anchor="w", padx=8, pady=(4, 2))
        fila_rapidos = tk.Frame(lf_trazas, bg=COLOR_BG)
        fila_rapidos.pack(fill="x", padx=8, pady=(0, 8))

        def _agregar_frase(nombre_alergeno):
            # Solo agrega si no está ya — el texto sigue siendo libremente
            # editable, esto es apenas una ayuda para armarlo más rápido.
            frase = f"Elaborado en líneas que también procesan {nombre_alergeno}."
            actual = txt_trazas.get("1.0", "end-1c").strip()
            if frase in actual:
                return
            nuevo = f"{actual} {frase}".strip() if actual else frase
            txt_trazas.delete("1.0", "end")
            txt_trazas.insert("1.0", nuevo)

        nombres_alergenos = sorted({n for n, t in DECLARABLES.values() if t == TIPO_ALERGENO})
        for i, nombre in enumerate(nombres_alergenos):
            tk.Button(fila_rapidos, text=f"+ {nombre}", font=FONT_PEQUEÑA,
                     command=lambda n=nombre: _agregar_frase(n),
                     bg="#E0E0E0", relief="flat", cursor="hand2"
                     ).grid(row=i // 4, column=i % 4, sticky="w", padx=2, pady=2)

        def _guardar():
            with Session(engine) as s:
                cfg_db = s.get(ConfiguracionGlobal, 1)
                if cfg_db is None:
                    cfg_db = ConfiguracionGlobal(id=1)
                    s.add(cfg_db)
                cfg_db.unidad_vida_util = unidad_var.get()
                cfg_db.texto_trazas_planta = txt_trazas.get("1.0", "end-1c").strip()
                cfg_db.planta_certificada_kosher = var_kosher.get()
                cfg_db.planta_certificada_halal = var_halal.get()
                cfg_db.planta_certificada_sin_gluten = var_sin_gluten.get()
                cfg_db.mostrar_ayudas = var_mostrar_ayudas.get()
                s.commit()
            self._actualizar_ayudas_global()
            messagebox.showinfo("✅ Guardado", "Configuración global actualizada.")
            ventana.destroy()

        fila_botones = tk.Frame(ventana, bg=COLOR_BG)
        fila_botones.pack(fill="x", padx=15, pady=(4, 12))
        self._boton(fila_botones, "Cancelar", ventana.destroy, ancho=14).pack(side="left")
        self._boton(fila_botones, "💾 Guardar Configuración", _guardar,
                   color_bg=COLOR_EXITO, color_fg="white", ancho=22).pack(side="right")

        self.wait_window(ventana)

    def _construir_selector_version(self, parent, s, p, on_cambiar):
        """
        Si `p` pertenece a una familia con más de una versión, dibuja un
        combo "Versión: vN (nota)" con todas ellas más un botón para
        renombrar la nota de la que está seleccionada. Al elegir otra
        versión del combo, llama on_cambiar(id_elegido) (navega). Al
        renombrar, el combo se actualiza en el momento sin navegar — así
        no se pierde nada si se usa desde el editor con cambios sin guardar.
        No dibuja nada si `p` es la única versión.
        """
        familia = (s.query(Producto).filter_by(familia_id=p.familia_id)
                  .order_by(Producto.version_numero).all())
        if len(familia) <= 1:
            return None
        datos = {m.id: m.etiqueta_version for m in familia}
        fila = tk.Frame(parent, bg=COLOR_BG)
        fila.pack(anchor="w", padx=15, pady=(4, 0))
        tk.Label(fila, text="Versión:", font=FONT_NORMAL, bg=COLOR_BG).pack(side="left")
        var = tk.StringVar(value=datos[p.id])
        combo = ttk.Combobox(fila, textvariable=var, values=list(datos.values()),
                             width=32, font=FONT_NORMAL, state="readonly")
        combo.pack(side="left", padx=(6, 0))

        def _cambio(_event):
            nuevo_id = next((i for i, et in datos.items() if et == var.get()), None)
            if nuevo_id is not None and nuevo_id != p.id:
                on_cambiar(nuevo_id)
        combo.bind("<<ComboboxSelected>>", _cambio)

        def _renombrar():
            with Session(engine) as s2:
                nota_actual = s2.get(Producto, p.id).version_nota
            if not self._prod_renombrar_version(p.id, p.familia_id, nota_actual):
                return
            with Session(engine) as s2:
                nueva_etq = s2.get(Producto, p.id).etiqueta_version
            datos[p.id] = nueva_etq
            combo["values"] = list(datos.values())
            var.set(nueva_etq)
        self._boton(fila, "✎ Renombrar", _renombrar, ancho=14).pack(side="left", padx=(8, 0))
        self._boton(fila, "⤴ Guardar como producto nuevo",
                   lambda: self._prod_extraer_como_producto_nuevo(p.id),
                   ancho=26).pack(side="left", padx=(8, 0))

        def _eliminar():
            activa_id = self._prod_eliminar_version(p.id, p.familia_id)
            if activa_id is not None:
                on_cambiar(activa_id)
        self._boton(fila, "🗑 Eliminar versión", _eliminar,
                   color_bg=COLOR_PELIGRO, color_fg="white", ancho=18).pack(side="left", padx=(8, 0))
        return fila

    def _prod_renombrar_version(self, prod_id, familia_id, nota_actual) -> bool:
        """
        Pide el nuevo nombre/nota de una versión y lo guarda, validando que
        no quede vacío ni repita el de otra versión de la misma familia.
        Retorna True si guardó.
        """
        nuevo = simpledialog.askstring(
            "Renombrar versión", "Nombre/nota para esta versión:",
            initialvalue=nota_actual or "", parent=self)
        if nuevo is None:
            return False
        nuevo = nuevo.strip()
        if not nuevo:
            messagebox.showerror("Error de validación",
                                 "El nombre de la versión no puede quedar vacío.")
            return False
        with Session(engine) as s:
            notas_hermanas = [n for (n,) in s.query(Producto.version_nota)
                              .filter(Producto.familia_id == familia_id,
                                     Producto.id != prod_id).all()]
            if any((n or "").strip().lower() == nuevo.lower() for n in notas_hermanas):
                messagebox.showerror(
                    "Duplicado", "Ya existe otra versión de este producto con ese nombre.")
                return False
            p = s.get(Producto, prod_id)
            p.version_nota = nuevo
            s.commit()
        return True

    def _prod_eliminar_version(self, prod_id, familia_id) -> int | None:
        """
        Elimina la versión `prod_id` de su familia — nunca la última: si no
        queda ninguna otra, avisa y no hace nada. Si algún otro Producto la
        usa como componente hijo, pide confirmar listando esos padres y
        repuntea esas referencias a la versión que quede activa (la de
        mayor version_numero restante) antes de borrar — esa misma versión
        pasa a ser la activa del catálogo (se deriva automáticamente, no
        hay que marcar nada aparte) y a la que vuelve la ficha.

        Retorna el id de la versión activa resultante, o None si se
        canceló o se bloqueó (nada que hacer en ese caso).
        """
        with Session(engine) as s:
            version = s.get(Producto, prod_id)
            if version is None:
                return None
            nombre_version = version.etiqueta_version
            nombre_producto = version.nombre

            hermanas = (s.query(Producto)
                       .filter(Producto.familia_id == familia_id, Producto.id != prod_id)
                       .order_by(Producto.version_numero.desc()).all())
            if not hermanas:
                messagebox.showwarning(
                    "No se puede eliminar",
                    "No se puede eliminar la única versión del producto. Para borrar "
                    "el producto completo, utiliza el botón Eliminar del explorador.")
                return None
            activa_id = hermanas[0].id

            padres = (s.query(RecetaProducto.padre_id)
                     .filter(RecetaProducto.hijo_id == prod_id).distinct().all())
            nombres_padres = [s.get(Producto, pid).nombre for (pid,) in padres]

        mensaje = (f"¿Está seguro de eliminar la versión '{nombre_version}' de "
                  f"'{nombre_producto}'? Esta acción no se puede deshacer.")
        if nombres_padres:
            mensaje += ("\n\nEstá en uso como componente de: " + ", ".join(nombres_padres) +
                       ".\nEsas referencias se reasignarán a la versión que quede activa.")
        if not messagebox.askyesno("Confirmar eliminación", mensaje):
            return None

        with Session(engine) as s:
            if nombres_padres:
                s.query(RecetaProducto).filter_by(hijo_id=prod_id).update({"hijo_id": activa_id})
            version = s.get(Producto, prod_id)
            s.delete(version)
            s.commit()
        return activa_id

    def _prod_extraer_como_producto_nuevo(self, prod_id):
        """
        Promueve la versión guardada `prod_id` a un Producto independiente:
        familia propia (nace como v1), nombre nuevo. Es la copia GUARDADA en
        la base, no el estado sin guardar del editor — para eso ya existe
        "🔀 Guardar como nueva versión". La familia de origen no se toca ni
        se repuntea: el nuevo producto queda suelto, visible en el árbol y
        el selector de componentes como cualquier otro.
        """
        nombre_nuevo = simpledialog.askstring(
            "Guardar como producto nuevo",
            "Nombre para el nuevo producto independiente:", parent=self)
        if nombre_nuevo is None:
            return
        nombre_nuevo = nombre_nuevo.strip()
        if not nombre_nuevo:
            messagebox.showerror("Error de validación", "El nombre no puede quedar vacío.")
            return
        try:
            with Session(engine) as s:
                original = s.get(Producto, prod_id)
                if original is None:
                    messagebox.showerror("Error", "Producto no encontrado.")
                    return
                nueva = clonar_version(s, original, nombre_nuevo)
                s.flush()
                nueva.familia_id = nueva.id
                nueva.version_numero = 1
                nueva.version_nota = None
                s.commit()
                nueva_id = nueva.id
        except IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe un Producto con ese nombre.")
            return
        except Exception as exc:
            messagebox.showerror("Error inesperado", str(exc))
            return

        messagebox.showinfo("✅ Producto creado",
                            f"'{nombre_nuevo}' ahora es un producto independiente.")
        self.mostrar_detalle_producto(nueva_id)

    def _selectinload_completo(self):
        """Carga eager completa para calcular tabla nutricional recursiva."""
        return [
            selectinload(Producto.receta_ingredientes)
                .selectinload(RecetaIngrediente.ingrediente),
            selectinload(Producto.receta_productos)
                .selectinload(RecetaProducto.hijo)
                .selectinload(Producto.receta_ingredientes)
                .selectinload(RecetaIngrediente.ingrediente),
            selectinload(Producto.receta_productos)
                .selectinload(RecetaProducto.hijo)
                .selectinload(Producto.costos_operativos),
            selectinload(Producto.costos_operativos),
            selectinload(Producto.micronutrientes)
                .selectinload(ProductoMicronutriente.micronutriente),
            selectinload(Producto.receta_productos)
                .selectinload(RecetaProducto.hijo)
                .selectinload(Producto.micronutrientes)
                .selectinload(ProductoMicronutriente.micronutriente),
        ]

    # ══════════════════════════════════════════════════════════════════════════
    # VENTANA TABLA NUTRICIONAL + SELLOS
    # ══════════════════════════════════════════════════════════════════════════

    def _construir_desglose_caducidad(self, parent, prod_id, expandido=False):
        """
        Resumen de vida útil + lista (de menor a mayor duración) de los
        componentes directos del producto. Doble clic en un producto baja
        un nivel. La lista se despliega al hacer clic en la vida útil.
        """
        unidad = self._config_global()["unidad_vida_util"]
        sufijo = UNIDAD_ETIQUETA.get(unidad, "Días").lower()
        with Session(engine) as s:
            p = s.get(Producto, prod_id)
            efectiva = p.vida_util_dias_efectiva()
            calculada = p.vida_util_dias_calculada()
            override = p.vida_util_dias_override
            comps = p.componentes_vida_util()

        fmt = lambda v: f"{self._dias_a_texto(v, unidad)} {sufijo}" if v is not None else "sin dato"
        txt = f"Vida útil: {fmt(efectiva)}"
        color = "#555555"
        if override is not None:
            txt += f"  (manual; calculada por componentes: {fmt(calculada)})"
            if calculada is not None and override > calculada:
                txt += "  ⚠️ mayor que el componente más corto"
                color = COLOR_WARN
        else:
            txt += "  (calculada por componentes)"
        lbl = tk.Label(parent, text=txt, font=FONT_BOLD, bg=COLOR_BG, fg=color,
                       cursor="hand2" if comps else "")
        lbl.pack(pady=(4, 2))
        if not comps:
            return

        cuerpo = tk.Frame(parent, bg=COLOR_BG)
        estado = {"abierto": False}

        def alternar(_event=None):
            estado["abierto"] = not estado["abierto"]
            if estado["abierto"]:
                cuerpo.pack(fill="x", after=lbl)
            else:
                cuerpo.pack_forget()
            lbl.config(text=("▼ " if estado["abierto"] else "▶ ") + txt)

        lbl.bind("<Button-1>", alternar)
        frame = tk.Frame(cuerpo, bg=COLOR_BG)
        frame.pack(fill="x", padx=20)
        tree = ttk.Treeview(frame, columns=("tipo", "nombre", "dias"),
                            show="headings", height=min(max(len(comps), 2), 6))
        tree.heading("tipo", text="Tipo")
        tree.heading("nombre", text="Componente (↓ menor duración)")
        tree.heading("dias", text=UNIDAD_ETIQUETA.get(unidad, "Días"))
        tree.column("tipo", width=90, anchor="center")
        tree.column("nombre", width=380)
        tree.column("dias", width=90, anchor="center")
        tree.pack(fill="x")
        destinos = {}
        for c in comps:
            es_prod = c["tipo"] == "producto"
            iid = tree.insert("", "end", values=(
                "Producto ▸" if es_prod else "Ingrediente", c["nombre"],
                self._dias_a_texto(c["dias"], unidad) if c["dias"] is not None else "—"))
            if es_prod:
                destinos[iid] = (c["id"], c["nombre"])

        def bajar(_event):
            sel = tree.selection()
            if sel and sel[0] in destinos:
                pid, nombre = destinos[sel[0]]
                win = tk.Toplevel(self)
                win.title(f"Desglose de vida útil — {nombre}")
                win.config(bg=COLOR_BG)
                win.geometry("560x340")
                tk.Label(win, text=nombre, font=FONT_TITULO, bg=COLOR_BG).pack(pady=(12, 2))
                self._construir_desglose_caducidad(win, pid, expandido=True)
        tree.bind("<Double-1>", bajar)
        tk.Label(cuerpo, text="Doble clic en un Producto ▸ para ver sus componentes.",
                 font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575").pack()
        lbl.config(text="▶ " + txt)
        if expandido:
            alternar()

    def _acordeon(self, parent, resumen, color="#555555", abierto=False):
        """Título clicable + frame plegable. Retorna el frame del contenido."""
        lbl = tk.Label(parent, text="▶ " + resumen, font=FONT_BOLD, bg=COLOR_BG,
                       fg=color, cursor="hand2")
        lbl.pack(anchor="w")
        cuerpo = tk.Frame(parent, bg=COLOR_BG)
        estado = {"abierto": False}

        def alternar(_event=None):
            estado["abierto"] = not estado["abierto"]
            if estado["abierto"]:
                cuerpo.pack(fill="x", after=lbl)
            else:
                cuerpo.pack_forget()
            lbl.config(text=("▼ " if estado["abierto"] else "▶ ") + resumen)

        lbl.bind("<Button-1>", alternar)
        if abierto:
            alternar()
        return cuerpo

    def _texto_con_negritas(self, parent, markdown, alto=3):
        """
        Pinta un string con **negritas** en un Text de solo lectura.
        Text y no Label porque la lista de ingredientes se copia tal cual al
        arte de la etiqueta, y así el usuario puede seleccionarla.
        """
        txt = tk.Text(parent, height=alto, wrap="word", font=FONT_NORMAL,
                      bg="#FFFFFF", fg=COLOR_TEXTO, relief="solid", bd=1,
                      padx=6, pady=4)
        txt.tag_configure("negrita", font=FONT_BOLD)
        for trozo in re.split(r"(\*\*[^*]+\*\*)", markdown):
            if not trozo:
                continue
            if trozo.startswith("**") and trozo.endswith("**"):
                txt.insert("end", trozo[2:-2], "negrita")
            else:
                txt.insert("end", trozo)
        txt.config(state="disabled")
        txt.pack(fill="x", padx=20, pady=(2, 0))
        return txt

    def _construir_bloque_etiquetado(self, parent, ficha, cfg=None):
        """
        Lista de ingredientes aplanada (tabla + string listo para el arte),
        «Contiene:» en negrilla y cuerpo mayor, trazas en párrafo aparte,
        desglose desplegable de requerimientos alimentarios, y si certifica
        con la planta (`cfg`, de AppNutricion._config_global()) las
        declaraciones Kosher/Halal/Libre de Gluten listas para etiquetar.
        """
        tk.Frame(parent, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
        marco = tk.Frame(parent, bg=COLOR_BG)
        marco.pack(fill="x", padx=15, pady=(0, 4))

        resumen = (f"Ingredientes (RSA Art 107): {len(ficha.ingredientes)} "
                   f"materias primas — total {ficha.total_porcentaje:.2f}%")
        color = COLOR_WARN if abs(ficha.total_porcentaje - 100.0) > 0.01 else "#555555"
        cuerpo = self._acordeon(marco, resumen, color)

        tree = ttk.Treeview(cuerpo, columns=("ing", "pct", "al"),
                            show="headings",
                            height=min(max(len(ficha.ingredientes), 2), 10))
        tree.heading("ing", text="Ingrediente (↓ mayor cantidad)")
        tree.heading("pct", text="%")
        tree.heading("al", text="Declara")
        tree.column("ing", width=380)
        tree.column("pct", width=80, anchor="center")
        tree.column("al", width=200)
        tree.tag_configure("con_alergeno", foreground="#C62828")
        tree.pack(fill="x", padx=20)
        for linea in ficha.ingredientes:
            marcas = ", ".join(DECLARABLES.get(c, (c, ""))[0] for c in linea.declarables)
            tree.insert("", "end", values=(linea.nombre, f"{linea.porcentaje:.3f}", marcas),
                        tags=("con_alergeno",) if marcas else ())

        # String listo para el arte: orden decreciente, colorantes/edulcorantes
        # en negrilla, alérgenos entre paréntesis, cerrado por las leyendas
        # obligatorias y las trazas — el párrafo completo de la etiqueta.
        tk.Label(marco, text="Lista para el envase:", font=FONT_PEQUEÑA,
                 bg=COLOR_BG, fg="#757575").pack(anchor="w", pady=(6, 0))
        self._texto_con_negritas(marco, ficha.texto_ingredientes())

        # «Contiene:» — negrilla y cuerpo mayor, como exige la rotulación
        for texto in (ficha.texto_contiene(), ficha.texto_colorantes()):
            if texto:
                tk.Label(marco, text=texto, font=("Segoe UI", 12, "bold"),
                         bg=COLOR_BG, fg="#C62828", wraplength=680,
                         justify="left").pack(anchor="w", pady=(4, 0))

        # Desglose sanitario: solo lo que el árbol realmente activó
        cuerpo_al = self._acordeon(
            marco,
            (f"Desglose sanitario: {len(ficha.alertas)} declaraciones"
             if ficha.alertas else "Desglose sanitario: ninguna declaración"),
            "#C62828" if ficha.alertas else "#43A047")

        if not ficha.alertas:
            tk.Label(cuerpo_al,
                     text=("✓ Libre de alérgenos, colorantes destacados, "
                           "edulcorantes, polialcoholes y trazas declarables"),
                     font=FONT_NORMAL, bg=COLOR_BG, fg="#43A047").pack(anchor="w", padx=20)
        else:
            tree_al = ttk.Treeview(cuerpo_al, columns=("qué", "tipo", "quién"),
                                   show="headings", height=len(ficha.alertas))
            tree_al.heading("qué", text="Alérgeno / Aditivo")
            tree_al.heading("tipo", text="Tipo de Declaración")
            tree_al.heading("quién", text="Ingredientes que lo contienen")
            # "qué" ancha porque las trazas y leyendas son frases completas
            tree_al.column("qué", width=240)
            tree_al.column("tipo", width=190, anchor="center")
            tree_al.column("quién", width=250)
            tree_al.tag_configure(TIPO_ALERGENO, foreground="#C62828")
            tree_al.tag_configure(TIPO_COLORANTE, foreground="#AD1457")
            tree_al.tag_configure(TIPO_EDULCORANTE, foreground="#6A1B9A")
            tree_al.tag_configure(TIPO_POLIALCOHOL, foreground="#EF6C00")
            tree_al.tag_configure(TIPO_ADVERTENCIA, foreground="#B71C1C")
            tree_al.tag_configure(TIPO_TRAZA, foreground="#757575")
            tree_al.pack(fill="x", padx=20)
            for a in ficha.alertas:
                tree_al.insert("", "end", tags=(a.tipo,),
                               values=(a.nombre, a.etiqueta_tipo,
                                       ", ".join(a.responsables)))

        # Desglose de requerimientos: qué se cumple y, si no, quién lo impide
        n_cumple = sum(1 for k in REQUERIMIENTOS if ficha.cumple(k))
        cuerpo_req = self._acordeon(
            marco, f"Requerimientos alimentarios: {n_cumple}/{len(REQUERIMIENTOS)} se cumplen",
            "#43A047" if n_cumple else "#757575")

        tree_req = ttk.Treeview(cuerpo_req, columns=("req", "estado", "culpa"),
                                show="headings", height=len(REQUERIMIENTOS))
        tree_req.heading("req", text="Requisito alimentario")
        tree_req.heading("estado", text="Estado")
        tree_req.heading("culpa", text="Ingredientes que no cumplen")
        tree_req.column("req", width=170)
        tree_req.column("estado", width=110, anchor="center")
        tree_req.column("culpa", width=380)
        tree_req.tag_configure("si", foreground="#43A047")
        tree_req.tag_configure("no", foreground="#C62828")
        tree_req.pack(fill="x", padx=20)
        for campo, etiqueta in REQUERIMIENTOS.items():
            cumple = ficha.cumple(campo)
            culpables = ", ".join(ficha.requerimientos.get(campo, []))
            tree_req.insert("", "end", tags=("si" if cumple else "no",),
                            values=(etiqueta,
                                    "SÍ CUMPLE" if cumple else "NO CUMPLE",
                                    "—" if cumple else (culpables or "sin ingredientes")))

        # Certificaciones de planta: lo que la receta cumple no siempre basta
        # para declararlo en el etiquetado sin la certificación vigente.
        if cfg is not None:
            resultados_cert = validar_certificaciones_planta(ficha, cfg)
            if resultados_cert:
                colores_nivel = {"ok": "#2E7D32", "alerta": COLOR_WARN, "info": "#1565C0"}
                frame_cert = tk.Frame(marco, bg=COLOR_BG)
                frame_cert.pack(fill="x", pady=(6, 0))
                tk.Label(frame_cert, text="Certificaciones de Planta:", font=FONT_BOLD,
                        bg=COLOR_BG, fg=COLOR_TEXTO).pack(anchor="w")
                for r in resultados_cert:
                    tk.Label(frame_cert, text=r["mensaje"], font=FONT_NORMAL, bg=COLOR_BG,
                            fg=colores_nivel.get(r["nivel"], COLOR_TEXTO), wraplength=680,
                            justify="left").pack(anchor="w", pady=(2, 0))

    def _tabla_nutricional_a_texto(self, nombre_producto, tabla_100g, tabla_porcion,
                                   porcion_g, merma_pct, factor, costo_kg, critico,
                                   humedad_final_pct, micronutrientes, ficha) -> str:
        """
        Texto plano para copiar al portapapeles: la tabla nutricional en
        TSV (tabulado — pega directo como columnas en Excel) seguida del
        resumen de ingredientes y alérgenos en texto corrido.
        """
        lineas = [
            nombre_producto,
            f"Humedad: {humedad_final_pct:.2f}%\tConcentración: {merma_pct:.4f}%\t"
            f"Factor: ×{factor:.5f}",
            f"Crítico: {'Sí' if critico else 'No'}\tCosto final: ${costo_kg:,.2f} /kg",
            "",
            f"Nutriente\tPor 100 g\tPor {porcion_g:.0f} g",
        ]
        for key in NUTRIENTES:
            label = ETIQUETAS_NUTRIENTES.get(key, key)
            v100 = tabla_100g.get(key, 0.0)
            vpor = tabla_porcion.get(key, 0.0)
            lineas.append(f"{label}\t{redondear_minsal(v100)}\t{redondear_minsal(vpor)}")
        if micronutrientes:
            lineas.append("")
            lineas.append("Micronutrientes\tPor 100 g\tPor porción (% DDR)")
            for mn in micronutrientes:
                lineas.append(
                    f"{mn['nombre']} ({mn['unidad']})\t{redondear_minsal(mn['cantidad_100g'])}\t"
                    f"{redondear_minsal(mn['cantidad_porcion'])} ({mn['pct_ddr']:.1f}%)")

        if ficha is not None:
            lineas.append("")
            lineas.append(f"Ingredientes: {ficha.texto_ingredientes()}")
            for texto in (ficha.texto_contiene(), ficha.texto_colorantes(), ficha.texto_trazas()):
                if texto:
                    lineas.append(texto)

        return "\n".join(lineas)

    def _copiar_tabla_portapapeles(self, top, *datos_tabla):
        texto = self._tabla_nutricional_a_texto(*datos_tabla)
        top.clipboard_clear()
        top.clipboard_append(texto)
        messagebox.showinfo("Copiado", "Tabla copiada al portapapeles.")

    def _mostrar_toplevel_nutricional(self, titulo_ventana, nombre_producto,
                                      tabla_100g, tabla_porcion,
                                      porcion_g, merma_pct, factor, costo_kg,
                                      critico=False, critico_auto=False,
                                      humedad_final_pct=0.0,
                                      micronutrientes=None,
                                      descriptores=None,
                                      caducidad_info=None,
                                      ficha=None,
                                      tipo_alimento="adulto"):
        top = tk.Toplevel(self)
        top.title(titulo_ventana)
        top.geometry("740x900")
        top.config(bg=COLOR_BG)
        top.resizable(True, True)

        # Cabecera fija (no vive dentro del frame con scroll): el ← Volver
        # y el título quedan siempre visibles aunque se baje en la tabla.
        self._cabecera(
            nombre_producto, top.destroy,
            [("📋 Copiar tabla",
              lambda: self._copiar_tabla_portapapeles(
                  top, nombre_producto, tabla_100g, tabla_porcion, porcion_g,
                  merma_pct, factor, costo_kg, critico, humedad_final_pct,
                  micronutrientes, ficha),
              {"ancho": 16})],
            parent=top)

        # Todo el resto del contenido va dentro del frame con scroll: con la
        # lista de ingredientes y el desglose de requerimientos ya no cabe
        # en pantalla.
        outer, cuerpo, _ = self._crear_scroll_frame(top)
        outer.pack(fill="both", expand=True)

        # ── Información de proceso (humedad separada) ──
        info_proceso = (f"Humedad: {humedad_final_pct:.2f}%  |  "
                        f"Concentración: {merma_pct:.4f}%  |  Factor: ×{factor:.5f}")
        tk.Label(cuerpo, text=info_proceso, font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#555555").pack()

        crit_txt = "Sí" if critico else "No"
        if critico != critico_auto:
            crit_txt += f"  ⚠️ (auto-detección sugiere {'Sí' if critico_auto else 'No'})"
        info_negocio = f"Crítico: {crit_txt}  |  Costo final: ${costo_kg:,.2f} /kg"
        tk.Label(cuerpo, text=info_negocio, font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#555555").pack()

        # ── Validación normativa por tipo de alimento ──
        if tipo_alimento == "infantil":
            tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
            frame_inf = tk.Frame(cuerpo, bg=COLOR_BG)
            frame_inf.pack(fill="x", padx=15, pady=(0, 4))
            tk.Label(frame_inf,
                     text="🍼 Validación Normativa — Alimentos Infantiles (D.S. 977/1996, Título XXVIII):",
                     font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_ACENTO, wraplength=680,
                     justify="left").pack(anchor="w")
            for chk in validar_alimento_infantil(tabla_100g, ficha):
                color = COLOR_PELIGRO if chk["nivel"] == "alerta" else COLOR_EXITO
                icono = "⚠️" if chk["nivel"] == "alerta" else "✓"
                tk.Label(frame_inf, text=f"  {icono} {chk['mensaje']}", font=FONT_NORMAL,
                         bg=COLOR_BG, fg=color, wraplength=680,
                         justify="left").pack(anchor="w")
        elif tipo_alimento == "mascotas":
            tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
            tk.Label(cuerpo,
                     text="🐾 Validación normativa para alimentación animal: disponible en una versión futura.",
                     font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_ACENTO).pack(pady=(2, 4))

        # ── Caducidad en cascada (semanas) + desglose navegable ──
        if caducidad_info:
            self._construir_desglose_caducidad(cuerpo, caducidad_info["prod_id"])

        tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=8)

        # ── Tabla nutricional con redondeo Minsal ──
        frame_tree = tk.Frame(cuerpo, bg=COLOR_BG)
        frame_tree.pack(fill="both", expand=True, padx=15, pady=(0, 5))

        col_p = f"Por {porcion_g:.0f} g"
        tree = ttk.Treeview(frame_tree, columns=("nut", "c100", "cpor"),
                            show="headings")
        tree.heading("nut", text="Nutriente")
        tree.heading("c100", text="Por 100 g")
        tree.heading("cpor", text=col_p)
        tree.column("nut",  width=295)
        tree.column("c100", width=120, anchor="center")
        tree.column("cpor", width=120, anchor="center")

        tree.pack(fill="x", expand=True)

        for key in NUTRIENTES:
            label = ETIQUETAS_NUTRIENTES.get(key, key)
            v100 = tabla_100g.get(key, 0.0)
            vpor = tabla_porcion.get(key, 0.0)
            tree.insert("", "end", values=(
                label, redondear_minsal(v100), redondear_minsal(vpor)))

        # ── Micronutrientes filtrados ──
        if micronutrientes:
            tree.insert("", "end", values=("", "", ""))
            tree.insert("", "end", values=("── Micronutrientes ──", "", ""))
            for mn in micronutrientes:
                marcas = ""
                if mn.get("destacado"):
                    marcas += " ★"
                if mn.get("es_adicionado"):
                    marcas += " ⊕"
                label = f"    {mn['nombre']} ({mn['unidad']}){marcas}"
                tree.insert("", "end", values=(
                    label,
                    redondear_minsal(mn["cantidad_100g"]),
                    f"{redondear_minsal(mn['cantidad_porcion'])} ({mn['pct_ddr']:.1f}% DDR)"))

        tree.config(height=len(tree.get_children()))

        # ── Lista de ingredientes aplanada + alérgenos (RSA Art 107) ──
        if ficha is not None:
            self._construir_bloque_etiquetado(cuerpo, ficha, cfg=self._config_global())

        # ── Descriptores nutricionales (RSA Art 120) ──
        if descriptores:
            tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
            frame_desc = tk.Frame(cuerpo, bg=COLOR_BG)
            frame_desc.pack(fill="x", padx=15, pady=(0, 4))
            tk.Label(frame_desc, text="Descriptores Nutricionales (RSA Art 120):",
                     font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_ACENTO).pack(anchor="w")
            for desc in descriptores:
                color = "#1565C0" if "Excelente" in desc or "Fortificado" in desc else "#43A047"
                tk.Label(frame_desc, text=f"  ✓ {desc}",
                         font=FONT_NORMAL, bg=COLOR_BG, fg=color).pack(anchor="w")

        # ── Sección de sellos / destacadores ──
        tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
        frame_norm = tk.Frame(cuerpo, bg=COLOR_BG)
        frame_norm.pack(fill="x", padx=15, pady=(0, 4))

        tk.Label(frame_norm, text="Normativa:", font=FONT_NORMAL, bg=COLOR_BG).pack(side="left")
        normativas = listar_normativas()
        norm_var = tk.StringVar()
        combo_norm = ttk.Combobox(frame_norm, textvariable=norm_var,
                                  values=normativas, state="readonly",
                                  width=38, font=FONT_NORMAL)
        combo_norm.pack(side="left", padx=6)
        if normativas:
            combo_norm.current(0)

        frame_sellos = tk.Frame(cuerpo, bg=COLOR_BG)
        frame_sellos.pack(fill="both", expand=False, padx=15, pady=(0, 10))

        tree_sellos = ttk.Treeview(frame_sellos,
            columns=("cat", "nombre", "resultado"), show="headings", height=10)
        tree_sellos.heading("cat", text="Tipo")
        tree_sellos.heading("nombre", text="Indicador")
        tree_sellos.heading("resultado", text="Resultado")
        tree_sellos.column("cat", width=100, anchor="center")
        tree_sellos.column("nombre", width=250)
        tree_sellos.column("resultado", width=200, anchor="center")
        tree_sellos.pack(fill="x", expand=True)

        tree_sellos.tag_configure("sello_si", foreground="#C62828")
        tree_sellos.tag_configure("sello_no", foreground="#43A047")
        tree_sellos.tag_configure("dest_si", foreground="#1565C0")
        tree_sellos.tag_configure("dest_no", foreground="#9E9E9E")

        def _actualizar_sellos(*_args):
            for item in tree_sellos.get_children():
                tree_sellos.delete(item)
            nombre_norm = norm_var.get()
            if not nombre_norm:
                return
            sellos = calcular_sellos(nombre_norm, tabla_100g, tabla_porcion, critico)
            for s in sellos:
                resultado = s["resultado"] or "—"
                if s["categoria"] == "Sello":
                    tag = "sello_si" if "Con" in resultado else "sello_no"
                else:
                    tag = "dest_si" if resultado and resultado != "—" else "dest_no"
                tree_sellos.insert("", "end",
                    values=(s["categoria"], s["nombre"], resultado), tags=(tag,))

        combo_norm.bind("<<ComboboxSelected>>", _actualizar_sellos)
        if normativas:
            _actualizar_sellos()

    # ══════════════════════════════════════════════════════════════════════════
    # MENÚ PRINCIPAL
    # ══════════════════════════════════════════════════════════════════════════

    def mostrar_menu_principal(self):
        """
        Explorador en árbol — pantalla de inicio. Reemplaza el viejo menú de
        tres botones: Ingredientes, Productos (divididos en Vendibles / Uso
        Interno) y Normativas conviven como carpetas de un mismo árbol.
        """
        self.limpiar_pantalla()
        self._seleccion_actual: tuple[str, int | None] | None = None

        barra = tk.Frame(self.container, bg=COLOR_BG)
        barra.pack(fill="x", padx=12, pady=(12, 6))
        tk.Label(barra, text="🔍", bg=COLOR_BG, font=FONT_NORMAL).pack(side="left")
        self._e_buscar_arbol = tk.Entry(barra, font=FONT_NORMAL, relief="solid", bd=1)
        self._e_buscar_arbol.pack(side="left", fill="x", expand=True, padx=(4, 10))
        self._e_buscar_arbol.bind("<KeyRelease>", self._filtrar_arbol)

        self._boton(barra, "➕ Ingrediente", lambda: self.mostrar_formulario("crear_nuevo"),
                    color_bg=COLOR_ACENTO, color_fg="white", ancho=15).pack(side="left", padx=2)
        self._boton(barra, "➕ Producto", lambda: self.mostrar_formulario_producto("crear"),
                    color_bg=COLOR_ACENTO, color_fg="white", ancho=13).pack(side="left", padx=2)
        self._boton(barra, "🗑️ Eliminar", self._eliminar_seleccionado,
                    color_bg=COLOR_PELIGRO, color_fg="white", ancho=12).pack(side="left", padx=2)
        self._boton(barra, "📁 Categorías", self._abrir_gestor_categorias_desde_arbol,
                    ancho=14).pack(side="left", padx=2)
        self._boton(barra, "⚙️ Configuración Global", self.mostrar_configuracion_global,
                    ancho=22).pack(side="left", padx=2)

        self._separador(self.container)

        frame_tree = tk.Frame(self.container, bg=COLOR_BG)
        frame_tree.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self._tree_explorador = ttk.Treeview(frame_tree, show="tree", selectmode="browse")
        sb = ttk.Scrollbar(frame_tree, orient="vertical", command=self._tree_explorador.yview)
        self._tree_explorador.configure(yscrollcommand=sb.set)
        self._tree_explorador.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._tree_explorador.bind("<<TreeviewSelect>>", self._on_seleccion_arbol)
        self._tree_explorador.bind("<Double-1>", self._on_abrir_arbol)
        self._tree_explorador.bind("<Return>", self._on_abrir_arbol)
        self._tree_explorador.bind("<Delete>", lambda e: self._eliminar_seleccionado())

        self._poblar_arbol()

    def _poblar_arbol(self, filtro: str = ""):
        """
        Reconstruye el árbol completo. Con filtro, las carpetas que tengan
        coincidencias quedan expandidas automáticamente; sin filtro, el árbol
        arranca colapsado para no saturar la pantalla.
        """
        tree = self._tree_explorador
        tree.delete(*tree.get_children())
        # iid del árbol → (tipo, id). Las carpetas no se registran: el
        # default ("carpeta", None) de .get() ya las cubre.
        self._tree_nodos: dict[str, tuple[str, int | None]] = {}
        f = filtro.strip().lower()

        nodo_ing = tree.insert("", "end", text="📦 Ingredientes", open=bool(f))
        with Session(engine) as s:
            ings = [ing for ing in s.query(Ingrediente).order_by(Ingrediente.nombre).all()
                   if not f or f in ing.nombre.lower() or f in (ing.fabricante or "").lower()]
            for iid, ing in self._insertar_agrupado_por_categoria(
                    tree, nodo_ing, ings,
                    lambda i: f"{i.nombre} — {i.fabricante}", bool(f)):
                self._tree_nodos[iid] = ("ingrediente", ing.id)

        nodo_prod = tree.insert("", "end", text="🧪 Productos", open=bool(f))
        nodo_vend = tree.insert(nodo_prod, "end", text="✅ Productos Vendibles", open=bool(f))
        nodo_interno = tree.insert(nodo_prod, "end", text="🔧 Preparaciones / Uso Interno",
                                   open=bool(f))
        nodo_borradores = tree.insert(nodo_prod, "end", text="📝 Borradores", open=bool(f))
        with Session(engine) as s:
            productos = [p for p in self._productos_catalogo(s)
                        if not f or f in p.nombre.lower()]
            # Un borrador se agrupa aparte sin importar si ya marcó Vendible
            # o Uso Interno — esa clasificación recién cuenta cuando se
            # guarda en definitiva y sale de Borradores.
            borradores = [p for p in productos if p.es_borrador]
            vendibles = [p for p in productos if not p.es_borrador and p.es_vendible]
            internos = [p for p in productos if not p.es_borrador and not p.es_vendible]
            for iid, p in self._insertar_agrupado_por_categoria(
                    tree, nodo_vend, vendibles, lambda p: p.nombre, bool(f)):
                self._tree_nodos[iid] = ("producto", p.id)
            for iid, p in self._insertar_agrupado_por_categoria(
                    tree, nodo_interno, internos, lambda p: p.nombre, bool(f)):
                self._tree_nodos[iid] = ("producto", p.id)
            for iid, p in self._insertar_agrupado_por_categoria(
                    tree, nodo_borradores, borradores, lambda p: p.nombre, bool(f)):
                self._tree_nodos[iid] = ("producto", p.id)

        nodo_norm = tree.insert("", "end", text="📋 Normativas")
        self._tree_nodos[nodo_norm] = ("normativas", None)

    def _filtrar_arbol(self, event=None):
        self._poblar_arbol(self._e_buscar_arbol.get())

    def _abrir_gestor_categorias_desde_arbol(self):
        self.mostrar_gestor_categorias()
        self._poblar_arbol(self._e_buscar_arbol.get())

    def _on_seleccion_arbol(self, event=None):
        """Solo guarda qué quedó seleccionado — el botón Eliminar lo usa."""
        sel = self._tree_explorador.selection()
        self._seleccion_actual = (self._tree_nodos.get(sel[0], ("carpeta", None))
                                  if sel else None)

    def _on_abrir_arbol(self, event=None):
        """Doble clic / Enter sobre un ítem: abre su vista de detalle."""
        sel = self._tree_explorador.selection()
        if not sel:
            return
        kind, id_ = self._tree_nodos.get(sel[0], ("carpeta", None))
        if kind == "ingrediente":
            self.mostrar_detalle_ingrediente(id_)
        elif kind == "producto":
            self.mostrar_detalle_producto(id_)
        elif kind == "normativas":
            self.mostrar_vista_normativas_vacia()

    def _eliminar_seleccionado(self):
        """
        Botón global de la barra superior y tecla Supr sobre el árbol:
        borra lo que esté seleccionado. Un Ingrediente usado en alguna
        receta (Producto o Borrador) no se puede eliminar — se bloquea con
        aviso en vez de dejar referencias rotas (la FK es RESTRICT, pero
        SQLite no la aplica en este motor sin PRAGMA foreign_keys).
        """
        sel = self._seleccion_actual
        if not sel or sel[0] not in ("ingrediente", "producto"):
            messagebox.showinfo("Eliminar",
                                "Selecciona un Ingrediente o Producto en el árbol primero.")
            return
        kind, id_ = sel
        etiqueta = "Ingrediente" if kind == "ingrediente" else "Producto"
        if kind == "ingrediente":
            with Session(engine) as s:
                usos = (s.query(Producto.nombre)
                       .join(RecetaIngrediente, RecetaIngrediente.producto_id == Producto.id)
                       .filter(RecetaIngrediente.ingrediente_id == id_)
                       .distinct().all())
            if usos:
                nombres = ", ".join(sorted(n for (n,) in usos))
                messagebox.showwarning(
                    "No se puede eliminar",
                    f"Este ingrediente está en uso en: {nombres}.\n\n"
                    "Quítalo de esas recetas antes de eliminarlo.")
                return
        modelo = Ingrediente if kind == "ingrediente" else Producto
        with Session(engine) as s:
            obj_actual = s.get(modelo, id_)
            if obj_actual is None:
                return
            nombre_actual = obj_actual.nombre
        if not messagebox.askyesno("Confirmar eliminación",
                                   f"¿Está seguro de eliminar permanentemente el {etiqueta.lower()} "
                                   f"'{nombre_actual}'?\n\nEsta acción es irreversible."):
            return
        try:
            with Session(engine) as s:
                obj = s.get(modelo, id_)
                if obj:
                    s.delete(obj)
                    s.commit()
            messagebox.showinfo("✅ Eliminado", f"{etiqueta} eliminado correctamente.")
            self._seleccion_actual = None
            self._poblar_arbol(self._e_buscar_arbol.get())
        except Exception as exc:
            messagebox.showerror("Error inesperado", str(exc))

    # ══════════════════════════════════════════════════════════════════════════
    # VISTAS DE DETALLE (solo lectura, con accesos a Editar / Tabla Nutricional)
    # ══════════════════════════════════════════════════════════════════════════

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

    def mostrar_detalle_producto(self, prod_id, volver_a=None):
        """
        `volver_a`: a dónde vuelve el botón "← Volver" — por defecto el
        explorador, pero quien abre esta ficha desde un menú contextual (ej.
        clic derecho sobre un componente mientras se edita una receta) puede
        pasar un callback que reabra esa pantalla exacta en vez de perderla.
        """
        volver = volver_a or self.mostrar_menu_principal
        self.limpiar_pantalla()
        with Session(engine) as s:
            p = s.get(Producto, prod_id, options=self._selectinload_completo())
            if p is None:
                messagebox.showerror("Error", "Producto no encontrado.")
                volver()
                return

            self._cabecera(
                p.nombre, volver,
                [("📊 Ver Tabla Nutricional", lambda: self._ver_tabla_prod(p.id),
                  {"color_bg": COLOR_ACENTO, "color_fg": "white", "ancho": 22}),
                 ("✏️ Editar Producto", lambda: self.mostrar_formulario_producto("editar", p.id),
                  {"ancho": 16})])

            fila_badges = tk.Frame(self.container, bg=COLOR_BG)
            fila_badges.pack(anchor="w", padx=15)
            badge_txt = ("✅ Vendible (Producto Terminado)" if p.es_vendible
                        else "🔧 Uso Interno / Preparación")
            tk.Label(fila_badges, text=badge_txt, font=FONT_BOLD, bg=COLOR_BG,
                    fg="#43A047" if p.es_vendible else "#EF6C00").pack(side="left")
            tk.Label(fila_badges,
                    text=f"  📁 {p.categoria.nombre if p.categoria else 'Sin categoría'}",
                    font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_ACENTO).pack(side="left")
            if p.descripcion:
                tk.Label(self.container, text=p.descripcion, font=FONT_PEQUEÑA, bg=COLOR_BG,
                        fg="#757575", wraplength=640,
                        justify="left").pack(anchor="w", padx=15, pady=(2, 0))
            self._construir_selector_version(
                self.container, s, p, lambda nid: self.mostrar_detalle_producto(nid))

            self._separador(self.container)
            outer, cuerpo, _ = self._crear_scroll_frame(self.container)
            outer.pack(fill="both", expand=True, padx=10)

            lf = tk.LabelFrame(cuerpo, text=" Información General ", bg=COLOR_BG,
                               font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf.pack(fill="x", padx=5, pady=5)
            unidad = self._config_global()["unidad_vida_util"]
            vida_util = p.vida_util_dias_efectiva()
            info = [
                ("Tipo de alimento",   TIPOS_ALIMENTO.get(p.tipo_alimento, p.tipo_alimento)),
                ("Crítico",            "Sí" if p.critico else "No"),
                ("Humedad final",      f"{p.humedad_final * 100:.2f}%"),
                ("Porción",            f"{p.porcion_g:g} g"),
                ("Gramaje empaque",    f"{p.gramaje_g:g} g"),
                ("Vida útil efectiva",
                 f"{self._dias_a_texto(vida_util, unidad)} {UNIDAD_ETIQUETA.get(unidad, 'Días').lower()}"
                 if vida_util is not None else "—"),
            ]
            for etiqueta, valor in info:
                fila = tk.Frame(lf, bg=COLOR_BG)
                fila.pack(fill="x", padx=8, pady=2)
                tk.Label(fila, text=f"{etiqueta}:", font=FONT_NORMAL, bg=COLOR_BG,
                        width=20, anchor="w").pack(side="left")
                tk.Label(fila, text=valor, font=FONT_NORMAL, bg=COLOR_BG,
                        anchor="w").pack(side="left")

            lf2 = tk.LabelFrame(cuerpo, text=" Receta Directa (un nivel) ", bg=COLOR_BG,
                               font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf2.pack(fill="x", padx=5, pady=5)
            comps = ([{"tipo": "ingrediente", "id": r.ingrediente_id,
                       "nombre": r.ingrediente.nombre, "pct": r.proporcion * 100.0}
                      for r in p.receta_ingredientes]
                     + [{"tipo": "producto", "id": c.hijo_id,
                         "nombre": c.hijo.nombre, "pct": c.proporcion * 100.0}
                        for c in p.receta_productos])
            orden_r = sorted(range(len(comps)), key=lambda i: -comps[i]["pct"])
            tree_r = ttk.Treeview(lf2, columns=("tipo", "nombre", "pct"), show="headings",
                                  height=max(len(comps), 1))
            tree_r.heading("tipo", text="Tipo")
            tree_r.heading("nombre", text="Componente")
            tree_r.heading("pct", text="%")
            tree_r.column("tipo", width=100, anchor="center")
            tree_r.column("nombre", width=330)
            tree_r.column("pct", width=90, anchor="center")
            tree_r.pack(fill="x", padx=8, pady=8)
            if not comps:
                tree_r.insert("", "end", values=("—", "Sin componentes", ""))
            for i in orden_r:
                c = comps[i]
                tipo_label = "Ingrediente" if c["tipo"] == "ingrediente" else "Producto"
                tree_r.insert("", "end", iid=f"r{i}",
                             values=(tipo_label, c["nombre"], f"{c['pct']:.3f}"))

            def _preparar_volver_detalle():
                return lambda: self.mostrar_detalle_producto(prod_id, volver_a=volver_a)

            def _permutar_factory_detalle(tipo, comp_id, ruta):
                ruta_real = ruta or (f"{tipo}:{comp_id}",)
                return lambda: self._detalle_permutar_componente(prod_id, ruta_real)

            self._bind_menu_contextual_treeview(
                tree_r, lambda iid: (comps[int(iid[1:])]["tipo"], comps[int(iid[1:])]["id"])
                       if iid.startswith("r") else None,
                preparar_volver=_preparar_volver_detalle,
                permutar_factory=_permutar_factory_detalle)

            lf_m = tk.LabelFrame(cuerpo, text=" Aporte Nutricional por Componente ",
                                 bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
            lf_m.pack(fill="x", padx=5, pady=5)
            humedad_final_p = p.humedad_final
            # Drill-down: qué columnas-Producto están expandidas en ESTA vista,
            # solo mientras dure (se reconstruye si se vuelve a abrir el detalle).
            expandidos_detalle: set[tuple[str, ...]] = set()

            def _redibujar_matriz_detalle():
                with Session(engine) as s2:
                    try:
                        m = construir_arbol_matriz(s2, comps, humedad_final_p, expandidos_detalle)
                        matriz_w.actualizar(m)
                    except Exception as exc:
                        matriz_w.mostrar_mensaje(f"No se pudo calcular la matriz: {exc}")

            def _toggle_matriz_detalle(ruta):
                if ruta in expandidos_detalle:
                    descendientes = {r for r in expandidos_detalle if r[:len(ruta)] == ruta}
                    expandidos_detalle.difference_update(descendientes)
                else:
                    expandidos_detalle.add(ruta)
                _redibujar_matriz_detalle()

            matriz_w = MatrizNutricional(
                lf_m, on_toggle=_toggle_matriz_detalle,
                on_menu_contextual=lambda ruta, event: self._menu_contextual_desde_ruta(
                    ruta, event, preparar_volver=_preparar_volver_detalle,
                    permutar_factory=_permutar_factory_detalle),
                on_menu_contextual_celda=lambda ruta, clave, total, pct, nombre, event:
                    self._menu_contextual_desde_celda(
                        ruta, clave, total, pct, nombre, event,
                        preparar_volver=_preparar_volver_detalle,
                        permutar_factory=_permutar_factory_detalle,
                        accion_solver=lambda r, c, t, p, n, e: self._detalle_solver_desde_celda(
                            prod_id, r, c, t, p, n, comps, humedad_final_p,
                            expandidos_detalle, e)))
            matriz_w.pack(fill="x", padx=8, pady=8)
            _redibujar_matriz_detalle()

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
        tk.Label(row_crit, text="(ingrediente aporta azúcar/sodio/grasa añadida)",
                 font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575").pack(side="left", padx=8)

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

    TIPOS_DOCUMENTO = ["Ficha Técnica", "Info. Nutricional", "Análisis Lab"]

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

    # ══════════════════════════════════════════════════════════════════════════
    # PRODUCTOS (nodo único del BOM: receta de ingredientes y/o productos)
    #
    # Sin menú propio: se crean/editan/eliminan/visualizan desde el árbol
    # explorador (mostrar_menu_principal) y sus vistas de detalle.
    # ══════════════════════════════════════════════════════════════════════════

    # ── Formulario crear/editar Producto (unificado) ──────────────────────────

    def mostrar_formulario_producto(self, modo, prod_id=None):
        self.limpiar_pantalla()
        # Receta unificada: cada fila lleva su propio tipo, así que una sola
        # lista reemplaza lo que antes eran dos (_prod_receta_ing/_prod).
        self._prod_receta: list[dict] = []
        self._prod_costos: list[dict] = []
        # Recetas de sub-productos expandidos en la matriz, editables en
        # memoria (id del sub-producto -> su propia lista de componentes).
        # Se siembra desde la BD la primera vez que se expande cada uno.
        self._prod_recetas_anidadas: dict[int, list[dict]] = {}
        # Cuáles de esas recetas anidadas se tocaron de verdad (no solo se
        # exploraron) — solo esas se re-guardan y disparan el aviso de
        # "receta compartida" al presionar Guardar.
        self._prod_recetas_anidadas_editadas: set[int] = set()
        # Historial Deshacer/Rehacer de la receta (composición, recetas
        # anidadas y expansión/colapso de columnas) — en memoria, se pierde
        # al salir del formulario, igual que el resto del borrador.
        self._prod_undo_stack: list[dict] = []
        self._prod_redo_stack: list[dict] = []
        self._critico_var = tk.BooleanVar(value=False)
        self._vendible_var = tk.BooleanVar(value=True)
        self._tipo_alimento_var = tk.StringVar(value="adulto")
        self._tipo_alimento_anterior = "adulto"
        self.mapa_categorias: dict[str, int | None] = {}
        self._prod_categoria_var = tk.StringVar(value=SIN_CATEGORIA)
        self._unidad_vida_util = self._config_global()["unidad_vida_util"]
        # Para que "Permutar componente" sepa si la raíz ya existe en la
        # base (editar) o todavía no (crear, sin id — no puede haber ciclo
        # contra algo que no existe aún).
        self._prod_id_actual = prod_id

        titulo = "Nuevo Producto" if modo == 'crear' else "Editar Producto"

        # Al crear vuelve al explorador; al editar vuelve al detalle de este
        # producto, no al listado — es el patrón de edición in-place.
        volver = (self.mostrar_menu_principal if modo == 'crear'
                 else lambda: self.mostrar_detalle_producto(prod_id))
        acciones = [("💾  Guardar Producto", lambda: self._guardar_producto(modo, prod_id),
                    {"color_bg": COLOR_EXITO, "color_fg": "white", "ancho": 22}),
                   ("📝 Guardar borrador", lambda: self._prod_guardar_borrador(modo, prod_id),
                    {"ancho": 18})]
        if modo == 'editar':
            acciones.append(
                ("🔀 Guardar como nueva versión",
                 lambda: self._prod_guardar_como_nueva_version(prod_id),
                 {"color_bg": COLOR_ACENTO, "color_fg": "white", "ancho": 26}))
        self._cabecera(titulo, volver, acciones)
        if modo == 'editar':
            with Session(engine) as s:
                p_actual = s.get(Producto, prod_id)
                self._construir_selector_version(
                    self.container, s, p_actual,
                    lambda nid: self.mostrar_formulario_producto("editar", nid))

        fila_hist = tk.Frame(self.container, bg=COLOR_BG)
        fila_hist.pack(fill="x", padx=15, pady=(0, 4))
        self._prod_btn_deshacer = self._boton(
            fila_hist, "↶ Deshacer (Ctrl+Z)", self._prod_deshacer, ancho=20)
        self._prod_btn_deshacer.pack(side="left")
        self._prod_btn_rehacer = self._boton(
            fila_hist, "↷ Rehacer (Ctrl+Y)", self._prod_rehacer, ancho=20)
        self._prod_btn_rehacer.pack(side="left", padx=(6, 0))
        self._prod_refrescar_botones_historial()
        for tecla in ("<Control-z>", "<Control-Z>", "<Command-z>"):
            self.bind(tecla, self._prod_atajo_deshacer)
        for tecla in ("<Control-y>", "<Control-Y>", "<Control-Shift-Z>", "<Command-Shift-Z>"):
            self.bind(tecla, self._prod_atajo_rehacer)

        self._separador(self.container)

        outer, frame_form, _ = self._crear_scroll_frame(self.container)
        outer.pack(fill="both", expand=True, padx=10)

        # ── Sección 1: Datos generales ──
        lf1 = tk.LabelFrame(frame_form, text=" Datos Generales ",
                            bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf1.pack(fill="x", padx=5, pady=5)

        self._prod_entries: dict[str, tk.Entry] = {}
        campos = [
            ("nombre",        "Nombre:"),
            ("descripcion",   "Descripción (opcional):"),
            ("humedad_final", "Humedad final (%, ej: 3.0):"),
        ]
        campos.extend([
            ("porcion_g",     "Porción (g, ej: 25):"),
            ("gramaje_g",     "Gramaje empaque (g, ej: 200):"),
        ])
        campos.append((
            "vida_util_dias_override",
            self._etiqueta_vida_util(self._unidad_vida_util, manual=True) + ":"))
        # Las trazas de contaminación cruzada ya no se declaran por producto
        # individual — dependen de las líneas compartidas de la planta
        # completa. Se configuran una sola vez en Configuración Global.

        defaults = {"porcion_g": "25", "gramaje_g": "200"}
        for key, label in campos:
            row = tk.Frame(lf1, bg=COLOR_BG)
            row.pack(fill="x", padx=8, pady=3)
            tk.Label(row, text=label, font=FONT_NORMAL, bg=COLOR_BG,
                     width=28, anchor="w").pack(side="left")
            e = tk.Entry(row, font=FONT_NORMAL, relief="solid", bd=1)
            if key in defaults:
                e.insert(0, defaults[key])
            e.pack(side="right", expand=True, fill="x")
            self._prod_entries[key] = e

        # Checkbox Crítico con auto-detección
        row_crit = tk.Frame(lf1, bg=COLOR_BG)
        row_crit.pack(fill="x", padx=8, pady=3)
        tk.Checkbutton(row_crit, text="  Crítico",
                       variable=self._critico_var,
                       font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_TEXTO,
                       selectcolor="#FFFFFF", activebackground=COLOR_BG).pack(side="left")
        self._lbl_critico_auto = tk.Label(row_crit, text="(aplica sellos de advertencia)",
                 font=FONT_PEQUEÑA, bg=COLOR_BG, fg="#757575")
        self._lbl_critico_auto.pack(side="left", padx=8)

        # Checkbox de clasificación comercial — no afecta la receta: un
        # Producto vendible puede seguir siendo componente de otro.
        row_vend = tk.Frame(lf1, bg=COLOR_BG)
        row_vend.pack(fill="x", padx=8, pady=3)
        tk.Checkbutton(row_vend, text="  Producto apto para venta (Producto Terminado)",
                       variable=self._vendible_var,
                       font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_TEXTO,
                       selectcolor="#FFFFFF", activebackground=COLOR_BG).pack(side="left")

        # Tipo de alimento — habilita las validaciones normativas infantiles
        # en la Tabla Nutricional (D.S. 977/1996, Título XXVIII).
        row_tipo = tk.Frame(lf1, bg=COLOR_BG)
        row_tipo.pack(fill="x", padx=8, pady=3)
        tk.Label(row_tipo, text="Tipo de alimento:", font=FONT_NORMAL, bg=COLOR_BG,
                 width=28, anchor="w").pack(side="left")
        for valor, etiqueta in TIPOS_ALIMENTO.items():
            tk.Radiobutton(row_tipo, text=etiqueta, variable=self._tipo_alimento_var,
                           value=valor, font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_TEXTO,
                           selectcolor="#FFFFFF", activebackground=COLOR_BG,
                           command=self._prod_tipo_alimento_cambiado
                           ).pack(side="left", padx=(0, 10))

        row_cat = tk.Frame(lf1, bg=COLOR_BG)
        row_cat.pack(fill="x", padx=8, pady=3)
        tk.Label(row_cat, text="Categoría:", font=FONT_NORMAL, bg=COLOR_BG,
                 width=28, anchor="w").pack(side="left")
        self.mapa_categorias = self._mapa_categorias()
        self._prod_combo_categoria = ttk.Combobox(
            row_cat, textvariable=self._prod_categoria_var, values=list(self.mapa_categorias),
            state="readonly", font=FONT_NORMAL, width=28)
        self._prod_combo_categoria.pack(side="left", padx=(0, 4))
        self._boton(row_cat, "+", lambda: self._refrescar_combo_categoria(
                    self._prod_combo_categoria, self._prod_categoria_var, self.mapa_categorias),
                   ancho=3).pack(side="left")

        # ── Sección 2: Receta unificada (Ingredientes y/o Productos) ──
        self._prod_opciones = self._opciones_componentes(
            excluir_prod_id=prod_id if modo == 'editar' else None)

        lf2 = tk.LabelFrame(frame_form, text=" Receta (Ingredientes y/o Productos, % en peso) ",
                            bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf2.pack(fill="x", padx=5, pady=5)

        fa = tk.Frame(lf2, bg=COLOR_BG)
        fa.pack(fill="x", padx=8, pady=(8, 4))
        tk.Label(fa, text="Componente:", font=FONT_PEQUEÑA, bg=COLOR_BG).pack(side="left")
        self._prod_combo_comp = self._combobox_buscable(
            fa, sorted(self._prod_opciones, key=str.lower), self._prod_comp_seleccionado)
        self._prod_combo_comp.pack(side="left", padx=4)
        tk.Label(fa, text="%:", font=FONT_PEQUEÑA, bg=COLOR_BG).pack(side="left")
        self._prod_e_pct = tk.Entry(fa, font=FONT_NORMAL, width=8, relief="solid", bd=1)
        self._prod_e_pct.pack(side="left", padx=4)
        self._prod_e_pct.bind("<Return>", self._prod_agregar_comp_evento)
        self._prod_e_pct.bind("<KP_Enter>", self._prod_agregar_comp_evento)
        self._boton(fa, "➕", self._prod_agregar_comp,
                    color_bg=COLOR_ACENTO, color_fg="white", ancho=4).pack(side="left")
        self._boton(fa, "+ Nuevo ingrediente",
                    lambda: self._prod_nuevo_ingrediente_rapido(modo, prod_id),
                    ancho=18).pack(side="left", padx=(8, 0))

        ft = tk.Frame(lf2, bg=COLOR_BG)
        ft.pack(fill="x", padx=8, pady=2)
        self._prod_tree_receta = ttk.Treeview(ft,
            columns=("origen", "componente", "pct"), show="headings", height=7)
        self._prod_tree_receta.heading("origen", text="Origen")
        self._prod_tree_receta.heading("componente", text="Componente")
        self._prod_tree_receta.heading("pct", text="%")
        self._prod_tree_receta.column("origen", width=100, anchor="center")
        self._prod_tree_receta.column("componente", width=340)
        self._prod_tree_receta.column("pct", width=80, anchor="center")
        self._prod_tree_receta.tag_configure("ingrediente", foreground="#1B5E20")
        self._prod_tree_receta.tag_configure("producto", foreground="#0D47A1")
        sb_r = ttk.Scrollbar(ft, orient="vertical", command=self._prod_tree_receta.yview)
        self._prod_tree_receta.configure(yscrollcommand=sb_r.set)
        self._prod_tree_receta.pack(side="left", fill="x", expand=True)
        sb_r.pack(side="right", fill="y")
        self._bind_menu_contextual_treeview(
            self._prod_tree_receta,
            lambda iid: (self._prod_receta[int(iid)]["tipo"], self._prod_receta[int(iid)]["id"]),
            preparar_volver=lambda: self._prod_preparar_volver_editor(modo, prod_id),
            permutar_factory=lambda tipo, comp_id, ruta: lambda: self._prod_permutar_componente(
                ruta or (f"{tipo}:{comp_id}",)))
        self._prod_tree_receta.bind("<Delete>", self._prod_quitar_comp_evento)

        fc = tk.Frame(lf2, bg=COLOR_BG)
        fc.pack(fill="x", padx=8, pady=(2, 8))
        self._prod_lbl_total = tk.Label(fc, text="Total: 0.00%",
                                        font=FONT_NORMAL, bg=COLOR_BG, fg=COLOR_PELIGRO)
        self._prod_lbl_total.pack(side="left")
        self._boton(fc, "🗑️ Quitar fila", self._prod_quitar_comp,
                    color_bg=COLOR_PELIGRO, color_fg="white", ancho=14).pack(side="right")

        # ── Sección 2b: Matriz de aporte nutricional (tiempo real, con drill-down) ──
        lf_m = tk.LabelFrame(frame_form, text=" Aporte Nutricional por Componente ",
                             bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf_m.pack(fill="x", padx=5, pady=5)
        # Qué columnas-Producto están expandidas y cuáles quedaron excluidas
        # del rebalanceo automático; sobrevive mientras se edita esta receta
        # (se reinicia si se vuelve a abrir el formulario).
        self._prod_matriz_expandidos: set[tuple[str, ...]] = set()
        self._prod_matriz_bloqueados: set[tuple[str, ...]] = set()
        self._prod_matriz_ultimo: dict | None = None
        self._prod_matriz_filas: dict[str, str] = {}
        self._prod_matriz = MatrizNutricional(
            lf_m, on_toggle=self._prod_toggle_matriz,
            on_editar_pct=self._prod_editar_pct_matriz,
            on_toggle_bloqueo=self._prod_toggle_bloqueo_matriz,
            on_menu_contextual=lambda ruta, event: self._menu_contextual_desde_ruta(
                ruta, event,
                preparar_volver=lambda: self._prod_preparar_volver_editor(modo, prod_id),
                permutar_factory=lambda tipo, comp_id, r: lambda: self._prod_permutar_componente(r)),
            on_menu_contextual_celda=lambda ruta, clave, total, pct, nombre, event:
                self._menu_contextual_desde_celda(
                    ruta, clave, total, pct, nombre, event,
                    preparar_volver=lambda: self._prod_preparar_volver_editor(modo, prod_id),
                    permutar_factory=lambda tipo, comp_id, r: lambda: self._prod_permutar_componente(r),
                    accion_solver=self._prod_solver_desde_celda))
        self._prod_matriz.pack(fill="x", padx=8, pady=8)
        # La humedad final entra en el cálculo de la merma: refrescar al tipear.
        self._prod_entries["humedad_final"].bind(
            "<KeyRelease>", lambda e: self._prod_actualizar_matriz())

        # ── Sección 2c: Buscar Objetivo (Goal Seek de una variable) ──
        lf_gs = tk.LabelFrame(frame_form, text="Buscar Objetivo (Solver) ",
                              bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf_gs.pack(fill="x", padx=5, pady=5)
        AyudaContextual(
            lf_gs, self,
            "Calcula el % exacto que necesita UN componente visible de la "
            "matriz para que un nutriente alcance un valor dado, rebalanceando "
            "el resto de su mismo grupo (usa el 🔒 de la matriz para excluir otros).",
            wraplength=680).pack(anchor="w", padx=8, pady=(6, 4))

        fila_gs1 = tk.Frame(lf_gs, bg=COLOR_BG)
        fila_gs1.pack(fill="x", padx=8, pady=2)
        tk.Label(fila_gs1, text="Nutriente objetivo:", font=FONT_PEQUEÑA, bg=COLOR_BG,
                width=18, anchor="w").pack(side="left")
        self._prod_gs_combo_nutriente = ttk.Combobox(fila_gs1, state="readonly",
                                                      width=26, font=FONT_NORMAL)
        self._prod_gs_combo_nutriente.pack(side="left", padx=4)
        tk.Label(fila_gs1, text="Valor deseado (/100g):", font=FONT_PEQUEÑA,
                bg=COLOR_BG).pack(side="left", padx=(12, 4))
        self._prod_gs_e_valor = tk.Entry(fila_gs1, font=FONT_NORMAL, width=10,
                                         relief="solid", bd=1)
        self._prod_gs_e_valor.pack(side="left")

        fila_gs2 = tk.Frame(lf_gs, bg=COLOR_BG)
        fila_gs2.pack(fill="x", padx=8, pady=2)
        tk.Label(fila_gs2, text="Componente variable:", font=FONT_PEQUEÑA, bg=COLOR_BG,
                width=18, anchor="w").pack(side="left")
        self._prod_gs_combo_variable = ttk.Combobox(fila_gs2, state="readonly",
                                                     width=26, font=FONT_NORMAL)
        self._prod_gs_combo_variable.pack(side="left", padx=4)
        self._boton(fila_gs2, "Calcular", self._prod_calcular_objetivo,
                    color_bg=COLOR_ACENTO, color_fg="white", ancho=13).pack(side="left", padx=(12, 4))
        self._prod_gs_btn_aplicar = self._boton(
            fila_gs2, "✓ Aplicar", self._prod_aplicar_objetivo,
            color_bg=COLOR_EXITO, color_fg="white", ancho=11)
        self._prod_gs_btn_aplicar.pack(side="left", padx=4)
        self._prod_gs_btn_aplicar.config(state="disabled")

        self._prod_gs_lbl_resultado = tk.Label(lf_gs, text="", font=FONT_NORMAL, bg=COLOR_BG,
                                               wraplength=680, justify="left")
        self._prod_gs_lbl_resultado.pack(anchor="w", padx=8, pady=(2, 8))
        # {"ruta", "pct_local", "factor_herencia"} del último cálculo factible,
        # a la espera de que se confirme con "Aplicar".
        self._prod_gs_pendiente: dict | None = None

        # ── Sección 3: Cascada de costos ──
        lf3 = tk.LabelFrame(frame_form, text=" Costos Operativos (cascada secuencial) ",
                            bg=COLOR_BG, font=FONT_NORMAL, fg=COLOR_TEXTO)
        lf3.pack(fill="x", padx=5, pady=5)

        fa3 = tk.Frame(lf3, bg=COLOR_BG)
        fa3.pack(fill="x", padx=8, pady=(8, 4))
        tk.Label(fa3, text="Nombre:", font=FONT_PEQUEÑA, bg=COLOR_BG).pack(side="left")
        self._prod_e_cnombre = tk.Entry(fa3, font=FONT_NORMAL, width=14, relief="solid", bd=1)
        self._prod_e_cnombre.pack(side="left", padx=3)
        tk.Label(fa3, text="Tipo:", font=FONT_PEQUEÑA, bg=COLOR_BG).pack(side="left")
        self._prod_cb_ctipo = ttk.Combobox(fa3, values=["porcentual", "fijo"],
                                            state="readonly", width=10, font=FONT_NORMAL)
        self._prod_cb_ctipo.set("porcentual")
        self._prod_cb_ctipo.pack(side="left", padx=3)
        tk.Label(fa3, text="Valor:", font=FONT_PEQUEÑA, bg=COLOR_BG).pack(side="left")
        self._prod_e_cvalor = tk.Entry(fa3, font=FONT_NORMAL, width=8, relief="solid", bd=1)
        self._prod_e_cvalor.pack(side="left", padx=3)
        tk.Label(fa3, text="(% o $/kg)", font=FONT_PEQUEÑA, bg=COLOR_BG,
                 fg="#757575").pack(side="left", padx=2)
        self._boton(fa3, "➕", self._prod_agregar_costo,
                    color_bg=COLOR_ACENTO, color_fg="white", ancho=4).pack(side="left", padx=4)

        ft3 = tk.Frame(lf3, bg=COLOR_BG)
        ft3.pack(fill="x", padx=8, pady=2)
        self._prod_tree_costos = ttk.Treeview(ft3,
            columns=("orden", "nombre", "tipo", "valor"), show="headings", height=4)
        self._prod_tree_costos.heading("orden", text="#")
        self._prod_tree_costos.heading("nombre", text="Proceso")
        self._prod_tree_costos.heading("tipo", text="Tipo")
        self._prod_tree_costos.heading("valor", text="Valor")
        self._prod_tree_costos.column("orden", width=30, anchor="center")
        self._prod_tree_costos.column("nombre", width=200)
        self._prod_tree_costos.column("tipo", width=100, anchor="center")
        self._prod_tree_costos.column("valor", width=100, anchor="center")
        sb_c = ttk.Scrollbar(ft3, orient="vertical", command=self._prod_tree_costos.yview)
        self._prod_tree_costos.configure(yscrollcommand=sb_c.set)
        self._prod_tree_costos.pack(side="left", fill="x", expand=True)
        sb_c.pack(side="right", fill="y")

        fc3 = tk.Frame(lf3, bg=COLOR_BG)
        fc3.pack(fill="x", padx=8, pady=(2, 8))
        self._boton(fc3, "🗑️ Quitar paso", self._prod_quitar_costo,
                    color_bg=COLOR_PELIGRO, color_fg="white", ancho=14).pack(side="right")

        if modo == 'editar' and prod_id:
            self._prod_cargar_existente(prod_id)

    # ── Helpers del formulario Producto ────────────────────────────────────────

    def _prod_actualizar_total(self):
        total_ing = sum(f["pct"] for f in self._prod_receta if f["tipo"] == "ingrediente")
        total_prod = sum(f["pct"] for f in self._prod_receta if f["tipo"] == "producto")
        total = total_ing + total_prod
        ok = abs(total - 100.0) < 0.01
        self._prod_lbl_total.config(
            text=f"Total: {total:.4f}% (Ing: {total_ing:.2f}% + Prod: {total_prod:.2f}%)  "
                 f"{'✅' if ok else '⚠️ debe ser 100.00%'}",
            fg=COLOR_EXITO if ok else COLOR_PELIGRO)

        # Auto-detección de crítico
        hay_critico = False
        for fila in self._prod_receta:
            with Session(engine) as s:
                if fila["tipo"] == "ingrediente":
                    ing = s.get(Ingrediente, fila["id"])
                    hay_critico = bool(ing and ing.critico)
                else:
                    p = s.get(Producto, fila["id"], options=self._selectinload_completo())
                    hay_critico = bool(p and p.critico_calculado())
            if hay_critico:
                break
        if hay_critico and not self._critico_var.get():
            self._lbl_critico_auto.config(
                text="⚠️ Auto-detección: ingrediente crítico encontrado",
                fg=COLOR_WARN)
        elif not hay_critico and self._critico_var.get():
            self._lbl_critico_auto.config(
                text="ℹ️ Ningún ingrediente crítico detectado (forzado manual)",
                fg="#757575")
        else:
            self._lbl_critico_auto.config(
                text="(aplica sellos de advertencia)", fg="#757575")

    def _prod_refrescar_tree_receta(self):
        for item in self._prod_tree_receta.get_children():
            self._prod_tree_receta.delete(item)
        for i, fila in enumerate(self._prod_receta):
            badge = self.BADGE_ING if fila["tipo"] == "ingrediente" else self.BADGE_PROD
            self._prod_tree_receta.insert(
                "", "end", iid=str(i), tags=(fila["tipo"],),
                values=(badge, fila["nombre"], f"{fila['pct']:.4f}"))
        self._prod_actualizar_total()
        self._prod_actualizar_matriz()

    # ── Historial Deshacer/Rehacer de la receta ─────────────────────────────

    def _prod_capturar_historial(self) -> dict:
        """Fotografía de la composición actual (receta raíz + recetas de
        sub-productos anidados editadas en memoria + qué columnas están
        expandidas/bloqueadas en la matriz) — lo que hay que restaurar para
        volver a este punto exacto."""
        return {
            "receta": [dict(f) for f in self._prod_receta],
            "recetas_anidadas": {k: [dict(f) for f in v]
                                 for k, v in self._prod_recetas_anidadas.items()},
            "expandidos": set(self._prod_matriz_expandidos),
            "bloqueados": set(self._prod_matriz_bloqueados),
        }

    def _prod_restaurar_historial(self, snap: dict):
        self._prod_receta = snap["receta"]
        self._prod_recetas_anidadas = snap["recetas_anidadas"]
        self._prod_matriz_expandidos = snap["expandidos"]
        self._prod_matriz_bloqueados = snap["bloqueados"]
        self._prod_refrescar_tree_receta()   # también recalcula total + matriz

    def _prod_empujar_historial(self, snap: dict):
        """Registra `snap` (el estado ANTES del cambio que se está aplicando)
        en undo_stack y limpia redo_stack — llamar solo una vez confirmado
        que el cambio realmente se va a aplicar, para no acumular estados
        duplicados por ediciones que fallaron o no modificaron nada."""
        self._prod_undo_stack.append(snap)
        del self._prod_undo_stack[:-30]
        self._prod_redo_stack.clear()
        self._prod_refrescar_botones_historial()

    def _prod_registrar_historial(self):
        """Atajo para acciones que, llegado este punto, van a mutar la
        receta sí o sí (agregar, quitar, permutar tras confirmar)."""
        self._prod_empujar_historial(self._prod_capturar_historial())

    def _prod_refrescar_botones_historial(self):
        self._prod_btn_deshacer.config(state="normal" if self._prod_undo_stack else "disabled")
        self._prod_btn_rehacer.config(state="normal" if self._prod_redo_stack else "disabled")

    def _prod_deshacer(self):
        if not self._prod_undo_stack or not self._prod_tree_receta.winfo_exists():
            return
        self._prod_redo_stack.append(self._prod_capturar_historial())
        self._prod_restaurar_historial(self._prod_undo_stack.pop())
        self._prod_refrescar_botones_historial()

    def _prod_rehacer(self):
        if not self._prod_redo_stack or not self._prod_tree_receta.winfo_exists():
            return
        self._prod_undo_stack.append(self._prod_capturar_historial())
        self._prod_restaurar_historial(self._prod_redo_stack.pop())
        self._prod_refrescar_botones_historial()

    def _prod_atajo_deshacer(self, event):
        # No interferir si el usuario está escribiendo en un campo — que
        # termine su edición (Enter/Tab/clic afuera) antes de deshacer.
        if isinstance(self.focus_get(), (tk.Entry, tk.Text)):
            return
        self._prod_deshacer()
        return "break"

    def _prod_atajo_rehacer(self, event):
        if isinstance(self.focus_get(), (tk.Entry, tk.Text)):
            return
        self._prod_rehacer()
        return "break"

    def _prod_snapshot_formulario(self) -> dict:
        """
        Fotografía de todo lo que el usuario lleva cargado en el editor de
        receta — se toma justo antes de salir a ver la ficha de un
        componente (menú contextual), porque reabrir el formulario con
        mostrar_formulario_producto() reinicia todo su estado desde cero
        (o desde la BD, en modo editar) sin esto.
        """
        return {
            "entries": {k: e.get() for k, e in self._prod_entries.items()},
            "critico": self._critico_var.get(),
            "vendible": self._vendible_var.get(),
            "tipo_alimento": self._tipo_alimento_var.get(),
            "categoria": self._prod_categoria_var.get(),
            "receta": [dict(f) for f in self._prod_receta],
            "costos": [dict(c) for c in self._prod_costos],
            "recetas_anidadas": {k: [dict(f) for f in v]
                                for k, v in self._prod_recetas_anidadas.items()},
            "recetas_anidadas_editadas": set(self._prod_recetas_anidadas_editadas),
            "matriz_expandidos": set(self._prod_matriz_expandidos),
            "matriz_bloqueados": set(self._prod_matriz_bloqueados),
        }

    def _prod_restaurar_formulario(self, snap: dict):
        """Aplica una fotografía de _prod_snapshot_formulario() sobre un
        editor recién reabierto (mismo modo/prod_id), reemplazando lo que
        se cargó desde la BD/los valores por defecto."""
        for k, valor in snap["entries"].items():
            if k in self._prod_entries:
                self._prod_entries[k].delete(0, tk.END)
                self._prod_entries[k].insert(0, valor)
        self._critico_var.set(snap["critico"])
        self._vendible_var.set(snap["vendible"])
        self._tipo_alimento_var.set(snap["tipo_alimento"])
        self._tipo_alimento_anterior = snap["tipo_alimento"]
        self._prod_categoria_var.set(snap["categoria"])
        self._prod_receta = snap["receta"]
        self._prod_costos = snap["costos"]
        self._prod_recetas_anidadas = snap["recetas_anidadas"]
        self._prod_recetas_anidadas_editadas = snap["recetas_anidadas_editadas"]
        self._prod_matriz_expandidos = snap["matriz_expandidos"]
        self._prod_matriz_bloqueados = snap["matriz_bloqueados"]
        self._prod_refrescar_tree_receta()
        self._prod_refrescar_tree_costos()

    def _prod_preparar_volver_editor(self, modo, prod_id):
        """
        `preparar_volver` para el menú contextual dentro del editor de
        receta: toma la fotografía AHORA (con el formulario todavía vivo,
        antes de navegar a la ficha) y retorna el callback que, al volver,
        reabre este mismo editor y la restaura.
        """
        snap = self._prod_snapshot_formulario()
        def _volver():
            self.mostrar_formulario_producto(modo, prod_id)
            self._prod_restaurar_formulario(snap)
        return _volver

    def _prod_nuevo_ingrediente_rapido(self, modo, prod_id):
        """
        "+ Nuevo ingrediente" desde la receta: respalda el borrador actual
        (toda la fotografía del formulario, con el editor todavía vivo),
        abre Crear Ingrediente, y vuelve a esta misma receta tal como
        estaba — tanto si se guarda el ingrediente como si se cancela. Si
        se guardó, además lo deja preseleccionado en el selector y el foco
        listo en % para seguir sin soltar el teclado.
        """
        snap = self._prod_snapshot_formulario()

        def _volver(ing_id_nuevo=None):
            self.mostrar_formulario_producto(modo, prod_id)
            self._prod_restaurar_formulario(snap)
            if ing_id_nuevo is not None:
                etiqueta = next((e for e, (tipo, cid, _) in self._prod_opciones.items()
                                 if tipo == "ingrediente" and cid == ing_id_nuevo), None)
                if etiqueta:
                    self._prod_combo_comp.set(etiqueta)
            self._prod_e_pct.focus_set()

        self.mostrar_formulario("crear_nuevo", volver_a=_volver, on_guardado=_volver)

    def _prod_actualizar_matriz(self):
        """Recalcula la matriz con la receta y la humedad final actuales del formulario."""
        h_str = self._prod_entries["humedad_final"].get().strip().replace(",", ".")
        try:
            humedad_f = float(h_str) / 100.0 if h_str else 0.0
        except ValueError:
            self._prod_matriz.mostrar_mensaje("Humedad final inválida.")
            self._prod_matriz_ultimo = None
            return
        try:
            with Session(engine) as s:
                m = construir_arbol_matriz(s, self._prod_receta, humedad_f,
                                           self._prod_matriz_expandidos,
                                           self._prod_matriz_bloqueados,
                                           self._prod_recetas_anidadas)
            self._prod_matriz.actualizar(m)
            # Guardado para que la edición de % efectivo y el Goal Seek puedan
            # ubicar cualquier hoja por su ruta sin recalcular el árbol de nuevo.
            self._prod_matriz_ultimo = {h["ruta"]: h for h in m["hojas"]}
            self._prod_matriz_filas = {f["clave"]: f["etiqueta"] for f in m["filas"]}
        except Exception as exc:
            self._prod_matriz.mostrar_mensaje(f"No se pudo calcular la matriz: {exc}")
            self._prod_matriz_ultimo = None
            self._prod_matriz_filas = {}
        self._prod_refrescar_opciones_objetivo()

    def _prod_toggle_matriz(self, ruta):
        """Doble clic en un encabezado de la matriz: expande o colapsa esa columna."""
        if ruta in self._prod_matriz_expandidos:
            # Al colapsar, también se cierran los nietos que hubiera abiertos
            # dentro — si no, quedan "huérfanos" sin columna que los muestre.
            descendientes = {r for r in self._prod_matriz_expandidos if r[:len(ruta)] == ruta}
            self._prod_matriz_expandidos.difference_update(descendientes)
        else:
            self._prod_matriz_expandidos.add(ruta)
            # Primera vez que se expande este sub-producto: siembra su receta
            # editable desde la BD, para que la edición de % efectivo tenga
            # sobre qué lista rebalancear.
            tipo, id_str = ruta[-1].split(":")
            id_ = int(id_str)
            if tipo == "producto" and id_ not in self._prod_recetas_anidadas:
                with Session(engine) as s:
                    hijo = s.get(Producto, id_)
                    if hijo is not None:
                        self._prod_recetas_anidadas[id_] = _receta_directa(hijo)
        self._prod_actualizar_matriz()

    def _prod_toggle_bloqueo_matriz(self, ruta):
        """Clic en el candado de una hoja: la excluye/incluye del rebalanceo."""
        if ruta in self._prod_matriz_bloqueados:
            self._prod_matriz_bloqueados.discard(ruta)
        else:
            self._prod_matriz_bloqueados.add(ruta)
        self._prod_actualizar_matriz()

    def _prod_grupo_de(self, ruta):
        """
        La lista editable (hermanos bajo el mismo padre inmediato) a la que
        pertenece una hoja de la matriz, y su índice dentro de ella.
        Ruta de largo 1 → hoja directa de este producto (self._prod_receta).
        Ruta más larga → hoja de un sub-producto expandido (su propia receta
        en self._prod_recetas_anidadas, sembrada al expandirlo).
        """
        if len(ruta) == 1:
            grupo = self._prod_receta
        else:
            tipo_padre, id_padre_str = ruta[-2].split(":")
            grupo = self._prod_recetas_anidadas.get(int(id_padre_str))
            if grupo is None:
                return None, None
        tipo_hoja, id_hoja_str = ruta[-1].split(":")
        id_hoja = int(id_hoja_str)
        idx = next((i for i, c in enumerate(grupo)
                   if c["tipo"] == tipo_hoja and c["id"] == id_hoja), None)
        return grupo, idx

    def _prod_dueño_de_ruta(self, ruta) -> int | None:
        """Id del Producto cuya receta contiene a `ruta` en el editor —
        la raíz (self._prod_id_actual, None en modo 'crear') si tiene un
        solo tramo, o el sub-producto padre si tiene más."""
        if len(ruta) == 1:
            return self._prod_id_actual
        return int(ruta[-2].split(":")[1])

    def _prod_permutar_componente(self, ruta):
        """
        "Permutar componente" desde el Editor: reemplaza el componente en
        `ruta` (fila directa o dentro de un sub-producto expandido en la
        matriz) por otro elegido en el selector, conservando su % exacto.
        Solo en memoria, como cualquier otra edición del formulario — se
        persiste al presionar Guardar (o Guardar como nueva versión).
        """
        grupo, idx = self._prod_grupo_de(ruta)
        if grupo is None or idx is None:
            messagebox.showerror("Error", "No se encontró el componente a reemplazar.")
            return
        tipo_viejo, id_viejo = grupo[idx]["tipo"], grupo[idx]["id"]
        dueño_id = self._prod_dueño_de_ruta(ruta)

        def _validar_ciclo(candidato_id):
            if dueño_id is None:
                return None   # el producto raíz todavía no existe en la base: no hay ciclo posible
            with Session(engine) as s:
                if candidato_id == dueño_id or arbol_contiene(s, candidato_id, dueño_id):
                    return ("Ese producto ya contiene (directa o indirectamente) la receta "
                           "que se está editando — elegirlo crearía una referencia circular.")
            return None

        seleccion = self._mostrar_selector_reemplazo(tipo_viejo, id_viejo,
                                                     validar_ciclo=_validar_ciclo)
        if seleccion is None:
            return
        nuevo_tipo, nuevo_id, nuevo_nombre = seleccion
        self._prod_registrar_historial()
        self._reemplazar_en_lista(grupo, tipo_viejo, id_viejo, nuevo_tipo, nuevo_id, nuevo_nombre)

        if len(ruta) == 1:
            self._prod_refrescar_tree_receta()
        else:
            id_padre_str = ruta[-2].split(":")[1]
            self._prod_recetas_anidadas_editadas.add(int(id_padre_str))
            self._prod_actualizar_matriz()

    def _detalle_permutar_componente(self, prod_id_raiz, ruta):
        """
        "Permutar componente" desde la Vista de Detalle (fuera del editor):
        prepara la receta reemplazada y delega el guardado (elegir receta
        actual / nueva versión + persistir) en _detalle_persistir_grupo.
        """
        with Session(engine) as s:
            dueño_id = prod_id_raiz if len(ruta) <= 1 else int(ruta[-2].split(":")[1])
            dueño = s.get(Producto, dueño_id)
            if dueño is None:
                messagebox.showerror("Error", "No se encontró el producto a modificar.")
                return
            nombre_dueño = dueño.nombre
            lista = ([{"tipo": "ingrediente", "id": r.ingrediente_id,
                       "nombre": r.ingrediente.id_unico, "pct": r.proporcion * 100.0}
                      for r in dueño.receta_ingredientes]
                     + [{"tipo": "producto", "id": c.hijo_id,
                         "nombre": c.hijo.nombre, "pct": c.proporcion * 100.0}
                        for c in dueño.receta_productos])
            tipo_viejo, id_viejo_str = ruta[-1].split(":")
            id_viejo = int(id_viejo_str)

            def _validar_ciclo(candidato_id):
                if candidato_id == dueño_id or arbol_contiene(s, candidato_id, dueño_id):
                    return ("Ese producto ya contiene (directa o indirectamente) esta receta "
                           "— elegirlo crearía una referencia circular.")
                return None

            seleccion = self._mostrar_selector_reemplazo(tipo_viejo, id_viejo,
                                                         validar_ciclo=_validar_ciclo)
            if seleccion is None:
                return
            nuevo_tipo, nuevo_id, nuevo_nombre = seleccion
            if not self._reemplazar_en_lista(lista, tipo_viejo, id_viejo,
                                             nuevo_tipo, nuevo_id, nuevo_nombre):
                messagebox.showerror("Error", "No se encontró el componente a reemplazar.")
                return

        self._detalle_persistir_grupo(prod_id_raiz, ruta, dueño_id, nombre_dueño, lista)

    def _detalle_persistir_grupo(self, prod_id_raiz, ruta, dueño_id, nombre_dueño, grupo_nuevo):
        """
        Pide elegir "receta actual" (afecta a cualquier otro producto que
        también use esta receta) o "nueva versión" (no afecta a nadie más)
        y persiste `grupo_nuevo` (lista completa ya resuelta, formato
        receta) como la receta de `dueño_id`. Compartido por "Permutar
        componente" y "Solver / Buscar objetivo" desde la Vista de Detalle.
        """
        eleccion = self._preguntar_modo_guardado_permuta(nombre_dueño)
        if eleccion is None:
            return
        with Session(engine) as s:
            dueño = s.get(Producto, dueño_id)
            if eleccion == "actual":
                dueño.receta_ingredientes = []
                dueño.receta_productos = []
                s.flush()
                for fila in grupo_nuevo:
                    if fila["tipo"] == "ingrediente":
                        s.add(RecetaIngrediente(producto_id=dueño_id, ingrediente_id=fila["id"],
                                                proporcion=fila["pct"] / 100.0))
                    else:
                        s.add(RecetaProducto(padre_id=dueño_id, hijo_id=fila["id"],
                                             proporcion=fila["pct"] / 100.0))
                s.commit()
                self.mostrar_detalle_producto(prod_id_raiz)
            else:
                nombre_temporal = f"{nombre_dueño} [clonando #{dueño_id}]"
                nueva = clonar_version(s, dueño, nombre_temporal, receta_override=grupo_nuevo)
                s.flush()
                nueva.nombre = f"{nombre_dueño} — {nueva.etiqueta_version}"
                if len(ruta) <= 1:
                    # El dueño ES la raíz: no hay nadie que repuntear, la
                    # nueva versión queda suelta — se navega a verla.
                    s.commit()
                    self.mostrar_detalle_producto(nueva.id)
                else:
                    # El dueño es un sub-producto anidado: repuntear la
                    # referencia de SU propio padre al clon nuevo, para no
                    # tocar la versión vieja (que otros productos pueden
                    # seguir usando). Si el dueño es hijo directo de la raíz
                    # (ruta de largo 2) ese padre es la raíz misma — no hay
                    # un tercer tramo en la ruta para sacarlo de ahí.
                    id_padre_de_dueño = (prod_id_raiz if len(ruta) == 2
                                        else int(ruta[-3].split(":")[1]))
                    rel = (s.query(RecetaProducto)
                          .filter_by(padre_id=id_padre_de_dueño, hijo_id=dueño_id).first())
                    if rel is not None:
                        rel.hijo_id = nueva.id
                    s.commit()
                    self.mostrar_detalle_producto(prod_id_raiz)

    def _detalle_solver_desde_celda(self, prod_id_raiz, ruta, clave_nutriente, valor_total,
                                    pct_actual, nombre_componente, comps_raiz,
                                    humedad_final_raiz, expandidos, event):
        """
        "Solver / Buscar objetivo" desde una celda de la matriz en la Vista
        de Detalle (fuera del editor, sin candados): recalcula la matriz
        fresca desde la BD, resuelve con el mismo motor de una variable que
        el editor, y si es factible delega el guardado (elegir receta
        actual / nueva versión) en _detalle_persistir_grupo — igual que
        "Permutar componente".
        """
        nombre_nutriente = ETIQUETAS_NUTRIENTES.get(clave_nutriente, clave_nutriente).strip()

        def _confirmar(valor_deseado):
            with Session(engine) as s:
                m = construir_arbol_matriz(s, comps_raiz, humedad_final_raiz, expandidos)
            if m.get("error"):
                messagebox.showerror("Error", f"No se pudo calcular la matriz: {m['error']}")
                return
            hoja = next((h for h in m["hojas"] if h["ruta"] == ruta), None)
            if hoja is None or hoja.get("error") or not hoja.get("factor_heredado"):
                messagebox.showerror("Error", "No se pudo ubicar este componente en la matriz.")
                return

            dueño_id = prod_id_raiz if len(ruta) <= 1 else int(ruta[-2].split(":")[1])
            with Session(engine) as s:
                dueño = s.get(Producto, dueño_id)
                if dueño is None:
                    messagebox.showerror("Error", "No se encontró el producto a modificar.")
                    return
                nombre_dueño = dueño.nombre
                grupo = ([{"tipo": "ingrediente", "id": r.ingrediente_id,
                           "nombre": r.ingrediente.id_unico, "pct": r.proporcion * 100.0}
                          for r in dueño.receta_ingredientes]
                         + [{"tipo": "producto", "id": c.hijo_id,
                             "nombre": c.hijo.nombre, "pct": c.proporcion * 100.0}
                            for c in dueño.receta_productos])
                humedad_final_grupo = dueño.humedad_final

            tipo_hoja, id_hoja_str = ruta[-1].split(":")
            id_hoja = int(id_hoja_str)
            idx = next((i for i, c in enumerate(grupo)
                       if c["tipo"] == tipo_hoja and c["id"] == id_hoja), None)
            if idx is None:
                messagebox.showerror("Error", "No se encontró el componente en la receta actual.")
                return

            componentes_grupo = [{"tipo": c["tipo"], "id": c["id"],
                                  "nombre": c["nombre"], "pct": c["pct"]} for c in grupo]
            with Session(engine) as s:
                datos_grupo = cargar_datos(s, componentes_grupo)
            pcts_actuales = [c["pct"] for c in grupo]

            prefijo_grupo = ruta[:-1]
            aporte_grupo_actual = sum(h["valores"].get(clave_nutriente, 0.0) for h in m["hojas"]
                                      if h["ruta"][:-1] == prefijo_grupo and not h.get("error"))
            total_actual = sum(h["valores"].get(clave_nutriente, 0.0)
                               for h in m["hojas"] if not h.get("error"))
            aporte_resto = total_actual - aporte_grupo_actual
            valor_deseado_grupo = valor_deseado - aporte_resto

            r = buscar_objetivo(datos_grupo, pcts_actuales, idx, set(), humedad_final_grupo,
                                hoja["factor_heredado"], clave_nutriente, valor_deseado_grupo)
            nombre_var = grupo[idx]["nombre"]
            if r["pct"] is None:
                messagebox.showwarning("No se pudo calcular", r["mensaje"])
                return
            if not r["factible"]:
                fuera_de_rango = ", ".join(
                    f"{grupo[i]['nombre']}: {p:.2f}%" for i, p in enumerate(r["pcts_resultantes"])
                    if p < -1e-6 or p > 100.0 + 1e-6)
                texto = f"{r['mensaje']}\nValor calculado para '{nombre_var}': {r['pct']:.2f}%"
                if fuera_de_rango:
                    texto += f"\nTambién fuera de rango: {fuera_de_rango}"
                messagebox.showwarning("No es posible alcanzar el objetivo", texto)
                return

            for i, c in enumerate(grupo):
                c["pct"] = r["pcts_resultantes"][i]
            self._detalle_persistir_grupo(prod_id_raiz, ruta, dueño_id, nombre_dueño, grupo)

        self._mostrar_dialogo_rapido_objetivo(
            nombre_nutriente, valor_total, nombre_componente, pct_actual or 0.0,
            _confirmar, event)

    def _prod_editar_pct_matriz(self, ruta, texto):
        """Se confirmó un nuevo % efectivo en la celda de una hoja: rebalancea su grupo."""
        hoja = (self._prod_matriz_ultimo or {}).get(ruta)
        if hoja is None or hoja.get("factor_herencia") in (None, 0):
            self._prod_actualizar_matriz()      # nada que hacer; redibuja el valor tal cual estaba
            return
        try:
            nuevo_efectivo = float(texto.strip().replace(",", "."))
        except ValueError:
            messagebox.showerror("Error", "Ingresa un porcentaje válido.")
            self._prod_actualizar_matriz()
            return

        grupo, idx = self._prod_grupo_de(ruta)
        if grupo is None or idx is None:
            self._prod_actualizar_matriz()
            return

        nuevo_pct_local = nuevo_efectivo / hoja["factor_herencia"]
        bloqueados_idx = self._prod_bloqueados_idx_de(ruta, grupo)
        snap = self._prod_capturar_historial()
        err = rebalancear_grupo(grupo, idx, nuevo_pct_local, bloqueados_idx)
        if err:
            messagebox.showerror("No se pudo rebalancear", err)
            self._prod_actualizar_matriz()
            return
        self._prod_empujar_historial(snap)

        if len(ruta) == 1:
            self._prod_refrescar_tree_receta()    # también actualiza total + matriz
        else:
            tipo_padre, id_padre_str = ruta[-2].split(":")
            self._prod_recetas_anidadas_editadas.add(int(id_padre_str))
            self._prod_actualizar_matriz()

    def _prod_bloqueados_idx_de(self, ruta, grupo):
        """Índices de `grupo` cuyas rutas hermanas están marcadas con 🔒 en la matriz."""
        bloqueados_idx = set()
        for i, comp in enumerate(grupo):
            ruta_hermano = ruta[:-1] + (f"{comp['tipo']}:{comp['id']}",)
            if ruta_hermano in self._prod_matriz_bloqueados:
                bloqueados_idx.add(i)
        return bloqueados_idx

    def _prod_humedad_final_de_grupo(self, ruta):
        """
        Humedad final del nivel inmediato al que pertenece una hoja: la de
        este mismo formulario si es un componente directo, o la (ya
        guardada en BD) del sub-producto padre si la hoja viene de una rama
        expandida — esa humedad no se edita desde aquí.
        """
        if len(ruta) == 1:
            h_str = self._prod_entries["humedad_final"].get().strip().replace(",", ".")
            return float(h_str) / 100.0 if h_str else 0.0
        _, id_padre_str = ruta[-2].split(":")
        with Session(engine) as s:
            padre = s.get(Producto, int(id_padre_str))
            return padre.humedad_final if padre else 0.0

    def _prod_refrescar_opciones_objetivo(self):
        """Repuebla los combos de Goal Seek con lo que la matriz muestra ahora mismo."""
        if not hasattr(self, "_prod_gs_combo_nutriente"):
            return   # la sección aún no se construyó (primera pasada del formulario)

        etiquetas = getattr(self, "_prod_matriz_filas", {}) or {}
        opciones_nut = sorted(etiquetas.items(), key=lambda kv: kv[1])
        self._prod_gs_combo_nutriente["values"] = [etq for _, etq in opciones_nut]
        self._prod_gs_nutriente_por_etiqueta = {etq: clave for clave, etq in opciones_nut}

        hojas = [h for h in (self._prod_matriz_ultimo or {}).values()
                if not h.get("error") and h.get("pct_efectivo") is not None]
        conteo = {}
        for h in hojas:
            conteo[h["nombre"]] = conteo.get(h["nombre"], 0) + 1
        opciones_var, mapa_var = [], {}
        for h in hojas:
            # Dos hojas distintas pueden compartir nombre si vienen de ramas
            # distintas (ej. "Azúcar" en dos sub-productos): se desambiguan
            # solo cuando hace falta, con su % efectivo actual.
            texto = (h["nombre"] if conteo[h["nombre"]] == 1
                    else f"{h['nombre']}  [{h['pct_efectivo']:.1f}% ef.]")
            opciones_var.append(texto)
            mapa_var[texto] = h["ruta"]
        self._prod_gs_combo_variable["values"] = opciones_var
        self._prod_gs_rutas_por_etiqueta = mapa_var

    def _prod_resolver_objetivo(self, clave_nutriente, ruta, valor_deseado):
        """
        Núcleo del Goal Seek de una variable sobre el editor en curso —
        compartido por el panel lateral de Buscar Objetivo y por "Solver /
        Buscar objetivo" desde el menú contextual de una celda de la
        matriz. No aplica nada, solo resuelve.

        Retorna (ok: bool, mensaje: str, pendiente: dict|None) — `pendiente`
        es {"ruta","pct_local","factor_herencia"}, listo para
        _prod_editar_pct_matriz(ruta, pct_local * factor_herencia).
        """
        hoja = (self._prod_matriz_ultimo or {}).get(ruta)
        grupo, idx = self._prod_grupo_de(ruta) if hoja else (None, None)
        if hoja is None or grupo is None or idx is None or not hoja.get("factor_heredado"):
            return False, "No se pudo ubicar la receta de este componente.", None

        bloqueados_idx = self._prod_bloqueados_idx_de(ruta, grupo)
        humedad_final_grupo = self._prod_humedad_final_de_grupo(ruta)
        componentes_grupo = [{"tipo": c["tipo"], "id": c["id"],
                              "nombre": c["nombre"], "pct": c["pct"]} for c in grupo]
        with Session(engine) as s:
            datos_grupo = cargar_datos(s, componentes_grupo)
        pcts_actuales = [c["pct"] for c in grupo]

        # El valor deseado es el TOTAL DEL PRODUCTO, no solo lo que aporta
        # este grupo — hay que descontar lo que YA aportan las demás ramas
        # visibles (ej. Jarabe, si la variable está dentro de Extrusión) para
        # pedirle al grupo exactamente lo que le falta al total.
        todas_las_hojas = (self._prod_matriz_ultimo or {}).values()
        prefijo_grupo = ruta[:-1]
        aporte_grupo_actual = sum(
            h["valores"].get(clave_nutriente, 0.0) for h in todas_las_hojas
            if h["ruta"][:-1] == prefijo_grupo and not h.get("error"))
        total_actual = sum(h["valores"].get(clave_nutriente, 0.0)
                          for h in todas_las_hojas if not h.get("error"))
        aporte_resto = total_actual - aporte_grupo_actual
        valor_deseado_grupo = valor_deseado - aporte_resto

        r = buscar_objetivo(datos_grupo, pcts_actuales, idx, bloqueados_idx,
                            humedad_final_grupo, hoja["factor_heredado"],
                            clave_nutriente, valor_deseado_grupo)

        nombre_var = grupo[idx]["nombre"]
        if r["pct"] is None:
            return False, r["mensaje"], None

        if r["factible"]:
            mensaje = (f"'{nombre_var}' debe pasar a {r['pct']:.2f}% dentro de su receta "
                      "(el resto de ese grupo se reescala proporcionalmente).")
            pendiente = {"ruta": ruta, "pct_local": r["pct"],
                        "factor_herencia": hoja["factor_herencia"]}
            return True, mensaje, pendiente

        fuera_de_rango = ", ".join(
            f"{grupo[i]['nombre']}: {p:.2f}%" for i, p in enumerate(r["pcts_resultantes"])
            if p < -1e-6 or p > 100.0 + 1e-6)
        texto = f"{r['mensaje']}\nValor calculado para '{nombre_var}': {r['pct']:.2f}%"
        if fuera_de_rango:
            texto += f"  ·  también fuera de rango: {fuera_de_rango}"
        return False, texto, None

    def _prod_calcular_objetivo(self):
        """Botón 'Calcular' del Goal Seek: resuelve el % exacto, sin aplicarlo aún."""
        self._prod_gs_pendiente = None
        self._prod_gs_btn_aplicar.config(state="disabled")

        etiqueta_nut = self._prod_gs_combo_nutriente.get()
        etiqueta_var = self._prod_gs_combo_variable.get()
        valor_str = self._prod_gs_e_valor.get().strip().replace(",", ".")
        if not etiqueta_nut or not etiqueta_var:
            messagebox.showerror("Error", "Selecciona el nutriente objetivo y el componente variable.")
            return
        try:
            valor_deseado = float(valor_str)
        except ValueError:
            messagebox.showerror("Error", "Ingresa un valor deseado numérico.")
            return

        clave_nutriente = self._prod_gs_nutriente_por_etiqueta[etiqueta_nut]
        ruta = self._prod_gs_rutas_por_etiqueta[etiqueta_var]
        ok, mensaje, pendiente = self._prod_resolver_objetivo(clave_nutriente, ruta, valor_deseado)
        if ok:
            self._prod_gs_lbl_resultado.config(
                text=f"✅ {mensaje} Presiona Aplicar para confirmar.", fg=COLOR_EXITO)
            self._prod_gs_pendiente = pendiente
            self._prod_gs_btn_aplicar.config(state="normal")
        else:
            self._prod_gs_lbl_resultado.config(text=f"⚠️ {mensaje}", fg=COLOR_PELIGRO)

    def _prod_sincronizar_panel_objetivo(self, ruta, clave_nutriente):
        """Si el panel lateral de Buscar Objetivo existe, refleja en sus
        combos la fila/columna usada desde el menú contextual de una celda
        — para que quede sincronizado si el usuario sigue ajustando ahí."""
        if not hasattr(self, "_prod_gs_combo_nutriente"):
            return
        etq_nut = next((e for e, c in getattr(self, "_prod_gs_nutriente_por_etiqueta", {}).items()
                        if c == clave_nutriente), None)
        if etq_nut:
            self._prod_gs_combo_nutriente.set(etq_nut)
        etq_var = next((e for e, r in getattr(self, "_prod_gs_rutas_por_etiqueta", {}).items()
                        if r == ruta), None)
        if etq_var:
            self._prod_gs_combo_variable.set(etq_var)

    def _prod_solver_desde_celda(self, ruta, clave_nutriente, valor_total, pct_actual,
                                 nombre_componente, event):
        """
        "Solver / Buscar objetivo" desde el menú contextual de una celda de
        la matriz del editor: fila y columna ya vienen de la celda, solo
        falta el valor deseado. Reusa el mismo motor que el panel lateral
        (_prod_resolver_objetivo) y lo aplica igual que "Aplicar"
        (_prod_editar_pct_matriz) — en memoria, hasta que se presione
        Guardar.
        """
        self._prod_sincronizar_panel_objetivo(ruta, clave_nutriente)
        nombre_nutriente = (self._prod_matriz_filas or {}).get(clave_nutriente, clave_nutriente).strip()

        def _confirmar(valor_deseado):
            if hasattr(self, "_prod_gs_e_valor"):
                self._prod_gs_e_valor.delete(0, tk.END)
                self._prod_gs_e_valor.insert(0, f"{valor_deseado:g}")
            ok, mensaje, pendiente = self._prod_resolver_objetivo(
                clave_nutriente, ruta, valor_deseado)
            if not ok:
                messagebox.showwarning("No es posible alcanzar el objetivo", mensaje)
                if hasattr(self, "_prod_gs_lbl_resultado"):
                    self._prod_gs_lbl_resultado.config(text=f"⚠️ {mensaje}", fg=COLOR_PELIGRO)
                return
            pct_efectivo = pendiente["pct_local"] * pendiente["factor_herencia"]
            self._prod_editar_pct_matriz(ruta, str(pct_efectivo))
            if hasattr(self, "_prod_gs_lbl_resultado"):
                self._prod_gs_lbl_resultado.config(text=f"✅ {mensaje}", fg=COLOR_EXITO)
                self._prod_gs_pendiente = None
                self._prod_gs_btn_aplicar.config(state="disabled")

        self._mostrar_dialogo_rapido_objetivo(
            nombre_nutriente, valor_total, nombre_componente, pct_actual or 0.0,
            _confirmar, event)

    def _prod_aplicar_objetivo(self):
        """Botón 'Aplicar' del Goal Seek: confirma el último cálculo factible."""
        if not self._prod_gs_pendiente:
            return
        ruta = self._prod_gs_pendiente["ruta"]
        pct_efectivo = (self._prod_gs_pendiente["pct_local"]
                        * self._prod_gs_pendiente["factor_herencia"])
        self._prod_editar_pct_matriz(ruta, str(pct_efectivo))
        self._prod_gs_lbl_resultado.config(
            text="✅ Aplicado — revisa la matriz y la receta.", fg=COLOR_EXITO)
        self._prod_gs_pendiente = None
        self._prod_gs_btn_aplicar.config(state="disabled")

    def _prod_agregar_comp(self):
        etiqueta = self._prod_combo_comp.get().strip()
        pct_str = self._prod_e_pct.get().strip().replace(",", ".")
        if not etiqueta or etiqueta not in self._prod_opciones:
            messagebox.showerror("Error", "Selecciona un componente válido de la lista.")
            return
        try:
            pct = float(pct_str)
            if pct <= 0:
                raise ValueError()
        except ValueError:
            messagebox.showerror("Error", "Ingresa un porcentaje válido (número > 0).")
            return
        tipo, comp_id, nombre = self._prod_opciones[etiqueta]
        self._prod_registrar_historial()
        # Un mismo componente (mismo tipo e id) no se duplica: se actualiza su %.
        for fila in self._prod_receta:
            if fila["tipo"] == tipo and fila["id"] == comp_id:
                fila["pct"] = pct
                break
        else:
            self._prod_receta.append(
                {"tipo": tipo, "id": comp_id, "nombre": nombre, "pct": pct})
        self._prod_refrescar_tree_receta()
        # Limpia y devuelve el foco al selector para cargar el siguiente
        # componente sin soltar el teclado.
        self._prod_combo_comp.set("")
        self._prod_e_pct.delete(0, tk.END)
        self._prod_combo_comp.focus_set()

    def _prod_agregar_comp_evento(self, event):
        """Enter / Enter numérico en el campo %: agrega igual que el botón
        ➕, sin dejar que el Return se propague al resto del formulario
        (p.ej. disparar el Guardar general)."""
        self._prod_agregar_comp()
        return "break"

    def _prod_comp_seleccionado(self, event):
        """Al elegir un componente en el selector buscable, salta directo
        al campo % (seleccionando lo que tuviera) para seguir sin mouse."""
        self._prod_e_pct.focus_set()
        self._prod_e_pct.select_range(0, tk.END)
        self._prod_e_pct.icursor(tk.END)

    def _prod_quitar_comp(self):
        """
        Quita de la receta las filas seleccionadas (una o varias — el botón
        🗑️ y la tecla Supr comparten esta misma función). Sin confirmación
        bloqueante: el historial Deshacer/Rehacer ya cubre un borrado por
        error. Tras quitar, deja seleccionada la fila que quedó en el mismo
        lugar (o la última, si se borró el final) para poder seguir
        navegando/borrando con el teclado sin soltar el foco.
        """
        sel = self._prod_tree_receta.selection()
        if not sel:
            messagebox.showerror("Sin selección", "Selecciona una o más filas para quitar.")
            return
        self._prod_registrar_historial()
        indices = sorted(int(iid) for iid in sel)
        primer_indice = indices[0]
        for idx in reversed(indices):
            del self._prod_receta[idx]
        self._prod_refrescar_tree_receta()
        if self._prod_receta:
            iid_siguiente = str(min(primer_indice, len(self._prod_receta) - 1))
            self._prod_tree_receta.selection_set(iid_siguiente)
            self._prod_tree_receta.focus(iid_siguiente)
        self._prod_tree_receta.focus_set()

    def _prod_quitar_comp_evento(self, event):
        """Tecla Supr sobre la tabla de receta: quita igual que el botón 🗑️."""
        self._prod_quitar_comp()
        return "break"

    def _prod_refrescar_tree_costos(self):
        for item in self._prod_tree_costos.get_children():
            self._prod_tree_costos.delete(item)
        for i, fila in enumerate(self._prod_costos, 1):
            vd = (f"{fila['valor']:.4f}%" if fila["tipo"] == "porcentual"
                  else f"${fila['valor']:,.2f}")
            self._prod_tree_costos.insert("", "end",
                values=(i, fila["nombre"], fila["tipo"], vd))

    def _prod_agregar_costo(self):
        nombre = self._prod_e_cnombre.get().strip()
        tipo = self._prod_cb_ctipo.get()
        valor_str = self._prod_e_cvalor.get().strip().replace(",", ".")
        if not nombre:
            messagebox.showerror("Error", "Ingresa un nombre para el proceso.")
            return
        try:
            valor = float(valor_str)
            if valor < 0:
                raise ValueError()
        except ValueError:
            messagebox.showerror("Error", "Ingresa un valor numérico válido (>= 0).")
            return
        self._prod_costos.append({"nombre": nombre, "tipo": tipo, "valor": valor})
        self._prod_refrescar_tree_costos()
        self._prod_e_cnombre.delete(0, tk.END)
        self._prod_e_cvalor.delete(0, tk.END)

    def _prod_quitar_costo(self):
        sel = self._prod_tree_costos.selection()
        if not sel:
            messagebox.showerror("Sin selección", "Selecciona un paso para quitar.")
            return
        orden = int(self._prod_tree_costos.item(sel[0])["values"][0]) - 1
        self._prod_costos.pop(orden)
        self._prod_refrescar_tree_costos()

    def _prod_cargar_existente(self, prod_id):
        with Session(engine) as s:
            p = s.get(Producto, prod_id, options=self._selectinload_completo())
            if p is None:
                return
            self._prod_entries["nombre"].insert(0, p.nombre)
            self._prod_entries["descripcion"].insert(0, p.descripcion or "")
            self._prod_entries["humedad_final"].insert(0, str(round(p.humedad_final * 100.0, 6)))
            self._critico_var.set(p.critico)
            self._vendible_var.set(p.es_vendible)
            self._tipo_alimento_var.set(p.tipo_alimento)
            self._tipo_alimento_anterior = p.tipo_alimento
            self._prod_categoria_var.set(p.categoria.nombre if p.categoria else SIN_CATEGORIA)
            for campo in ("porcion_g", "gramaje_g"):
                self._prod_entries[campo].delete(0, tk.END)
                self._prod_entries[campo].insert(0, str(getattr(p, campo)))
            self._prod_entries["vida_util_dias_override"].delete(0, tk.END)
            self._prod_entries["vida_util_dias_override"].insert(
                0, self._dias_a_texto(p.vida_util_dias_override, self._unidad_vida_util))
            for rel in p.receta_ingredientes:
                self._prod_receta.append({
                    "tipo": "ingrediente",
                    "id": rel.ingrediente_id,
                    "nombre": rel.ingrediente.id_unico,
                    "pct": round(rel.proporcion * 100.0, 6),
                })
            for comp in p.receta_productos:
                self._prod_receta.append({
                    "tipo": "producto",
                    "id": comp.hijo_id,
                    "nombre": comp.hijo.nombre,
                    "pct": round(comp.proporcion * 100.0, 6),
                })
            for co in p.costos_operativos:
                self._prod_costos.append({
                    "nombre": co.nombre,
                    "tipo":   co.tipo,
                    "valor":  round(co.valor * 100.0, 6) if co.tipo == "porcentual" else co.valor,
                })
        self._prod_refrescar_tree_receta()
        self._prod_refrescar_tree_costos()

    def _prod_profundidad_de(self, sub_id) -> int:
        """Largo de la ruta de un sub-producto expandido en la matriz — para
        clonar de adentro hacia afuera (hijos antes que padres)."""
        clave = f"producto:{sub_id}"
        for ruta in self._prod_matriz_expandidos:
            if ruta and ruta[-1] == clave:
                return len(ruta)
        return 1

    def _prod_elegir_modo_guardado_anidadas(self, prod_id) -> dict | None:
        """
        Si hay recetas anidadas editadas (sub-productos expandidos y
        modificados en la matriz), pide por cada uno: ¿clonar como nueva
        versión (no toca a nadie más, es la opción por defecto) o modificar
        la receta existente (afecta a todos los productos que la usan,
        incluyendo éste)? Retorna {sub_id: {"modo","nota"}} — {} si no había
        nada que decidir, None si el usuario cancela.
        """
        if not self._prod_recetas_anidadas_editadas:
            return {}

        ventana = tk.Toplevel(self)
        ventana.title("Guardar cambios en sub-productos")
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()

        tk.Label(ventana,
                 text=("Modificaste la receta interna de estos sub-productos al "
                       "editar la matriz expandida. Elige qué hacer con cada uno:"),
                 font=FONT_NORMAL, bg=COLOR_BG, wraplength=600,
                 justify="left").pack(anchor="w", padx=15, pady=(14, 8))

        variables: dict[int, tk.StringVar] = {}
        entries_nota: dict[int, tk.Entry] = {}
        with Session(engine) as s:
            for sub_id in self._prod_recetas_anidadas_editadas:
                sub = s.get(Producto, sub_id)
                nombre_sub = sub.nombre if sub else f"#{sub_id}"
                otros = (s.query(RecetaProducto.padre_id)
                         .filter(RecetaProducto.hijo_id == sub_id,
                                RecetaProducto.padre_id != prod_id)
                         .distinct().count())

                marco = tk.LabelFrame(ventana, text=f" {nombre_sub} ", bg=COLOR_BG,
                                     font=FONT_BOLD, fg=COLOR_TEXTO)
                marco.pack(fill="x", padx=15, pady=5)
                if otros:
                    tk.Label(marco, text=f"⚠️ también se usa en {otros} producto(s) más.",
                            font=FONT_PEQUEÑA, bg=COLOR_BG, fg=COLOR_WARN
                            ).pack(anchor="w", padx=8, pady=(4, 0))

                var = tk.StringVar(value="clonar")
                variables[sub_id] = var
                tk.Radiobutton(marco, text="Clonar como nueva versión (no afecta a nadie más)",
                              variable=var, value="clonar", font=FONT_NORMAL, bg=COLOR_BG,
                              selectcolor="#FFFFFF", activebackground=COLOR_BG
                              ).pack(anchor="w", padx=8)
                tk.Radiobutton(marco,
                              text="Modificar la receta existente (afecta a TODOS los que la usan)",
                              variable=var, value="modificar", font=FONT_NORMAL, bg=COLOR_BG,
                              selectcolor="#FFFFFF", activebackground=COLOR_BG
                              ).pack(anchor="w", padx=8)

                fila_nota = tk.Frame(marco, bg=COLOR_BG)
                fila_nota.pack(fill="x", padx=8, pady=(2, 6))
                tk.Label(fila_nota, text="Nota de la versión (opcional):",
                        font=FONT_PEQUEÑA, bg=COLOR_BG).pack(side="left")
                e_nota = tk.Entry(fila_nota, font=FONT_NORMAL, relief="solid", bd=1)
                e_nota.pack(side="left", fill="x", expand=True, padx=(4, 0))
                entries_nota[sub_id] = e_nota

        estado = {"confirmado": False}
        fila_botones = tk.Frame(ventana, bg=COLOR_BG)
        fila_botones.pack(fill="x", padx=15, pady=12)
        self._boton(fila_botones, "Cancelar", ventana.destroy, ancho=14).pack(side="left")

        def _confirmar():
            estado["confirmado"] = True
            ventana.destroy()
        self._boton(fila_botones, "✓ Continuar", _confirmar,
                   color_bg=COLOR_EXITO, color_fg="white", ancho=16).pack(side="right")

        ventana.update_idletasks()
        ventana.geometry(f"640x{ventana.winfo_reqheight()}")
        self.wait_window(ventana)
        if not estado["confirmado"]:
            return None
        return {sub_id: {"modo": var.get(), "nota": entries_nota[sub_id].get().strip() or None}
               for sub_id, var in variables.items()}

    def _prod_repuntar_referencias(self, id_viejo, id_nuevo):
        """
        Reemplaza toda referencia a `id_viejo` como componente-Producto por
        `id_nuevo`, en self._prod_receta y en cualquier receta anidada en
        memoria — cubre cualquier profundidad donde aparezca.
        """
        for lista in (self._prod_receta, *self._prod_recetas_anidadas.values()):
            for fila in lista:
                if fila["tipo"] == "producto" and fila["id"] == id_viejo:
                    fila["id"] = id_nuevo
        # Si el propio sub-producto clonado tenía a su vez su receta anidada
        # abierta en memoria, esa entrada migra al nuevo id.
        if id_viejo in self._prod_recetas_anidadas:
            self._prod_recetas_anidadas[id_nuevo] = self._prod_recetas_anidadas.pop(id_viejo)

    def _prod_tipo_alimento_cambiado(self):
        """
        "Mascotas" todavía no tiene validación normativa propia: por ahora
        no se deja elegir — avisa y vuelve a la opción que estaba antes.
        """
        if self._tipo_alimento_var.get() == "mascotas":
            messagebox.showinfo(
                "No implementado",
                "La validación normativa para alimentación animal se "
                "habilitará en una versión futura.")
            self._tipo_alimento_var.set(self._tipo_alimento_anterior)
        else:
            self._tipo_alimento_anterior = self._tipo_alimento_var.get()

    def _prod_leer_formulario(self, validar: bool = True) -> dict:
        """
        Lee los campos generales del formulario (no la receta, que cada
        llamador trata distinto). Con `validar=True` (guardado definitivo)
        lanza ValueError con el mensaje a mostrarle al usuario si algo no es
        válido. Con `validar=False` (borrador) nunca lanza: nombre/humedad/
        porción/gramaje caen a un valor por defecto en vez de bloquear el
        guardado, y no exige receta ni que sume 100%.
        """
        nombre = self._prod_entries["nombre"].get().strip()
        desc = self._prod_entries["descripcion"].get().strip()
        h_str = self._prod_entries["humedad_final"].get().strip().replace(",", ".")

        if validar:
            if not nombre:
                raise ValueError("El nombre del Producto no puede estar vacío.")
            if not self._prod_receta:
                raise ValueError("Agrega al menos un ingrediente o producto a la receta.")
        elif not nombre:
            from datetime import datetime
            nombre = f"(Borrador sin nombre) {datetime.now():%Y-%m-%d %H:%M:%S}"

        try:
            humedad_f = float(h_str) / 100.0 if h_str else 0.0
        except ValueError:
            if validar:
                raise ValueError("Humedad final inválida.")
            humedad_f = 0.0

        if validar:
            total_pct = sum(f["pct"] for f in self._prod_receta)
            if abs(total_pct - 100.0) > 0.01:
                raise ValueError(
                    f"Los porcentajes deben sumar 100%.\nTotal actual: {total_pct:.4f}%")

        def _num(key, default):
            txt = self._prod_entries[key].get().strip().replace(",", ".")
            if not txt:
                return default
            try:
                return float(txt)
            except ValueError:
                if validar:
                    raise
                return default

        return {
            "nombre": nombre,
            "descripcion": desc,
            "humedad_final": humedad_f,
            "critico": self._critico_var.get(),
            "es_vendible": self._vendible_var.get(),
            "tipo_alimento": self._tipo_alimento_var.get(),
            "categoria_id": self.mapa_categorias.get(self._prod_categoria_var.get()),
            "porcion_g": _num("porcion_g", 25.0),
            "gramaje_g": _num("gramaje_g", 200.0),
            "vida_util_dias_override": self._texto_a_dias(
                self._prod_entries["vida_util_dias_override"].get(), self._unidad_vida_util),
        }

    def _prod_guardar_borrador(self, modo, prod_id):
        """
        "Guardar borrador": persiste la receta tal como está, sin exigir
        nombre, receta ni que sume 100% — a diferencia de "Guardar
        Producto", que sí lo exige. No toca recetas de sub-productos
        anidados (eso sigue siendo cosa del guardado definitivo).
        """
        campos = self._prod_leer_formulario(validar=False)
        snap = self._prod_snapshot_formulario()
        try:
            with Session(engine) as s:
                if modo == "crear" and prod_id is None:
                    p = Producto(nombre=campos["nombre"], descripcion=campos["descripcion"],
                                humedad_final=campos["humedad_final"], critico=campos["critico"],
                                es_vendible=campos["es_vendible"], porcion_g=campos["porcion_g"],
                                gramaje_g=campos["gramaje_g"],
                                vida_util_dias_override=campos["vida_util_dias_override"],
                                tipo_alimento=campos["tipo_alimento"],
                                categoria_id=campos["categoria_id"], es_borrador=True)
                    s.add(p)
                    s.flush()
                    p.familia_id = p.id
                else:
                    p = s.get(Producto, prod_id)
                    if p is None:
                        messagebox.showerror("Error", "Producto no encontrado.")
                        return
                    p.nombre = campos["nombre"]
                    p.descripcion = campos["descripcion"]
                    p.humedad_final = campos["humedad_final"]
                    p.critico = campos["critico"]
                    p.es_vendible = campos["es_vendible"]
                    p.porcion_g = campos["porcion_g"]
                    p.gramaje_g = campos["gramaje_g"]
                    p.vida_util_dias_override = campos["vida_util_dias_override"]
                    p.tipo_alimento = campos["tipo_alimento"]
                    p.categoria_id = campos["categoria_id"]
                    p.es_borrador = True
                    p.receta_ingredientes = []
                    p.receta_productos = []
                    p.costos_operativos = []
                    s.flush()

                for fila in self._prod_receta:
                    if fila["tipo"] == "ingrediente":
                        s.add(RecetaIngrediente(producto_id=p.id, ingrediente_id=fila["id"],
                                               proporcion=fila["pct"] / 100.0))
                    else:
                        s.add(RecetaProducto(padre_id=p.id, hijo_id=fila["id"],
                                             proporcion=fila["pct"] / 100.0))
                for i, fila in enumerate(self._prod_costos, 1):
                    valor_db = (fila["valor"] / 100.0 if fila["tipo"] == "porcentual"
                               else fila["valor"])
                    s.add(CostoOperativo(producto_id=p.id, nombre=fila["nombre"],
                                        tipo=fila["tipo"], valor=valor_db, orden=i))
                s.commit()
                nuevo_id = p.id
        except IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe un Producto con ese nombre.")
            return
        except Exception as exc:
            messagebox.showerror("Error inesperado", str(exc))
            return

        messagebox.showinfo("Borrador guardado", "Borrador guardado correctamente.")
        self.mostrar_formulario_producto("editar", nuevo_id)
        self._prod_restaurar_formulario(snap)

    def _guardar_producto(self, modo, prod_id):
        # Si venía de Borradores, el destino (Vendible/Uso Interno) se exige
        # explícitamente ACÁ — no se deja caer en silencio en lo que tuviera
        # marcado el checkbox del formulario (que nace en True por defecto).
        vendible_forzado = None
        if modo == "editar" and prod_id is not None:
            with Session(engine) as s:
                p_check = s.get(Producto, prod_id)
                era_borrador = bool(p_check and p_check.es_borrador)
                nombre_actual = p_check.nombre if p_check else ""
            if era_borrador:
                vendible_forzado = self._preguntar_destino_definitivo(nombre_actual)
                if vendible_forzado is None:
                    return   # canceló: no se guarda nada

        decisiones = self._prod_elegir_modo_guardado_anidadas(prod_id)
        if decisiones is None:
            return   # el usuario canceló el diálogo de sub-productos editados
        sub_ids_a_modificar = {sid for sid, d in decisiones.items() if d["modo"] == "modificar"}
        sub_ids_a_clonar = {sid: d for sid, d in decisiones.items() if d["modo"] == "clonar"}
        try:
            campos = self._prod_leer_formulario()
            nombre, desc = campos["nombre"], campos["descripcion"]
            humedad_f = campos["humedad_final"]
            critico, vendible = campos["critico"], campos["es_vendible"]
            if vendible_forzado is not None:
                vendible = vendible_forzado
            porcion_g, gramaje_g = campos["porcion_g"], campos["gramaje_g"]
            vida_util_ov = campos["vida_util_dias_override"]
            tipo_alimento = campos["tipo_alimento"]
            categoria_id = campos["categoria_id"]

            with Session(engine) as s:
                # Recetas anidadas elegidas como "clonar": se resuelven ANTES
                # de construir la receta de este producto, de la más profunda
                # a la más superficial, para que un padre clonado ya apunte a
                # los clones de SUS propios hijos si también se clonaron.
                for sub_id in sorted(sub_ids_a_clonar, key=self._prod_profundidad_de, reverse=True):
                    original = s.get(Producto, sub_id)
                    if original is None:
                        continue
                    nota = sub_ids_a_clonar[sub_id]["nota"]
                    nombre_temporal = f"{original.nombre} [clonando #{sub_id}]"
                    nueva = clonar_version(
                        s, original, nombre_temporal, nota=nota,
                        receta_override=self._prod_recetas_anidadas.get(sub_id))
                    s.flush()
                    nueva.nombre = f"{original.nombre} — {nueva.etiqueta_version}"
                    self._prod_repuntar_referencias(sub_id, nueva.id)
                s.flush()

                if modo == "crear":
                    p = Producto(nombre=nombre, descripcion=desc,
                                humedad_final=humedad_f, critico=critico,
                                es_vendible=vendible,
                                porcion_g=porcion_g, gramaje_g=gramaje_g,
                                vida_util_dias_override=vida_util_ov,
                                tipo_alimento=tipo_alimento,
                                categoria_id=categoria_id)
                    s.add(p)
                    s.flush()
                    p.familia_id = p.id   # nace como v1 de su propia familia
                else:
                    p = s.get(Producto, prod_id)
                    p.nombre = nombre
                    p.descripcion = desc
                    p.humedad_final = humedad_f
                    p.critico = critico
                    p.es_vendible = vendible
                    p.porcion_g = porcion_g
                    p.gramaje_g = gramaje_g
                    p.vida_util_dias_override = vida_util_ov
                    p.tipo_alimento = tipo_alimento
                    p.categoria_id = categoria_id
                    # Guardado definitivo: si venía de "Guardar borrador",
                    # deja de serlo — ya cumplió nombre + receta + 100%.
                    p.es_borrador = False
                    p.receta_ingredientes = []
                    p.receta_productos = []
                    p.costos_operativos = []
                    s.flush()

                for fila in self._prod_receta:
                    if fila["tipo"] == "ingrediente":
                        s.add(RecetaIngrediente(
                            producto_id=p.id,
                            ingrediente_id=fila["id"],
                            proporcion=fila["pct"] / 100.0,
                        ))
                    else:
                        s.add(RecetaProducto(
                            padre_id=p.id,
                            hijo_id=fila["id"],
                            proporcion=fila["pct"] / 100.0,
                        ))
                for i, fila in enumerate(self._prod_costos, 1):
                    valor_db = (fila["valor"] / 100.0 if fila["tipo"] == "porcentual"
                                else fila["valor"])
                    s.add(CostoOperativo(
                        producto_id=p.id, nombre=fila["nombre"],
                        tipo=fila["tipo"], valor=valor_db, orden=i,
                    ))
                s.flush()

                # Recetas anidadas donde se eligió "modificar la existente"
                # (en vez de clonar): se persisten en SU PROPIO Producto, no
                # en este, y SÍ afectan a cualquier otro producto que la use.
                for sub_id in sub_ids_a_modificar:
                    sub = s.get(Producto, sub_id)
                    if sub is None:
                        continue
                    sub.receta_ingredientes = []
                    sub.receta_productos = []
                    s.flush()
                    for fila in self._prod_recetas_anidadas[sub_id]:
                        if fila["tipo"] == "ingrediente":
                            s.add(RecetaIngrediente(producto_id=sub_id,
                                                    ingrediente_id=fila["id"],
                                                    proporcion=fila["pct"] / 100.0))
                        else:
                            s.add(RecetaProducto(padre_id=sub_id, hijo_id=fila["id"],
                                                 proporcion=fila["pct"] / 100.0))
                s.flush()

                p_l = s.get(Producto, p.id, options=self._selectinload_completo())
                tabla_100g   = p_l.tabla_nutricional_100g()
                tabla_p      = p_l.tabla_nutricional_porcion()
                merma_pct    = p_l.merma() * 100.0
                factor       = p_l.factor_concentracion()
                costo_kg     = p_l.costo_final_kg()
                nombre_p     = p_l.nombre
                porcion_final = p_l.porcion_g
                critico_p    = p_l.critico
                critico_auto = p_l.critico_calculado()
                humedad_pct  = p_l.humedad_final * 100.0
                micros       = p_l.tabla_micronutrientes_filtrada()
                descs        = p_l.evaluar_descriptores_micronutrientes()
                cfg          = s.get(ConfiguracionGlobal, 1)
                ficha        = consolidar_etiquetado(
                    p_l, texto_trazas_planta=cfg.texto_trazas_planta if cfg else None)
                tipo_alimento_p = p_l.tipo_alimento

                cad_info = {"prod_id": p.id}

                s.commit()

            messagebox.showinfo("✅ Guardado", f"Producto '{nombre_p}' guardado correctamente.")
            self._mostrar_toplevel_nutricional(
                f"Tabla Nutricional — {nombre_p}",
                nombre_p, tabla_100g, tabla_p,
                porcion_final, merma_pct, factor, costo_kg,
                tipo_alimento=tipo_alimento_p,
                critico=critico_p, critico_auto=critico_auto,
                humedad_final_pct=humedad_pct, micronutrientes=micros,
                descriptores=descs, caducidad_info=cad_info, ficha=ficha)
            self.mostrar_detalle_producto(cad_info["prod_id"])

        except ValueError as exc:
            messagebox.showerror("Error de validación", str(exc))
        except IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe un Producto con ese nombre.")
        except Exception as exc:
            messagebox.showerror("Error inesperado", str(exc))

    def _prod_guardar_como_nueva_version(self, prod_id):
        """
        Clona `prod_id` como una versión nueva de su propia familia, con el
        estado ACTUAL del formulario (receta, costos y campos generales) —
        a diferencia de "Guardar Producto", nunca toca la versión original
        ni repuntea a quienes ya la usan; esos siguen en la versión vieja
        hasta que alguien los edite y los repuntee a mano.
        """
        try:
            campos = self._prod_leer_formulario()
        except ValueError as exc:
            messagebox.showerror("Error de validación", str(exc))
            return

        nota = simpledialog.askstring(
            "Nueva versión", "Nota de la versión (opcional, ej. 'Ajuste proteína'):",
            parent=self)
        if nota is not None:
            nota = nota.strip() or None

        try:
            with Session(engine) as s:
                original = s.get(Producto, prod_id)
                if original is None:
                    messagebox.showerror("Error", "Producto no encontrado.")
                    return
                nombre_temporal = f"{original.nombre} [clonando #{prod_id}]"
                nueva = clonar_version(
                    s, original, nombre_temporal, nota=nota,
                    receta_override=self._prod_receta,
                    costos_override=self._prod_costos)
                s.flush()
                nueva.descripcion = campos["descripcion"]
                nueva.humedad_final = campos["humedad_final"]
                nueva.critico = campos["critico"]
                nueva.es_vendible = campos["es_vendible"]
                nueva.porcion_g = campos["porcion_g"]
                nueva.gramaje_g = campos["gramaje_g"]
                nueva.vida_util_dias_override = campos["vida_util_dias_override"]
                nueva.tipo_alimento = campos["tipo_alimento"]
                nueva.categoria_id = campos["categoria_id"]
                nueva.nombre = f"{campos['nombre']} — {nueva.etiqueta_version}"
                s.commit()
                nueva_id = nueva.id
                nombre_nueva = nueva.nombre
        except IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe un Producto con ese nombre.")
            return
        except Exception as exc:
            messagebox.showerror("Error inesperado", str(exc))
            return

        messagebox.showinfo(
            "✅ Nueva versión creada",
            f"'{nombre_nueva}' creada. La versión anterior y los productos que "
            f"ya la usan no se modificaron — repúntalos manualmente si corresponde.")
        self.mostrar_detalle_producto(nueva_id)

    def _ver_tabla_prod(self, prod_id):
        try:
            with Session(engine) as s:
                p = s.get(Producto, prod_id, options=self._selectinload_completo())
                if p is None:
                    messagebox.showerror("Error", "Producto no encontrado.")
                    return
                tabla_100g   = p.tabla_nutricional_100g()
                tabla_p      = p.tabla_nutricional_porcion()
                merma_pct    = p.merma() * 100.0
                factor       = p.factor_concentracion()
                costo        = p.costo_final_kg()
                nombre       = p.nombre
                porcion_g    = p.porcion_g
                critico      = p.critico
                critico_auto = p.critico_calculado()
                humedad_pct  = p.humedad_final * 100.0
                micros       = p.tabla_micronutrientes_filtrada()
                descs        = p.evaluar_descriptores_micronutrientes()
                cfg          = s.get(ConfiguracionGlobal, 1)
                ficha        = consolidar_etiquetado(
                    p, texto_trazas_planta=cfg.texto_trazas_planta if cfg else None)
                tipo_alimento_p = p.tipo_alimento

                cad_info = {"prod_id": prod_id}

            self._mostrar_toplevel_nutricional(
                f"Tabla Nutricional — {nombre}",
                nombre, tabla_100g, tabla_p, porcion_g, merma_pct, factor, costo,
                tipo_alimento=tipo_alimento_p,
                critico=critico, critico_auto=critico_auto,
                humedad_final_pct=humedad_pct, micronutrientes=micros,
                descriptores=descs, caducidad_info=cad_info, ficha=ficha)
            self.mostrar_detalle_producto(prod_id)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))

    # ══════════════════════════════════════════════════════════════════════════
    # NORMATIVAS
    # ══════════════════════════════════════════════════════════════════════════

    def mostrar_vista_normativas_vacia(self):
        """
        El árbol ya expone la carpeta "Normativas", pero el módulo de gestión
        (CRUD de normativas propias) todavía no existe — calcular_sellos()
        sigue viva y se usa igual dentro de la Tabla Nutricional. Esto es solo
        el placeholder de la carpeta en el explorador.
        """
        self.limpiar_pantalla()
        self._cabecera("Normativas", self.mostrar_menu_principal)
        frame = tk.Frame(self.container, bg=COLOR_BG)
        frame.pack(expand=True, fill="both")
        tk.Label(frame, text="📋", font=("Segoe UI", 40), bg=COLOR_BG).pack(pady=(60, 10))
        tk.Label(frame, text="Módulo de Normativas en desarrollo / Próximamente",
                 font=FONT_BOLD, bg=COLOR_BG, fg="#757575").pack()