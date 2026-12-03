"""
ProductoMixin — Vista de Detalle y Editor de Producto completos: versiones
(renombrar/eliminar/extraer como nuevo), el editor con matriz de aporte
nutricional en vivo, Solver/Buscar Objetivo, Deshacer/Rehacer, costos en
cascada, recetas anidadas, borradores y guardado (definitivo / nueva
versión).
"""

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.exc import IntegrityError

from src.database import engine
from src.models.ingrediente import Ingrediente
from src.models.producto import (Producto, RecetaIngrediente, RecetaProducto,
                                  CostoOperativo, ETIQUETAS_NUTRIENTES,
                                  TIPOS_ALIMENTO, clonar_version, arbol_contiene)
from src.models.micronutriente import ProductoMicronutriente
from src.models.configuracion import ConfiguracionGlobal
from src.services import producto_service
from src.etiquetado import consolidar_etiquetado
from src.utils.matriz_nutricional import (construir_arbol_matriz, rebalancear_grupo,
                                          buscar_objetivo, cargar_datos, _receta_directa)
from src.ui.matriz_widget import MatrizNutricional
from src.ui.ayuda import AyudaContextual
from src.ui.placeholder import EntryConPlaceholder
from src.ui.estilos import (COLOR_BG, COLOR_ACENTO, COLOR_PELIGRO, COLOR_EXITO,
                            COLOR_TEXTO, COLOR_WARN, FONT_NORMAL, FONT_PEQUEÑA, FONT_BOLD,
                            SIN_CATEGORIA, USAR_NORMATIVA_ACTIVA, UNIDAD_ETIQUETA)


