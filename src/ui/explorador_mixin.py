"""
ExploradorMixin — el árbol principal (pantalla de inicio): Ingredientes,
Productos (Vendibles / Uso Interno / Borradores) y Normativas como carpetas
de un mismo árbol, con buscador en vivo y eliminación protegida.
"""

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from src.database import engine
from src.models.ingrediente import Ingrediente
from src.models.producto import Producto, RecetaIngrediente
from src.models.categoria import Categoria
from src.models.normativa import Normativa
from src.services import normativa_service
from src.ui.ayuda import AyudaContextual
from src.ui.estilos import COLOR_BG, COLOR_ACENTO, FONT_NORMAL


class ExploradorMixin:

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

        self._boton(barra, "⚙️ Configuración Global", self.mostrar_configuracion_global,
                    ancho=22).pack(side="left", padx=2)

        self._separador(self.container)

        frame_tree = tk.Frame(self.container, bg=COLOR_BG)
        frame_tree.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        AyudaContextual(
            frame_tree, self,
            "Clic derecho sobre carpetas o ítems para crear y administrar."
        ).pack(anchor="w", pady=(0, 4))
        frame_arbol = tk.Frame(frame_tree, bg=COLOR_BG)
        frame_arbol.pack(fill="both", expand=True)
        self._tree_explorador = ttk.Treeview(frame_arbol, show="tree", selectmode="browse")
        sb = ttk.Scrollbar(frame_arbol, orient="vertical", command=self._tree_explorador.yview)
        self._tree_explorador.configure(yscrollcommand=sb.set)
        self._tree_explorador.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._tree_explorador.bind("<<TreeviewSelect>>", self._on_seleccion_arbol)
        self._tree_explorador.bind("<Double-1>", self._on_abrir_arbol)
        self._tree_explorador.bind("<Return>", self._on_abrir_arbol)
        self._tree_explorador.bind("<Delete>", lambda e: self._eliminar_seleccionado())
        # <Button-3>: clic derecho estándar. <Button-2>/<Control-Button-1>:
        # compatibilidad con mouse de 2 botones y trackpad de macOS.
        self._tree_explorador.bind("<Button-3>", self._mostrar_menu_contextual_arbol)
        self._tree_explorador.bind("<Button-2>", self._mostrar_menu_contextual_arbol)
        self._tree_explorador.bind("<Control-Button-1>", self._mostrar_menu_contextual_arbol)

        self._poblar_arbol()

    def _poblar_arbol(self, filtro: str = ""):
        """
        Reconstruye el árbol completo. Con filtro, las carpetas que tengan
        coincidencias quedan expandidas automáticamente; sin filtro, el árbol
        arranca colapsado para no saturar la pantalla.
        """
        tree = self._tree_explorador
        tree.delete(*tree.get_children())
        # iid del árbol → (tipo, payload). Para "ingrediente"/"producto" el
        # payload es su id; para las carpetas de categoría es
        # {"cat_id", "nombre"} (cat_id=None → la pseudo-carpeta "Sin
        # Categoría"); para carpetas raíz y "normativas" es None. Usado por
        # _eliminar_seleccionado, _on_abrir_arbol y el menú contextual.
        self._tree_nodos: dict[str, tuple[str, object]] = {}
        nombre_a_id_categoria = self._mapa_categorias()
        f = filtro.strip().lower()

        nodo_ing = tree.insert("", "end", text="📦 Ingredientes", open=bool(f))
        self._tree_nodos[nodo_ing] = ("raiz_ingredientes", None)
        with Session(engine) as s:
            ings = [ing for ing in s.query(Ingrediente).order_by(Ingrediente.nombre).all()
                   if not f or f in ing.nombre.lower() or f in (ing.fabricante or "").lower()]
            for iid, ing in self._insertar_agrupado_por_categoria(
                    tree, nodo_ing, ings,
                    lambda i: f"{i.nombre} — {i.fabricante}", bool(f)):
                self._tree_nodos[iid] = ("ingrediente", ing.id)
        self._registrar_subcarpetas_categoria(
            tree, nodo_ing, "categoria_ingrediente", nombre_a_id_categoria)

        nodo_prod = tree.insert("", "end", text="🧪 Productos", open=bool(f))
        self._tree_nodos[nodo_prod] = ("raiz_productos", None)
        nodo_vend = tree.insert(nodo_prod, "end", text="✅ Productos Vendibles", open=bool(f))
        self._tree_nodos[nodo_vend] = ("raiz_productos_vendibles", None)
        nodo_interno = tree.insert(nodo_prod, "end", text="🔧 Preparaciones / Uso Interno",
                                   open=bool(f))
        self._tree_nodos[nodo_interno] = ("raiz_productos_internos", None)
        nodo_borradores = tree.insert(nodo_prod, "end", text="📝 Borradores", open=bool(f))
        self._tree_nodos[nodo_borradores] = ("raiz_productos_borradores", None)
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
        self._registrar_subcarpetas_categoria(
            tree, nodo_vend, "categoria_producto_vendible", nombre_a_id_categoria)
        self._registrar_subcarpetas_categoria(
            tree, nodo_interno, "categoria_producto_interno", nombre_a_id_categoria)
        self._registrar_subcarpetas_categoria(
            tree, nodo_borradores, "categoria_producto_borrador", nombre_a_id_categoria)

        nodo_norm = tree.insert("", "end", text="📋 Normativas", open=bool(f))
        self._tree_nodos[nodo_norm] = ("normativas", None)
        with Session(engine) as s:
            for n in s.query(Normativa).order_by(Normativa.pais, Normativa.nombre).all():
                if f and f not in n.nombre.lower() and f not in n.pais.lower():
                    continue
                iid = tree.insert(nodo_norm, "end", text=self._etiqueta_normativa(n))
                self._tree_nodos[iid] = ("normativa", n.id)

    def _etiqueta_normativa(self, n: "Normativa") -> str:
        base = f"{n.pais} - {n.nombre}"
        return f"★ {base} (Activa)" if n.es_activa else base

    def _registrar_subcarpetas_categoria(self, tree, nodo_padre, kind_prefix,
                                         nombre_a_id: dict[str, int | None]) -> None:
        """
        Registra en self._tree_nodos las subcarpetas de categoría que
        _insertar_agrupado_por_categoria acaba de insertar bajo `nodo_padre`
        (las identifica por su texto "📁 Nombre") — necesario para que el
        menú contextual sepa a qué categoría real corresponde cada una.
        "Sin Categoría" (la pseudo-carpeta de _insertar_agrupado_por_categoria,
        no la misma cadena que el combo SIN_CATEGORIA) queda con cat_id=None.
        """
        for iid in tree.get_children(nodo_padre):
            texto = tree.item(iid, "text")
            if not texto.startswith("📁 "):
                continue
            nombre_cat = texto[2:].strip()
            cat_id = None if nombre_cat == "Sin Categoría" else nombre_a_id.get(nombre_cat)
            self._tree_nodos[iid] = (kind_prefix, {"cat_id": cat_id, "nombre": nombre_cat})

    def _filtrar_arbol(self, event=None):
        self._poblar_arbol(self._e_buscar_arbol.get())

    def _clave_estable_nodo(self, iid: str) -> tuple:
        """
        Identidad de un nodo que sobrevive a un _poblar_arbol() (los iids se
        regeneran siempre) y a renombrar su categoría (el texto cambia, el
        cat_id no) — usada por _capturar_expandidos/_restaurar_expandidos.
        """
        kind, payload = self._tree_nodos.get(iid, ("carpeta", None))
        if kind.startswith("categoria_") and isinstance(payload, dict):
            return (kind, payload.get("cat_id"))
        return ("texto", self._tree_explorador.item(iid, "text"))

    def _capturar_expandidos(self) -> set[tuple]:
        tree = self._tree_explorador

        def _recorrer(iid, ruta, acc):
            if tree.item(iid, "open"):
                acc.add(ruta)
            for hijo in tree.get_children(iid):
                _recorrer(hijo, ruta + (self._clave_estable_nodo(hijo),), acc)

        acc: set[tuple] = set()
        for raiz in tree.get_children(""):
            _recorrer(raiz, (self._clave_estable_nodo(raiz),), acc)
        return acc

    def _restaurar_expandidos(self, expandidos: set[tuple]) -> None:
        tree = self._tree_explorador

        def _recorrer(iid, ruta):
            if ruta in expandidos:
                tree.item(iid, open=True)
            for hijo in tree.get_children(iid):
                _recorrer(hijo, ruta + (self._clave_estable_nodo(hijo),))

        for raiz in tree.get_children(""):
            _recorrer(raiz, (self._clave_estable_nodo(raiz),))

    def _poblar_arbol_preservando_expansion(self) -> None:
        """Como _poblar_arbol(), pero sin colapsar las carpetas que el
        usuario ya tenía abiertas — para refrescar tras crear/renombrar/
        eliminar una categoría desde el menú contextual sin reordenar la
        vista bajo sus pies."""
        filtro = self._e_buscar_arbol.get()
        expandidos = self._capturar_expandidos()
        self._poblar_arbol(filtro)
        self._restaurar_expandidos(expandidos)

    def _abrir_gestor_categorias_desde_arbol(self):
        self.mostrar_gestor_categorias()
        self._poblar_arbol_preservando_expansion()

    def _on_seleccion_arbol(self, event=None):
        """
        Guarda qué quedó seleccionado — el botón Eliminar lo usa. Para
        Normativas (la carpeta raíz o una normativa puntual) navega de una
        vez con un solo clic: a diferencia de Ingredientes/Productos, no
        hay nada más que hacer sobre ese nodo salvo abrir su gestión.
        """
        sel = self._tree_explorador.selection()
        self._seleccion_actual = (self._tree_nodos.get(sel[0], ("carpeta", None))
                                  if sel else None)
        if self._seleccion_actual and self._seleccion_actual[0] in ("normativas", "normativa"):
            kind, id_ = self._seleccion_actual
            self.mostrar_gestor_normativas(id_ if kind == "normativa" else None)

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
        elif kind in ("normativas", "normativa"):
            self.mostrar_gestor_normativas(id_ if kind == "normativa" else None)

    def _eliminar_seleccionado(self):
        """
        Tecla Supr sobre el árbol y "🗑️ Eliminar"/"🗑️ Eliminar Categoría" del
        menú contextual: borra lo que esté seleccionado — Ingrediente,
        Producto o una Categoría real (no la pseudo-carpeta "Sin
        Categoría"). Un Ingrediente usado en alguna receta (Producto o
        Borrador) no se puede eliminar — se bloquea con aviso en vez de
        dejar referencias rotas (la FK es RESTRICT, pero SQLite no la
        aplica en este motor sin PRAGMA foreign_keys).
        """
        sel = self._seleccion_actual
        if not sel:
            messagebox.showinfo(
                "Eliminar",
                "Selecciona un Ingrediente, Producto o Categoría en el árbol primero.")
            return
        kind, payload = sel

        if kind.startswith("categoria_"):
            cat_id = payload["cat_id"] if isinstance(payload, dict) else None
            if cat_id is None:
                messagebox.showinfo(
                    "Eliminar", "\"Sin Categoría\" no es una categoría real; no se puede eliminar.")
                return
            if self._categoria_eliminar(cat_id):
                self._seleccion_actual = None
                self._poblar_arbol_preservando_expansion()
            return

        if kind not in ("ingrediente", "producto"):
            messagebox.showinfo(
                "Eliminar",
                "Selecciona un Ingrediente, Producto o Categoría en el árbol primero.")
            return
        id_ = payload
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
    # MENÚ CONTEXTUAL (clic derecho) — reemplaza los botones de creación/
    # gestión que vivían en la barra superior. Los formularios y el modal de
    # categorías son exactamente los mismos de siempre (mostrar_formulario,
    # mostrar_formulario_producto, mostrar_gestor_categorias, _categoria_*);
    # esto solo decide CUÁLES ofrecer según el nodo bajo el cursor y los
    # preselecciona (categoría / es_vendible) antes de abrirlos.
    # ══════════════════════════════════════════════════════════════════════════

    def _mostrar_menu_contextual_arbol(self, event):
        tree = self._tree_explorador
        iid = tree.identify_row(event.y)
        if iid:
            tree.selection_set(iid)
            tree.focus(iid)
            kind, payload = self._tree_nodos.get(iid, ("carpeta", None))
        else:
            kind, payload = "vacio", None

        menu = tk.Menu(self, tearoff=0)

        if kind == "raiz_ingredientes":
            menu.add_command(label="➕ Nuevo Ingrediente",
                             command=self._ctx_nuevo_ingrediente)
            menu.add_separator()
            menu.add_command(label="📁 Administrar Categorías...",
                             command=self._abrir_gestor_categorias_desde_arbol)

        elif kind in ("raiz_productos", "raiz_productos_vendibles",
                     "raiz_productos_internos", "raiz_productos_borradores"):
            vendible = {"raiz_productos_vendibles": True,
                       "raiz_productos_internos": False}.get(kind)
            menu.add_command(
                label="➕ Nuevo Producto",
                command=lambda: self._ctx_nuevo_producto(es_vendible=vendible))
            menu.add_separator()
            menu.add_command(label="📁 Administrar Categorías...",
                             command=self._abrir_gestor_categorias_desde_arbol)

        elif kind == "categoria_ingrediente":
            cat_id, nombre = payload["cat_id"], payload["nombre"]
            menu.add_command(
                label="➕ Nuevo Ingrediente aquí",
                command=lambda: self._ctx_nuevo_ingrediente(
                    categoria_nombre=None if cat_id is None else nombre))
            menu.add_separator()
            if cat_id is not None:
                menu.add_command(label="✎ Renombrar Categoría",
                                 command=lambda: self._ctx_renombrar_categoria(cat_id))
                menu.add_command(label="🗑️ Eliminar Categoría",
                                 command=lambda: self._ctx_eliminar_categoria(cat_id))
            menu.add_command(label="📁 Administrar Categorías...",
                             command=self._abrir_gestor_categorias_desde_arbol)

        elif kind in ("categoria_producto_vendible", "categoria_producto_interno",
                     "categoria_producto_borrador"):
            cat_id, nombre = payload["cat_id"], payload["nombre"]
            vendible = {"categoria_producto_vendible": True,
                       "categoria_producto_interno": False}.get(kind)
            menu.add_command(
                label="➕ Nuevo Producto aquí",
                command=lambda: self._ctx_nuevo_producto(
                    es_vendible=vendible,
                    categoria_nombre=None if cat_id is None else nombre))
            menu.add_separator()
            if cat_id is not None:
                menu.add_command(label="✎ Renombrar Categoría",
                                 command=lambda: self._ctx_renombrar_categoria(cat_id))
                menu.add_command(label="🗑️ Eliminar Categoría",
                                 command=lambda: self._ctx_eliminar_categoria(cat_id))
            menu.add_command(label="📁 Administrar Categorías...",
                             command=self._abrir_gestor_categorias_desde_arbol)

        elif kind == "ingrediente":
            ing_id = payload
            menu.add_command(label="👁 Ver detalle",
                             command=lambda: self.mostrar_detalle_ingrediente(ing_id))
            menu.add_command(
                label="➕ Nuevo Ingrediente",
                command=lambda: self._ctx_nuevo_ingrediente(
                    categoria_nombre=self._nombre_categoria_de("ingrediente", ing_id)))
            menu.add_separator()
            menu.add_command(label="🗑️ Eliminar",
                             command=lambda: self._ctx_eliminar("ingrediente", ing_id))

        elif kind == "producto":
            prod_id = payload
            menu.add_command(label="👁 Ver detalle",
                             command=lambda: self.mostrar_detalle_producto(prod_id))
            menu.add_command(
                label="➕ Nuevo Producto",
                command=lambda: self._ctx_nuevo_producto(
                    categoria_nombre=self._nombre_categoria_de("producto", prod_id)))
            menu.add_separator()
            menu.add_command(label="🗑️ Eliminar",
                             command=lambda: self._ctx_eliminar("producto", prod_id))

        elif kind == "vacio":
            menu.add_command(label="➕ Nuevo Ingrediente",
                             command=self._ctx_nuevo_ingrediente)
            menu.add_command(label="➕ Nuevo Producto",
                             command=self._ctx_nuevo_producto)
            menu.add_separator()
            menu.add_command(label="📁 Administrar Categorías...",
                             command=self._abrir_gestor_categorias_desde_arbol)

        elif kind == "normativas":
            # Sin una normativa puntual bajo el cursor, "Establecer activa"/
            # "Eliminar" no tienen sobre qué actuar — clonar sí: parte de
            # la activa por defecto, como punto de partida razonable.
            menu.add_command(label="⎘ Clonar normativa activa...",
                             command=self._ctx_clonar_normativa_activa)
            menu.add_separator()
            menu.add_command(label="⚙️ Administrar Normativas",
                             command=lambda: self.mostrar_gestor_normativas(None))

        elif kind == "normativa":
            norm_id = payload
            with Session(engine) as s:
                n = s.get(Normativa, norm_id)
                es_sistema = n.es_sistema if n else False
                es_activa = n.es_activa if n else False
            menu.add_command(label="⎘ Clonar normativa",
                             command=lambda: self._ctx_clonar_normativa(norm_id))
            if not es_activa:
                menu.add_command(
                    label="★ Establecer como activa global",
                    command=lambda: self._ctx_activar_normativa(norm_id)
                    and self._poblar_arbol_preservando_expansion())
            menu.add_separator()
            if not es_sistema:
                menu.add_command(
                    label="🗑️ Eliminar",
                    command=lambda: self._ctx_eliminar_normativa(norm_id)
                    and self._poblar_arbol_preservando_expansion())
            menu.add_command(label="⚙️ Administrar Normativas",
                             command=lambda: self.mostrar_gestor_normativas(norm_id))

        else:
            return   # nodo sin menú contextual propio (p.ej. "carpeta" genérica)

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _ctx_nuevo_ingrediente(self, categoria_nombre: str | None = None):
        """Abre el formulario de siempre y, si corresponde, preselecciona
        la categoría — mostrar_formulario() no se toca para nada."""
        self.mostrar_formulario("crear_nuevo")
        if categoria_nombre:
            self._categoria_var.set(categoria_nombre)

    def _ctx_nuevo_producto(self, es_vendible: bool | None = None,
                            categoria_nombre: str | None = None):
        """Igual que arriba, con mostrar_formulario_producto()."""
        self.mostrar_formulario_producto("crear")
        if es_vendible is not None:
            self._vendible_var.set(es_vendible)
        if categoria_nombre:
            self._prod_categoria_var.set(categoria_nombre)

    def _ctx_eliminar(self, kind: str, id_: int):
        """Reutiliza exactamente la validación/confirmación de siempre."""
        self._seleccion_actual = (kind, id_)
        self._eliminar_seleccionado()

    def _ctx_renombrar_categoria(self, cat_id: int):
        with Session(engine) as s:
            cat = s.get(Categoria, cat_id)
            if cat is None:
                return
            actual = cat.nombre
        nuevo = simpledialog.askstring("Renombrar categoría", "Nuevo nombre:",
                                       initialvalue=actual, parent=self)
        if nuevo is None:
            return
        if self._categoria_renombrar(cat_id, nuevo):
            self._poblar_arbol_preservando_expansion()

    def _ctx_eliminar_categoria(self, cat_id: int):
        if self._categoria_eliminar(cat_id):
            self._poblar_arbol_preservando_expansion()

    def _dialogo_datos_normativa(self, titulo: str = "Clonar normativa",
                                 texto_boton: str = "⎘ Clonar",
                                 codigo_sugerido: str = "", nombre_sugerido: str = "",
                                 pais_sugerido: str = "") -> tuple[str, str, str] | None:
        """
        Modal compacto para pedir/confirmar código/nombre/país de una
        normativa — simpledialog solo pide un campo a la vez, y aquí hacen
        falta tres. Lo usan tanto "Clonar" (los tres campos sugeridos
        vacíos salvo el país) como "Importar JSON" (los tres ya vienen
        sugeridos desde el archivo, por si hay que ajustarlos para evitar
        un código duplicado). Retorna (codigo, nombre, pais) o None si se
        cancela.
        """
        ventana = tk.Toplevel(self)
        ventana.title(titulo)
        ventana.config(bg=COLOR_BG)
        ventana.transient(self)
        ventana.wait_visibility()
        ventana.grab_set()
        ventana.geometry("420x220")

        campos = {}
        for clave, etiqueta, sugerido in (
                ("codigo", "Código único:", codigo_sugerido),
                ("nombre", "Nombre:", nombre_sugerido),
                ("pais", "País:", pais_sugerido)):
            tk.Label(ventana, text=etiqueta, font=FONT_NORMAL, bg=COLOR_BG).pack(
                anchor="w", padx=15, pady=(10, 0))
            e = tk.Entry(ventana, font=FONT_NORMAL, relief="solid", bd=1)
            if sugerido:
                e.insert(0, sugerido)
            e.pack(fill="x", padx=15)
            campos[clave] = e
        campos["codigo"].focus_set()

        resultado: dict[str, tuple[str, str, str] | None] = {"valor": None}

        def _confirmar():
            valores = {k: e.get().strip() for k, e in campos.items()}
            if not all(valores.values()):
                messagebox.showerror("Error de validación",
                                     "Código, nombre y país no pueden quedar vacíos.",
                                     parent=ventana)
                return
            resultado["valor"] = (valores["codigo"], valores["nombre"], valores["pais"])
            ventana.destroy()

        fila = tk.Frame(ventana, bg=COLOR_BG)
        fila.pack(pady=16)
        self._boton(fila, "Cancelar", ventana.destroy, ancho=12).pack(side="left", padx=4)
        self._boton(fila, texto_boton, _confirmar, color_bg=COLOR_ACENTO,
                    color_fg="white", ancho=14).pack(side="left", padx=4)

        self.wait_window(ventana)
        return resultado["valor"]

    def _clonar_normativa_con_dialogo(self, origen_id: int, pais_sugerido: str = "") -> None:
        datos = self._dialogo_datos_normativa(pais_sugerido=pais_sugerido)
        if datos is None:
            return
        codigo, nombre, pais = datos
        try:
            with Session(engine) as s:
                nueva = normativa_service.clonar_normativa(s, origen_id, codigo, nombre, pais)
                s.commit()
                nueva_id = nueva.id
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return
        except IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe una normativa con ese código.")
            return
        messagebox.showinfo("✅ Clonada", f"Normativa '{nombre}' creada a partir de la seleccionada.")
        self.mostrar_gestor_normativas(nueva_id)

    def _ctx_clonar_normativa_activa(self) -> None:
        with Session(engine) as s:
            activa = s.query(Normativa).filter_by(es_activa=True).first()
            if activa is None:
                messagebox.showinfo("Clonar", "No hay ninguna normativa activa para clonar.")
                return
            origen_id, pais = activa.id, activa.pais
        self._clonar_normativa_con_dialogo(origen_id, pais)

    def _ctx_clonar_normativa(self, normativa_id: int) -> None:
        with Session(engine) as s:
            n = s.get(Normativa, normativa_id)
            if n is None:
                return
            pais = n.pais
        self._clonar_normativa_con_dialogo(normativa_id, pais)

    def _ctx_activar_normativa(self, normativa_id: int) -> bool:
        """
        Solo la operación + el error — a propósito no refresca ninguna
        pantalla: se usa tanto desde el árbol del explorador (que refresca
        con _poblar_arbol_preservando_expansion) como desde el editor de
        Normativas (que refresca con on_recargar); cada llamador decide.
        Retorna True si se aplicó.
        """
        try:
            with Session(engine) as s:
                normativa_service.establecer_activa(s, normativa_id)
                s.commit()
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return False
        return True

    def _ctx_eliminar_normativa(self, normativa_id: int) -> bool:
        """Misma idea que _ctx_activar_normativa: ni refresca ni navega,
        solo confirma + ejecuta. Retorna True si se eliminó."""
        with Session(engine) as s:
            n = s.get(Normativa, normativa_id)
            if n is None:
                return False
            nombre = n.nombre
        if not messagebox.askyesno(
                "Confirmar eliminación",
                f"¿Eliminar la normativa '{nombre}'?\n\nLos productos que la tengan asignada "
                "volverán a usar la normativa global activa. Esta acción es irreversible."):
            return False
        try:
            with Session(engine) as s:
                normativa_service.eliminar_normativa(s, normativa_id)
                s.commit()
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return False
        return True

    def _nombre_categoria_de(self, tipo: str, id_: int) -> str | None:
        """Nombre de la categoría de un Ingrediente/Producto ya guardado, o
        None si no tiene (el llamador lo interpreta como "no preseleccionar
        nada", que ya es el default de ambos formularios)."""
        modelo = Ingrediente if tipo == "ingrediente" else Producto
        with Session(engine) as s:
            obj = s.get(modelo, id_)
            return obj.categoria.nombre if (obj and obj.categoria) else None
