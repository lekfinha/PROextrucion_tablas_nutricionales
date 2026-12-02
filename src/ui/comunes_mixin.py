"""
ComunesMixin — utilidades genéricas de interfaz usadas por el resto de los
mixins de AppNutricion: botones/cabecera/scroll estándar, el combobox
buscable, los menús contextuales de componente, el selector de reemplazo en
árbol ("Permutar componente"), diálogos modales reutilizables, categorías y
Configuración Global.

No tiene estado propio — todo vive en self (AppNutricion), este módulo solo
aporta los métodos. Ver src/ui/app.py para cómo se compone.
"""

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from src.database import engine
from src.models.ingrediente import Ingrediente
from src.models.producto import Producto
from src.models.categoria import Categoria
from src.models.normativa import Normativa
from src.models.configuracion import ConfiguracionGlobal, UNIDADES_VIDA_UTIL
from src.etiquetado import DECLARABLES, TIPO_ALERGENO
from src.ui.ayuda import AyudaContextual
from src.ui.estilos import (COLOR_BG, COLOR_ACENTO, COLOR_PELIGRO, COLOR_EXITO,
                            COLOR_TEXTO, FONT_TITULO, FONT_NORMAL, FONT_PEQUEÑA,
                            FONT_BOLD, SIN_CATEGORIA, USAR_NORMATIVA_ACTIVA,
                            UNIDAD_ETIQUETA, UNIDAD_DIVISOR)


class ComunesMixin:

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

    def _mapa_normativas(self) -> dict[str, int | None]:
        """{etiqueta: id} para el selector de Normativa/País de Producto —
        siempre empieza con el centinela USAR_NORMATIVA_ACTIVA -> None
        (Producto.normativa_id = None, no "sin normativa")."""
        with Session(engine) as s:
            normativas = s.query(Normativa).order_by(Normativa.pais, Normativa.nombre).all()
        mapa: dict[str, int | None] = {USAR_NORMATIVA_ACTIVA: None}
        mapa.update({self._etiqueta_normativa(n): n.id for n in normativas})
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

        def _toggle_ayudas():
            # Este ajuste se aplica y persiste al tocar el checkbox, sin
            # esperar a "Guardar Configuración" — es solo una preferencia
            # de pantalla, no tiene sentido que dependa de guardar todo el
            # resto del formulario (y así "aplica de inmediato... sin
            # reiniciar" es literal: ni reiniciar NI guardar lo demás).
            with Session(engine) as s:
                cfg_db = s.get(ConfiguracionGlobal, 1)
                if cfg_db is None:
                    cfg_db = ConfiguracionGlobal(id=1)
                    s.add(cfg_db)
                cfg_db.mostrar_ayudas = var_mostrar_ayudas.get()
                s.commit()
            self._actualizar_ayudas_global()

        tk.Checkbutton(lf_ayudas,
                       text="  Mostrar textos de ayuda desplegados en los formularios",
                       variable=var_mostrar_ayudas, command=_toggle_ayudas,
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