class ProductoMixin:

    # Badges que distinguen el origen de cada componente de receta.
    BADGE_ING  = "[Ingrediente]"
    BADGE_PROD = "[Producto]"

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
                nueva = producto_service.extraer_como_producto_nuevo(s, prod_id, nombre_nuevo)
                s.commit()
                nueva_id = nueva.id
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return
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
                lf_m, self, on_toggle=_toggle_matriz_detalle,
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
        self.mapa_normativas: dict[str, int | None] = {}
        self._prod_normativa_var = tk.StringVar(value=USAR_NORMATIVA_ACTIVA)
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
            ("humedad_final", "Humedad final (%):"),
            ("densidad",      "Densidad (g/ml) — vacío si es sólido:"),
        ]
        campos.extend([
            ("porcion_g",     "Porción (g):"),
            ("gramaje_g",     "Gramaje empaque (g):"),
        ])
        campos.append((
            "vida_util_dias_override",
            self._etiqueta_vida_util(self._unidad_vida_util, manual=True) + ":"))
        # Las trazas de contaminación cruzada ya no se declaran por producto
        # individual — dependen de las líneas compartidas de la planta
        # completa. Se configuran una sola vez en Configuración Global.

        # Ejemplos de cómo rellenar, como placeholder gris dentro del propio
        # campo (ver src.ui.placeholder) en vez de texto fijo en la etiqueta
        # — nunca cuentan como valor real: .get() los ve como campo vacío.
        ejemplos = {"humedad_final": "3.0", "porcion_g": "25", "gramaje_g": "200"}
        for key, label in campos:
            row = tk.Frame(lf1, bg=COLOR_BG)
            row.pack(fill="x", padx=8, pady=3)
            tk.Label(row, text=label, font=FONT_NORMAL, bg=COLOR_BG,
                     width=28, anchor="w").pack(side="left")
            if key in ejemplos:
                e = EntryConPlaceholder(row, ejemplos[key], color_normal=COLOR_TEXTO,
                                       font=FONT_NORMAL, relief="solid", bd=1)
            else:
                e = tk.Entry(row, font=FONT_NORMAL, relief="solid", bd=1)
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

        # Normativa/país de etiquetado — None (el centinela USAR_NORMATIVA_ACTIVA)
        # significa "usa la normativa global activa", no "sin normativa".
        row_norm = tk.Frame(lf1, bg=COLOR_BG)
        row_norm.pack(fill="x", padx=8, pady=3)
        tk.Label(row_norm, text="Normativa / País:", font=FONT_NORMAL, bg=COLOR_BG,
                 width=28, anchor="w").pack(side="left")
        self.mapa_normativas = self._mapa_normativas()
        self._prod_combo_normativa = ttk.Combobox(
            row_norm, textvariable=self._prod_normativa_var, values=list(self.mapa_normativas),
            state="readonly", font=FONT_NORMAL, width=28)
        self._prod_combo_normativa.pack(side="left", padx=(0, 4))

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
            lf_m, self, on_toggle=self._prod_toggle_matriz,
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
            "normativa": self._prod_normativa_var.get(),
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
        self._prod_normativa_var.set(snap["normativa"])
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
            self._prod_entries["humedad_final"].delete(0, tk.END)
            self._prod_entries["humedad_final"].insert(0, str(round(p.humedad_final * 100.0, 6)))
            if p.densidad is not None:
                self._prod_entries["densidad"].insert(0, str(p.densidad))
            self._critico_var.set(p.critico)
            self._vendible_var.set(p.es_vendible)
            self._tipo_alimento_var.set(p.tipo_alimento)
            self._tipo_alimento_anterior = p.tipo_alimento
            self._prod_categoria_var.set(p.categoria.nombre if p.categoria else SIN_CATEGORIA)
            self._prod_normativa_var.set(
                self._etiqueta_normativa(p.normativa) if p.normativa else USAR_NORMATIVA_ACTIVA)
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
            "normativa_id": self.mapa_normativas.get(self._prod_normativa_var.get()),
            "densidad": _num("densidad", None),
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
                modo_svc = "crear" if (modo == "crear" and prod_id is None) else "editar"
                p = producto_service.crear_o_actualizar_producto(
                    s, modo_svc, prod_id, campos, self._prod_receta, self._prod_costos,
                    es_borrador=True)
                s.commit()
                nuevo_id = p.id
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return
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
            normativa_id = campos["normativa_id"]
            densidad = campos["densidad"]

            campos = {"nombre": nombre, "descripcion": desc, "humedad_final": humedad_f,
                     "critico": critico, "es_vendible": vendible, "porcion_g": porcion_g,
                     "gramaje_g": gramaje_g, "vida_util_dias_override": vida_util_ov,
                     "tipo_alimento": tipo_alimento, "categoria_id": categoria_id,
                     "normativa_id": normativa_id, "densidad": densidad}

            with Session(engine) as s:
                # Recetas anidadas elegidas como "clonar": se resuelven ANTES
                # de construir la receta de este producto, de la más profunda
                # a la más superficial, para que un padre clonado ya apunte a
                # los clones de SUS propios hijos si también se clonaron.
                orden_profundidad = sorted(sub_ids_a_clonar,
                                          key=self._prod_profundidad_de, reverse=True)
                repuntes = producto_service.clonar_sub_productos_anidados(
                    s, sub_ids_a_clonar, orden_profundidad, self._prod_recetas_anidadas)
                for sub_id, nuevo_id in repuntes.items():
                    self._prod_repuntar_referencias(sub_id, nuevo_id)

                # Guardado definitivo: si venía de "Guardar borrador", deja
                # de serlo — ya cumplió nombre + receta + 100%.
                p = producto_service.crear_o_actualizar_producto(
                    s, modo, prod_id, campos, self._prod_receta, self._prod_costos,
                    es_borrador=False)

                # Recetas anidadas donde se eligió "modificar la existente"
                # (en vez de clonar): se persisten en SU PROPIO Producto, no
                # en este, y SÍ afectan a cualquier otro producto que la use.
                producto_service.propagar_recetas_anidadas_modificadas(
                    s, sub_ids_a_modificar, self._prod_recetas_anidadas)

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
                nueva = producto_service.guardar_como_nueva_version(
                    s, prod_id, campos, self._prod_receta, self._prod_costos, nota)
                s.commit()
                nueva_id = nueva.id
                nombre_nueva = nueva.nombre
        except ValueError as exc:
            messagebox.showerror("Error", str(exc))
            return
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
