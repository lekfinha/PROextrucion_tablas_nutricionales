"""
TablaNutricionalMixin — la ventana de Tabla Nutricional con sellos/
destacadores, el bloque de etiquetado (lista de ingredientes, alérgenos,
requerimientos, certificaciones), copiar al portapapeles, el desglose de
vida útil en cascada, y el placeholder de Normativas.
"""

import json
import re
import tkinter as tk
from tkinter import ttk, messagebox
from sqlalchemy.orm import Session

from src.database import engine
from src.models.producto import Producto, NUTRIENTES, ETIQUETAS_NUTRIENTES
from src.models.configuracion import ConfiguracionGlobal
from src.models.normativa import Normativa
from src.normativas import (validar_alimento_infantil, validar_certificaciones_planta,
                           calcular_sellos_json, evaluar_micronutrientes_json,
                           nutrientes_ocultos_tabla_json, evaluar_leyendas_frontales_json)
from src.etiquetado import (consolidar_etiquetado, DECLARABLES, REQUERIMIENTOS,
                            TIPO_ALERGENO, TIPO_COLORANTE, TIPO_EDULCORANTE,
                            TIPO_POLIALCOHOL, TIPO_ADVERTENCIA, TIPO_TRAZA)
from src.utils.redondeo import redondear_minsal
from src.ui.ayuda import AyudaContextual
from src.ui.estilos import (COLOR_BG, COLOR_ACENTO, COLOR_PELIGRO, COLOR_EXITO,
                            COLOR_TEXTO, COLOR_WARN, FONT_TITULO, FONT_NORMAL,
                            FONT_PEQUEÑA, FONT_BOLD, UNIDAD_ETIQUETA)


