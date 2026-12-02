"""
NormativaMixin — Gestión de Normativas: lista + editor dual (formulario
visual guiado / JSON crudo) para el perfil de una Normativa (ver
src.normativas.PERFIL_CL_RSA para los 8 bloques del esquema).

La orquestación (clonar/activar/eliminar/validar) vive en
src.services.normativa_service — este módulo solo conecta los widgets.
"""

from __future__ import annotations

import json

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from src.database import engine
from src.models.normativa import Normativa
from src.services import normativa_service
from src.ui.estilos import (COLOR_BG, COLOR_ACENTO, COLOR_PELIGRO, COLOR_EXITO,
                            COLOR_TEXTO, COLOR_WARN, FONT_TITULO, FONT_NORMAL,
                            FONT_PEQUEÑA, FONT_BOLD)


class NormativaMixin:

    def mostrar_gestor_normativas(self, normativa_id: int | None = None):
        """
        Pantalla completa: lista de normativas a la izquierda, editor dual
        (Visual / JSON) de la seleccionada a la derecha. `normativa_id=None`
        abre con la normativa global activa preseleccionada.
        """
        self.limpiar_pantalla()
        with Session(engine) as s:
            normativas = s.query(Normativa).order_by(Normativa.pais, Normativa.nombre).all()
            if not normativas:
                messagebox.showerror("Error", "No hay ninguna normativa registrada.")
                self.mostrar_menu_principal()
                return
            if normativa_id is None:
                activa = next((n for n in normativas if n.es_activa), normativas[0])
                normativa_id = activa.id
            ids_validos = {n.id for n in normativas}
            if normativa_id not in ids_validos:
                normativa_id = normativas[0].id

        self._cabecera("Gestión de Normativas", self.mostrar_menu_principal)

        cuerpo = tk.Frame(self.container, bg=COLOR_BG)
        cuerpo.pack(fill="both", expand=True, padx=15, pady=(4, 12))

        # ── Columna izquierda: lista de normativas ──────────────────────────
        frame_lista = tk.Frame(cuerpo, bg=COLOR_BG)
        frame_lista.pack(side="left", fill="y", padx=(0, 12))
        tk.Label(frame_lista, text="Normativas", font=FONT_BOLD, bg=COLOR_BG).pack(anchor="w")
        tree_norm = ttk.Treeview(frame_lista, show="tree", selectmode="browse", height=20)
        tree_norm.column("#0", width=240)
        tree_norm.pack(fill="y", expand=True)
        self._boton(frame_lista, "⎘ Clonar normativa activa...",
                   self._ctx_clonar_normativa_activa, ancho=28).pack(pady=(8, 0))
        self._boton(frame_lista, "📥 Importar JSON...",
                   lambda: self._importar_normativa_json(_on_recargar), ancho=28).pack(pady=(4, 0))

        # ── Columna derecha: editor de la normativa seleccionada ───────────
        frame_editor = tk.Frame(cuerpo, bg=COLOR_BG)
        frame_editor.pack(side="left", fill="both", expand=True)

        mapa_filas: dict[str, int] = {}
        # id mostrado actualmente en el editor — selection_set() dispara
        # <<TreeviewSelect>> de forma diferida (en el próximo paso del
        # event loop, no al instante), así que unbind/rebind alrededor de
        # la llamada NO alcanza a evitarlo. Lo que sí lo evita es comparar
        # contra este id: si ya es el que se está mostrando, no hay nada
        # que recargar — sin este corte, cada reconstrucción reselecciona
        # su propia fila y se repuebla a sí misma sin parar nunca.
        id_mostrado: dict[str, int | None] = {"valor": None}

        def _refrescar_lista(seleccionar_id: int) -> None:
            nonlocal mapa_filas
            tree_norm.delete(*tree_norm.get_children())
            mapa: dict[str, int] = {}
            with Session(engine) as s:
                for n in s.query(Normativa).order_by(Normativa.pais, Normativa.nombre).all():
                    iid = tree_norm.insert("", "end", text=self._etiqueta_normativa(n))
                    mapa[iid] = n.id
                    if n.id == seleccionar_id:
                        tree_norm.selection_set(iid)
                        tree_norm.see(iid)
            mapa_filas = mapa

        def _on_recargar(nuevo_id: int) -> None:
            id_mostrado["valor"] = nuevo_id
            _refrescar_lista(nuevo_id)
            self._construir_editor_normativa(frame_editor, nuevo_id, _on_recargar)

        def _on_seleccion(_event=None):
            sel = tree_norm.selection()
            if not sel or sel[0] not in mapa_filas:
                return
            elegido = mapa_filas[sel[0]]
            if elegido != id_mostrado["valor"]:
                _on_recargar(elegido)

        tree_norm.bind("<<TreeviewSelect>>", _on_seleccion)
        _on_recargar(normativa_id)

    # ══════════════════════════════════════════════════════════════════════════
    # Exportar / Importar perfil (.json) — el archivo trae codigo/nombre/
    # pais/descripcion junto al configuracion_json, para que sea
    # autocontenido (crear una normativa nueva a partir de él no depende de
    # ninguna otra fila de la base).
    # ══════════════════════════════════════════════════════════════════════════

    def _exportar_normativa_json(self, normativa_id: int) -> None:
        with Session(engine) as s:
            n = s.get(Normativa, normativa_id)
            if n is None:
                return
            try:
                perfil = json.loads(n.configuracion_json)
            except json.JSONDecodeError:
                messagebox.showerror(
                    "Error", "El configuracion_json guardado no es JSON válido.")
                return
            datos_exportar = {"codigo": n.codigo, "nombre": n.nombre, "pais": n.pais,
                              "descripcion": n.descripcion, "configuracion_json": perfil}

        ruta = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("JSON", "*.json")],
            initialfile=f"{datos_exportar['codigo']}.json")
        if not ruta:
            return
        try:
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump(datos_exportar, f, indent=2, ensure_ascii=False)
        except OSError as exc:
            messagebox.showerror("Error al exportar", str(exc))
            return
        messagebox.showinfo("✅ Exportado", f"Normativa exportada a:\n{ruta}")

    def _importar_normativa_json(self, on_creada) -> None:
        """
        `on_creada(nueva_id)`: callback para refrescar la pantalla que
        llama (la lista + el editor de mostrar_gestor_normativas), igual
        que _on_recargar.
        """
        ruta = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not ruta:
            return
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                datos = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            messagebox.showerror("Error al importar", f"No se pudo leer el archivo:\n{exc}")
            return
        if not isinstance(datos, dict) or "configuracion_json" not in datos:
            messagebox.showerror(
                "Error al importar",
                "El archivo no tiene el formato esperado — falta la clave "
                "'configuracion_json' (¿es una exportación de este sistema?).")
            return

        cfg = datos["configuracion_json"]
        texto_cfg = json.dumps(cfg) if isinstance(cfg, dict) else str(cfg)
        try:
            perfil_validado = normativa_service.validar_configuracion_json(texto_cfg)
        except ValueError as exc:
            messagebox.showerror("Perfil inválido", str(exc))
            return

        meta = perfil_validado.get("metadata", {})
        codigo_sugerido = str(datos.get("codigo") or meta.get("codigo") or "").strip()
        nombre_sugerido = str(datos.get("nombre") or meta.get("nombre") or "").strip()
        pais_sugerido = str(datos.get("pais") or meta.get("pais") or "").strip()
        descripcion = datos.get("descripcion")

        with Session(engine) as s:
            colisiona = (s.query(Normativa).filter_by(codigo=codigo_sugerido).first()
                        is not None) if codigo_sugerido else False
        if colisiona:
            codigo_sugerido = f"{codigo_sugerido}_IMPORT"
            messagebox.showwarning(
                "Código en uso",
                f"Ya existe una normativa con el código '{datos.get('codigo')}' — "
                "ajusta el código antes de importar.")

        confirmados = self._dialogo_datos_normativa(
            titulo="Importar normativa", texto_boton="📥 Importar",
            codigo_sugerido=codigo_sugerido, nombre_sugerido=nombre_sugerido,
            pais_sugerido=pais_sugerido)
        if confirmados is None:
            return
        codigo, nombre, pais = confirmados

        try:
            with Session(engine) as s:
                nueva = Normativa(codigo=codigo, nombre=nombre, pais=pais,
                                  descripcion=descripcion,
                                  configuracion_json=json.dumps(perfil_validado,
                                                               ensure_ascii=False),
                                  es_activa=False, es_sistema=False)
                s.add(nueva)
                s.commit()
                nueva_id = nueva.id
        except IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe una normativa con ese código.")
            return
        messagebox.showinfo("✅ Importada", f"Normativa '{nombre}' importada correctamente.")
        on_creada(nueva_id)

    # ══════════════════════════════════════════════════════════════════════════
    # Editor dual de una normativa — reconstruye frame_editor desde cero cada
    # vez que cambia la selección (más simple y robusto que mutar widgets
    # sueltos, y el formulario no es tan grande como para que se note).
    # ══════════════════════════════════════════════════════════════════════════

    def _construir_editor_normativa(self, frame_editor: tk.Frame, normativa_id: int,
                                     on_recargar) -> None:
        for w in frame_editor.winfo_children():
            w.destroy()

        with Session(engine) as s:
            n = s.get(Normativa, normativa_id)
            if n is None:
                return
            codigo, nombre, pais, descripcion = n.codigo, n.nombre, n.pais, n.descripcion
            es_activa, es_sistema = n.es_activa, n.es_sistema
            texto_json_guardado = n.configuracion_json

        try:
            perfil = json.loads(texto_json_guardado)
        except json.JSONDecodeError:
            perfil = {}

        solo_lectura = es_sistema

        # ── Barra de acciones ────────────────────────────────────────────────
        barra = tk.Frame(frame_editor, bg=COLOR_BG)
        barra.pack(fill="x", pady=(0, 6))
        tk.Label(barra, text=f"{codigo} — {pais}", font=FONT_BOLD, bg=COLOR_BG).pack(side="left")
        if not es_activa:
            self._boton(barra, "★ Establecer como activa global",
                       lambda: self._ctx_activar_normativa(normativa_id)
                       and on_recargar(normativa_id),
                       ancho=28).pack(side="right", padx=(6, 0))
        if not es_sistema:
            self._boton(barra, "🗑️ Eliminar",
                       lambda: self._ctx_eliminar_normativa(normativa_id)
                       and self.mostrar_gestor_normativas(None),
                       color_bg=COLOR_PELIGRO, color_fg="white", ancho=14).pack(side="right", padx=(6, 0))
        self._boton(barra, "⎘ Clonar", lambda: self._ctx_clonar_normativa(normativa_id),
                   ancho=14).pack(side="right")
        self._boton(barra, "📤 Exportar JSON",
                   lambda: self._exportar_normativa_json(normativa_id),
                   ancho=16).pack(side="right", padx=(6, 0))

        if solo_lectura:
            banner = tk.Frame(frame_editor, bg="#FFF3E0")
            banner.pack(fill="x", pady=(0, 8))
            tk.Label(banner, text="🔒 Perfil de sistema — solo lectura. Clona esta normativa "
                               "para poder editarla sin afectar el perfil oficial.",
                    font=FONT_NORMAL, bg="#FFF3E0", fg="#E65100", wraplength=560,
                    justify="left").pack(side="left", padx=10, pady=8)
            self._boton(banner, "⎘ Clonar para editar",
                       lambda: self._ctx_clonar_normativa(normativa_id),
                       color_bg=COLOR_ACENTO, color_fg="white", ancho=20).pack(
                side="right", padx=10)

        notebook = ttk.Notebook(frame_editor)
        notebook.pack(fill="both", expand=True)
        tab_visual = tk.Frame(notebook, bg=COLOR_BG)
        tab_json = tk.Frame(notebook, bg=COLOR_BG)
        notebook.add(tab_visual, text="Configuración Visual")
        notebook.add(tab_json, text="Editor JSON Avanzado")

        estado = {"perfil": perfil}

        texto_json = tk.Text(tab_json, font=("Consolas", 10), wrap="none",
                             state="disabled" if solo_lectura else "normal")

        widgets_visual = self._construir_tab_visual_normativa(
            tab_visual, estado, nombre, pais, descripcion, solo_lectura)

        def _volcar_perfil_a_json() -> None:
            texto_json.config(state="normal")
            texto_json.delete("1.0", "end")
            texto_json.insert("1.0", json.dumps(estado["perfil"], indent=2, ensure_ascii=False))
            if solo_lectura:
                texto_json.config(state="disabled")

        def _leer_visual_a_perfil() -> dict | None:
            """Vuelca los widgets del formulario visual sobre una copia del
            perfil vigente. Retorna None (con aviso) si algún número no es
            válido — nunca deja el perfil a medio escribir."""
            nuevo = json.loads(json.dumps(estado["perfil"]))  # copia profunda
            try:
                return widgets_visual["leer"](nuevo)
            except ValueError as exc:
                messagebox.showerror("Error de validación", str(exc))
                return None

        def _construir_json():
            sb = ttk.Scrollbar(tab_json, orient="vertical", command=texto_json.yview)
            texto_json.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            texto_json.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=10)
            _volcar_perfil_a_json()

            fila_json = tk.Frame(tab_json, bg=COLOR_BG)
            if not solo_lectura:
                def _validar_formatear():
                    try:
                        validado = normativa_service.validar_configuracion_json(
                            texto_json.get("1.0", "end"))
                    except ValueError as exc:
                        messagebox.showerror("JSON inválido", str(exc))
                        return
                    estado["perfil"] = validado
                    _volcar_perfil_a_json()
                    messagebox.showinfo("✓ JSON válido", "Sintaxis y bloques correctos.")
                self._boton(tab_json, "✓ Validar / Formatear JSON", _validar_formatear,
                           ancho=26).pack(pady=(0, 10))
        _construir_json()

        def _on_cambio_tab(_event=None):
            """Sincroniza las dos pestañas al cambiar entre ellas: si se
            viene del formulario visual, lo vuelca al JSON; si se viene
            del JSON, lo parsea de vuelta al formulario."""
            if solo_lectura:
                return
            actual = notebook.index(notebook.select())
            if actual == 1:   # recién se entró a JSON: refleja lo del visual
                nuevo = _leer_visual_a_perfil()
                if nuevo is not None:
                    estado["perfil"] = nuevo
                _volcar_perfil_a_json()
            else:   # recién se volvió al visual: toma lo que haya en JSON
                try:
                    estado["perfil"] = normativa_service.validar_configuracion_json(
                        texto_json.get("1.0", "end"))
                except ValueError as exc:
                    messagebox.showerror(
                        "JSON inválido",
                        f"{exc}\n\nSe mantiene la última configuración válida.")
                    return
                widgets_visual["refrescar"](estado["perfil"])
        notebook.bind("<<NotebookTabChanged>>", _on_cambio_tab)

        if not solo_lectura:
            def _guardar():
                en_json = notebook.index(notebook.select()) == 1
                if en_json:
                    try:
                        perfil_final = normativa_service.validar_configuracion_json(
                            texto_json.get("1.0", "end"))
                    except ValueError as exc:
                        messagebox.showerror("JSON inválido", str(exc))
                        return
                else:
                    perfil_final = _leer_visual_a_perfil()
                    if perfil_final is None:
                        return
                try:
                    with Session(engine) as s:
                        normativa_service.actualizar_configuracion(
                            s, normativa_id, json.dumps(perfil_final),
                            nombre=widgets_visual["nombre"].get(),
                            pais=widgets_visual["pais"].get(),
                            descripcion=widgets_visual["descripcion"].get("1.0", "end"))
                        s.commit()
                except ValueError as exc:
                    messagebox.showerror("Error", str(exc))
                    return
                messagebox.showinfo("✅ Guardado", "Normativa actualizada correctamente.")
                on_recargar(normativa_id)
            self._boton(frame_editor, "💾 Guardar Normativa", _guardar,
                       color_bg=COLOR_EXITO, color_fg="white", ancho=22).pack(pady=(8, 0))

    # ══════════════════════════════════════════════════════════════════════════
    # Pestaña "Configuración Visual"
    # ══════════════════════════════════════════════════════════════════════════

    def _construir_tab_visual_normativa(self, parent, estado, nombre, pais, descripcion,
                                        solo_lectura: bool) -> dict:
        """
        Construye el formulario guiado y retorna un dict con los widgets
        clave ("nombre", "pais", "descripcion") más dos funciones:
        "leer" (perfil_copia -> perfil_copia con los campos sobrescritos
        desde los widgets, puede lanzar ValueError) y "refrescar"
        (perfil -> repuebla los widgets desde ese perfil, usado al volver
        del JSON con cambios).
        """
        estado_widgets = ("disabled" if solo_lectura else "normal")
        outer, inner, _ = self._crear_scroll_frame(parent)
        outer.pack(fill="both", expand=True)

        def _seccion(titulo):
            tk.Label(inner, text=titulo, font=FONT_BOLD, bg=COLOR_BG,
                    fg=COLOR_ACENTO).pack(anchor="w", padx=10, pady=(14, 2))
            tk.Frame(inner, bg="#BDBDBD", height=1).pack(fill="x", padx=10, pady=(0, 6))

        def _fila_entry(parent2, etiqueta, valor_inicial, ancho=20):
            fila = tk.Frame(parent2, bg=COLOR_BG)
            fila.pack(anchor="w", padx=10, pady=2, fill="x")
            tk.Label(fila, text=etiqueta, font=FONT_NORMAL, bg=COLOR_BG,
                    width=32, anchor="w").pack(side="left")
            # Crear en "normal", insertar, y SOLO AL FINAL pasar a
            # "disabled": Tk ignora silenciosamente un insert() sobre un
            # Entry ya deshabilitado, dejándolo vacío en vez de mostrar el
            # valor guardado — justo lo que no se quiere en modo solo-lectura.
            e = tk.Entry(fila, font=FONT_NORMAL, relief="solid", bd=1, width=ancho)
            e.pack(side="left")
            e.insert(0, "" if valor_inicial is None else str(valor_inicial))
            e.config(state=estado_widgets)
            return e

        def _fila_check(parent2, etiqueta, valor_inicial: bool) -> tk.BooleanVar:
            var = tk.BooleanVar(value=bool(valor_inicial))
            cb = tk.Checkbutton(parent2, text=etiqueta, variable=var, bg=COLOR_BG,
                                font=FONT_NORMAL, state=estado_widgets)
            cb.pack(anchor="w", padx=10, pady=1)
            return var

        # ── 1. Datos generales ──────────────────────────────────────────────
        _seccion("1. Datos Generales")
        e_nombre = _fila_entry(inner, "Nombre:", nombre, ancho=40)
        e_pais = _fila_entry(inner, "País:", pais, ancho=30)
        tk.Label(inner, text="Descripción:", font=FONT_NORMAL, bg=COLOR_BG).pack(
            anchor="w", padx=10)
        t_desc = tk.Text(inner, height=3, font=FONT_NORMAL, relief="solid", bd=1,
                         state=estado_widgets)
        t_desc.pack(fill="x", padx=10, pady=(0, 4))
        if estado_widgets == "normal":
            t_desc.insert("1.0", descripcion or "")
        else:
            t_desc.config(state="normal")
            t_desc.insert("1.0", descripcion or "")
            t_desc.config(state="disabled")
        e_idioma = _fila_entry(inner, "Idioma de etiqueta (es/en/...):",
                               estado["perfil"].get("metadata", {}).get("idioma_etiqueta", "es"),
                               ancho=10)

        # ── 2. Sellos de advertencia ─────────────────────────────────────────
        _seccion("2. Sellos de Advertencia")
        cfg_sellos = estado["perfil"].get("sellos_advertencia", {})
        var_sellos_activo = _fila_check(inner, "Activo", cfg_sellos.get("activo", True))
        var_requiere_anadido = _fila_check(
            inner, "Requiere ingrediente añadido (no solo intrínseco)",
            cfg_sellos.get("requiere_ingrediente_anadido", True))
        tk.Label(inner, text="Umbrales (sólidos, por 100 g):", font=FONT_NORMAL,
                bg=COLOR_BG).pack(anchor="w", padx=10, pady=(6, 0))
        entries_umbrales: list[dict] = []
        for u in cfg_sellos.get("umbrales_solidos", []):
            fila = tk.Frame(inner, bg=COLOR_BG)
            fila.pack(fill="x", padx=20, pady=1)
            tk.Label(fila, text=u.get("campo", ""), font=FONT_PEQUEÑA, bg=COLOR_BG,
                    width=22, anchor="w").pack(side="left")
            e_texto = tk.Entry(fila, font=FONT_NORMAL, relief="solid", bd=1, width=22)
            e_texto.insert(0, u.get("nombre", ""))
            e_texto.config(state=estado_widgets)
            e_texto.pack(side="left", padx=(0, 6))
            e_umbral = tk.Entry(fila, font=FONT_NORMAL, relief="solid", bd=1, width=10)
            e_umbral.insert(0, str(u.get("umbral", "")))
            e_umbral.config(state=estado_widgets)
            e_umbral.pack(side="left")
            entries_umbrales.append({"campo": u.get("campo"), "nombre": e_texto,
                                     "umbral": e_umbral,
                                     "requiere_critico": u.get("requiere_critico", True)})

        # ── 3. Alérgenos y rotulación ────────────────────────────────────────
        _seccion("3. Alérgenos y Rotulación")
        cfg_ing = estado["perfil"].get("ingredientes_y_aditivos", {})
        cfg_negrita = cfg_ing.get("destacar_negrita", {})
        var_neg_edulc = _fila_check(inner, "Negrita en edulcorantes no nutritivos",
                                    cfg_negrita.get("edulcorantes_no_nutritivos", True))
        var_neg_color = _fila_check(inner, "Negrita en colorantes críticos",
                                    cfg_negrita.get("colorantes_criticos", True))
        var_neg_alerg = _fila_check(inner, "Negrita en alérgenos",
                                    cfg_negrita.get("alergenos", False))
        cfg_alerg = estado["perfil"].get("alergenos", {})
        var_mostrar_contiene = _fila_check(inner, "Mostrar bloque \"Contiene:\"",
                                           cfg_alerg.get("mostrar_bloque_contiene", True))
        e_prefijo_contiene = _fila_entry(inner, "Prefijo \"Contiene\":",
                                         cfg_alerg.get("prefijo_contiene", "Contiene:"), ancho=20)
        e_prefijo_trazas = _fila_entry(inner, "Prefijo de trazas:",
                                       cfg_alerg.get("prefijo_trazas",
                                                    "Puede contener trazas de:"), ancho=30)

        # ── 4. Micronutrientes y DDR ─────────────────────────────────────────
        _seccion("4. Micronutrientes y DDR")
        cfg_micro = estado["perfil"].get("micronutrientes", {})
        e_umbral_ddr = _fila_entry(
            inner, "Umbral mínimo de declaración (% DDR):",
            cfg_micro.get("umbral_minimo_declaracion_pct", 5.0), ancho=10)
        tk.Label(inner, text="DDR por micronutriente:", font=FONT_NORMAL, bg=COLOR_BG).pack(
            anchor="w", padx=10, pady=(6, 0))
        entries_ddr: dict[str, dict] = {}
        for nombre_micro, info in cfg_micro.get("ddr", {}).items():
            fila = tk.Frame(inner, bg=COLOR_BG)
            fila.pack(fill="x", padx=20, pady=1)
            tk.Label(fila, text=nombre_micro, font=FONT_PEQUEÑA, bg=COLOR_BG,
                    width=26, anchor="w").pack(side="left")
            e_unidad = tk.Entry(fila, font=FONT_NORMAL, relief="solid", bd=1, width=8)
            e_unidad.insert(0, info.get("unidad", ""))
            e_unidad.config(state=estado_widgets)
            e_unidad.pack(side="left", padx=(0, 6))
            e_ddr = tk.Entry(fila, font=FONT_NORMAL, relief="solid", bd=1, width=10)
            e_ddr.insert(0, str(info.get("ddr", "")))
            e_ddr.config(state=estado_widgets)
            e_ddr.pack(side="left")
            entries_ddr[nombre_micro] = {"unidad": e_unidad, "ddr": e_ddr}

        # ── 5. Reglas infantiles ─────────────────────────────────────────────
        _seccion("5. Reglas Infantiles")
        cfg_inf = estado["perfil"].get("reglas_infantiles", {})
        var_inf_activo = _fila_check(inner, "Activo", cfg_inf.get("activo", True))
        e_inf_azucar = _fila_entry(inner, "Límite azúcares añadidos (g/100g):",
                                   cfg_inf.get("limite_azucar_anadido_g", 0.0), ancho=10)
        e_inf_fibra = _fila_entry(inner, "Límite fibra (g/100g):",
                                  cfg_inf.get("limite_fibra_g", 5.0), ancho=10)
        e_inf_sodio = _fila_entry(inner, "Límite sodio (mg/100g):",
                                  cfg_inf.get("limite_sodio_mg", 100.0), ancho=10)
        var_inf_edulc = _fila_check(inner, "Prohibir edulcorantes no nutritivos",
                                    cfg_inf.get("prohibir_edulcorantes_no_nutritivos", True))
        var_inf_color = _fila_check(inner, "Prohibir colorantes críticos",
                                    cfg_inf.get("prohibir_colorantes_criticos", True))

        def _num(entry, etiqueta_error) -> float:
            texto = entry.get().strip().replace(",", ".")
            try:
                return float(texto)
            except ValueError:
                raise ValueError(f"'{etiqueta_error}' debe ser un número — valor actual: '{texto}'.")

        def _leer(perfil: dict) -> dict:
            perfil.setdefault("metadata", {})["idioma_etiqueta"] = e_idioma.get().strip() or "es"

            sellos = perfil.setdefault("sellos_advertencia", {})
            sellos["activo"] = var_sellos_activo.get()
            sellos["requiere_ingrediente_anadido"] = var_requiere_anadido.get()
            nuevos_umbrales = []
            for fila_u in entries_umbrales:
                nuevos_umbrales.append({
                    "campo": fila_u["campo"], "nombre": fila_u["nombre"].get().strip(),
                    "umbral": _num(fila_u["umbral"], fila_u["campo"]),
                    "requiere_critico": fila_u["requiere_critico"],
                })
            sellos["umbrales_solidos"] = nuevos_umbrales

            ing = perfil.setdefault("ingredientes_y_aditivos", {})
            ing["destacar_negrita"] = {
                "edulcorantes_no_nutritivos": var_neg_edulc.get(),
                "colorantes_criticos": var_neg_color.get(),
                "alergenos": var_neg_alerg.get(),
            }
            alerg = perfil.setdefault("alergenos", {})
            alerg["mostrar_bloque_contiene"] = var_mostrar_contiene.get()
            alerg["prefijo_contiene"] = e_prefijo_contiene.get().strip() or "Contiene:"
            alerg["prefijo_trazas"] = e_prefijo_trazas.get().strip()

            micro = perfil.setdefault("micronutrientes", {})
            micro["umbral_minimo_declaracion_pct"] = _num(
                e_umbral_ddr, "Umbral mínimo de declaración")
            ddr = micro.setdefault("ddr", {})
            for nombre_micro, campos in entries_ddr.items():
                ddr[nombre_micro] = {
                    "unidad": campos["unidad"].get().strip(),
                    "ddr": _num(campos["ddr"], f"DDR de {nombre_micro}"),
                }

            inf = perfil.setdefault("reglas_infantiles", {})
            inf["activo"] = var_inf_activo.get()
            inf["limite_azucar_anadido_g"] = _num(e_inf_azucar, "Límite azúcares añadidos")
            inf["limite_fibra_g"] = _num(e_inf_fibra, "Límite fibra")
            inf["limite_sodio_mg"] = _num(e_inf_sodio, "Límite sodio")
            inf["prohibir_edulcorantes_no_nutritivos"] = var_inf_edulc.get()
            inf["prohibir_colorantes_criticos"] = var_inf_color.get()
            return perfil

        def _refrescar(perfil: dict) -> None:
            """Repuebla los widgets desde un perfil nuevo (al volver del
            JSON) — reconstruye la pestaña entera, más simple que mutar
            cada entry suelto y evita desincronizar la lista de DDR si
            cambió de tamaño en el JSON."""
            nombre_actual = e_nombre.get()
            pais_actual = e_pais.get()
            desc_actual = t_desc.get("1.0", "end")
            estado["perfil"] = perfil
            for w in parent.winfo_children():
                w.destroy()
            nuevos = self._construir_tab_visual_normativa(
                parent, estado, nombre_actual, pais_actual, desc_actual, solo_lectura)
            widgets_compartidos.update(nuevos)

        widgets_compartidos = {"nombre": e_nombre, "pais": e_pais, "descripcion": t_desc,
                               "leer": _leer, "refrescar": _refrescar}
        return widgets_compartidos
