"""
ExploradorMixin — el árbol principal (pantalla de inicio): Ingredientes,
Productos (Vendibles / Uso Interno / Borradores) y Normativas como carpetas
de un mismo árbol, con buscador en vivo y eliminación protegida.
"""

import tkinter as tk
from tkinter import ttk, messagebox
from sqlalchemy.orm import Session

from src.database import engine
from src.models.ingrediente import Ingrediente
from src.models.producto import Producto, RecetaIngrediente
from src.ui.estilos import COLOR_BG, COLOR_ACENTO, COLOR_PELIGRO, FONT_NORMAL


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