class TablaNutricionalMixin:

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
        AyudaContextual(
            cuerpo, self, "Doble clic en un Producto ▸ para ver sus componentes."
            ).pack()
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

        prod_id = caducidad_info["prod_id"] if caducidad_info else None

        # ── Normativas disponibles + cuál corresponde mostrar al abrir ──────
        # (la asignada al producto si tiene una propia; si no, la activa).
        with Session(engine) as s:
            normativas_bd = s.query(Normativa).order_by(Normativa.pais, Normativa.nombre).all()
            normativa_guardada_id = None
            if prod_id is not None:
                p0 = s.get(Producto, prod_id)
                normativa_guardada_id = p0.normativa_id if p0 else None
            activa = next((n for n in normativas_bd if n.es_activa), None)
            id_normativa_activa = activa.id if activa else None
        mapa_id_a_etiqueta = {n.id: self._etiqueta_normativa(n) for n in normativas_bd}
        mapa_etiqueta_a_id = {v: k for k, v in mapa_id_a_etiqueta.items()}
        normativa_inicial_id = (normativa_guardada_id if normativa_guardada_id is not None
                                else id_normativa_activa)

        def _recalcular_segun_normativa(normativa_id):
            """
            Todo lo que depende de la normativa elegida: la ficha de
            etiquetado (negritas/leyendas/prefijos), micronutrientes/DDR,
            descriptores y sellos. tabla_100g/tabla_porcion/costo/etc. NO
            dependen de la normativa, así que se siguen usando los que ya
            llegaron calculados — solo esto se recalcula.
            """
            with Session(engine) as s:
                perfil = None
                if normativa_id is not None:
                    n = s.get(Normativa, normativa_id)
                    if n is not None:
                        perfil = json.loads(n.configuracion_json)
                es_liquido = False
                if prod_id is not None:
                    p = s.get(Producto, prod_id, options=self._selectinload_completo())
                    es_liquido = p.densidad is not None
                    cfg = s.get(ConfiguracionGlobal, 1)
                    ficha_r = consolidar_etiquetado(
                        p, texto_trazas_planta=cfg.texto_trazas_planta if cfg else None,
                        perfil=perfil)
                    aportes = {reg["micro"].nombre: reg
                              for reg in p.micronutrientes_efectivos_100g().values()}
                    if perfil is not None:
                        resultado = evaluar_micronutrientes_json(perfil, aportes, p.porcion_g)
                        micros_r, descs_r = resultado["tabla"], resultado["descriptores"]
                    else:
                        micros_r = p.tabla_micronutrientes_filtrada()
                        descs_r = p.evaluar_descriptores_micronutrientes()
                else:
                    # Defensivo: sin prod_id no hay cómo recalcular nada —
                    # se muestra lo que ya llegó precalculado, sin selector
                    # en vivo (no debería darse: ambos llamadores lo pasan).
                    ficha_r, micros_r, descs_r = ficha, micronutrientes, descriptores
                infantil_r = (validar_alimento_infantil(tabla_100g, ficha_r, perfil=perfil)
                             if tipo_alimento == "infantil" else [])
                leyendas_frontales_r = (evaluar_leyendas_frontales_json(perfil, ficha_r)
                                        if perfil is not None else [])
                sellos_r = (calcular_sellos_json(perfil, tabla_100g, tabla_porcion, critico,
                                                es_liquido=es_liquido,
                                                hay_leyenda_frontal=bool(leyendas_frontales_r))
                           if perfil is not None else [])
                ocultos_r = (nutrientes_ocultos_tabla_json(perfil, tabla_100g, tabla_porcion)
                            if perfil is not None else set())
            return {"ficha": ficha_r, "micros": micros_r, "descs": descs_r,
                   "infantil": infantil_r, "sellos": sellos_r, "ocultos": ocultos_r,
                   "leyendas_frontales": leyendas_frontales_r}

        def _dibujar_cuerpo(normativa_id):
            for w in cuerpo.winfo_children():
                w.destroy()
            datos = _recalcular_segun_normativa(normativa_id)

            # ── Información de proceso (humedad separada) ──
            info_proceso = (f"Humedad: {humedad_final_pct:.2f}%  |  "
                            f"Concentración: {merma_pct:.4f}%  |  Factor: ×{factor:.5f}")
            tk.Label(cuerpo, text=info_proceso, font=FONT_PEQUEÑA, bg=COLOR_BG,
                    fg="#555555").pack()

            crit_txt = "Sí" if critico else "No"
            if critico != critico_auto:
                crit_txt += f"  ⚠️ (auto-detección sugiere {'Sí' if critico_auto else 'No'})"
            info_negocio = f"Crítico: {crit_txt}  |  Costo final: ${costo_kg:,.2f} /kg"
            tk.Label(cuerpo, text=info_negocio, font=FONT_PEQUEÑA, bg=COLOR_BG,
                    fg="#555555").pack()

            # ── Validación normativa por tipo de alimento ──
            if tipo_alimento == "infantil":
                tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
                frame_inf = tk.Frame(cuerpo, bg=COLOR_BG)
                frame_inf.pack(fill="x", padx=15, pady=(0, 4))
                tk.Label(frame_inf,
                         text="🍼 Validación Normativa — Alimentos Infantiles (D.S. 977/1996, Título XXVIII):",
                         font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_ACENTO, wraplength=680,
                         justify="left").pack(anchor="w")
                for chk in datos["infantil"]:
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
                if key in datos["ocultos"]:
                    continue
                label = ETIQUETAS_NUTRIENTES.get(key, key)
                v100 = tabla_100g.get(key, 0.0)
                vpor = tabla_porcion.get(key, 0.0)
                tree.insert("", "end", values=(
                    label, redondear_minsal(v100), redondear_minsal(vpor)))

            # ── Micronutrientes filtrados (según la normativa elegida) ──
            if datos["micros"]:
                tree.insert("", "end", values=("", "", ""))
                tree.insert("", "end", values=("── Micronutrientes ──", "", ""))
                for mn in datos["micros"]:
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
            if datos["ficha"] is not None:
                self._construir_bloque_etiquetado(cuerpo, datos["ficha"], cfg=self._config_global())

            # ── Descriptores nutricionales (RSA Art 120) ──
            if datos["descs"]:
                tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
                frame_desc = tk.Frame(cuerpo, bg=COLOR_BG)
                frame_desc.pack(fill="x", padx=15, pady=(0, 4))
                tk.Label(frame_desc, text="Descriptores Nutricionales (RSA Art 120):",
                         font=FONT_BOLD, bg=COLOR_BG, fg=COLOR_ACENTO).pack(anchor="w")
                for desc in datos["descs"]:
                    color = ("#1565C0" if "Excelente" in desc or "Fortificado" in desc
                             else "#43A047")
                    tk.Label(frame_desc, text=f"  ✓ {desc}",
                             font=FONT_NORMAL, bg=COLOR_BG, fg=color).pack(anchor="w")

            # ── Normativa aplicada (selector en vivo) + sellos/destacadores ──
            tk.Frame(cuerpo, bg="#BDBDBD", height=1).pack(fill="x", padx=20, pady=4)
            frame_norm = tk.Frame(cuerpo, bg=COLOR_BG)
            frame_norm.pack(fill="x", padx=15, pady=(0, 4))

            tk.Label(frame_norm, text="Normativa aplicada:", font=FONT_NORMAL,
                    bg=COLOR_BG).pack(side="left")
            norm_var = tk.StringVar(value=mapa_id_a_etiqueta.get(normativa_id, ""))
            combo_norm = ttk.Combobox(frame_norm, textvariable=norm_var,
                                      values=list(mapa_id_a_etiqueta.values()),
                                      state="readonly", width=38, font=FONT_NORMAL)
            combo_norm.pack(side="left", padx=6)

            efectivo_guardado_id = (normativa_guardada_id if normativa_guardada_id is not None
                                    else id_normativa_activa)
            if prod_id is not None and normativa_id != efectivo_guardado_id:
                def _fijar_normativa():
                    nonlocal normativa_guardada_id
                    with Session(engine) as s:
                        p = s.get(Producto, prod_id)
                        if p is not None:
                            p.normativa_id = normativa_id
                            s.commit()
                    normativa_guardada_id = normativa_id
                    _dibujar_cuerpo(normativa_id)
                self._boton(frame_norm, "📌 Fijar como normativa de este producto",
                           _fijar_normativa, ancho=32).pack(side="left", padx=(10, 0))

            def _on_cambio_normativa(_event=None):
                nuevo_id = mapa_etiqueta_a_id.get(norm_var.get())
                if nuevo_id is not None and nuevo_id != normativa_id:
                    _dibujar_cuerpo(nuevo_id)
            combo_norm.bind("<<ComboboxSelected>>", _on_cambio_normativa)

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
            for s in datos["sellos"]:
                resultado = s["resultado"] or "—"
                if s["categoria"] == "Sello":
                    tag = "sello_si" if "Con" in resultado else "sello_no"
                else:
                    tag = "dest_si" if resultado and resultado != "—" else "dest_no"
                tree_sellos.insert("", "end",
                    values=(s["categoria"], s["nombre"], resultado), tags=(tag,))

            for texto in datos["leyendas_frontales"]:
                tk.Label(frame_sellos, text=f"⚠️ {texto}", font=FONT_BOLD, bg=COLOR_BG,
                        fg=COLOR_PELIGRO, wraplength=500, justify="left").pack(
                    anchor="w", pady=(6, 0))

        _dibujar_cuerpo(normativa_inicial_id)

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

