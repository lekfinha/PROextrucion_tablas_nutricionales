"""
Widget de la matriz comparativa de aporte nutricional, con drill-down.

Filas = nutrientes; una columna por componente HOJA de la receta (con su %
en el encabezado), hasta la profundidad que el usuario haya expandido con
doble clic; última columna = Total del producto por 100 g. Sobre las hojas,
una fila de encabezado por cada nivel de expansión agrupa (colspan) a sus
hijos bajo el nombre del Producto expandido — como columnas agrupadas de una
tabla dinámica. En cada fila de nutriente se resalta suavemente la hoja que
más aporta.

Se dibuja con una grilla de Labels (y no un Treeview) porque hace falta tanto
el resaltado por celda como el colspan/rowspan de los encabezados agrupadores,
que Treeview no soporta. Tiene scroll horizontal por si hay muchas columnas;
el vertical lo aporta el formulario que lo contiene.
"""

import tkinter as tk
from tkinter import ttk

from src.utils.redondeo import redondear_minsal
from src.ui.ayuda import AyudaContextual

BG            = "#F5F5F5"
BG_FILA_PAR   = "#FFFFFF"
BG_FILA_IMPAR = "#F0F4F8"
BG_ENCABEZADO = "#E0E6ED"
BG_GRUPO      = "#C7D3E0"   # un tono más oscuro: distingue el encabezado agrupador de la hoja
BG_MAXIMO     = "#FFE9A8"   # tono suave para el componente que más aporta
FG_MAXIMO     = "#6B4500"
BG_TOTAL      = "#DCEBFA"
BG_ERROR      = "#FDECEA"
FG_ING        = "#1B5E20"
FG_PROD       = "#0D47A1"
FG_APAGADO    = "#9E9E9E"
FG_ERROR      = "#C62828"

FONT        = ("Segoe UI", 9)
FONT_BOLD   = ("Segoe UI", 9, "bold")

ANCHO_ETIQUETA = 30   # caracteres
ANCHO_CELDA    = 10


def _fmt(valor: float) -> str:
    return "–" if valor == 0 else redondear_minsal(valor)


class MatrizNutricional(tk.Frame):
    def __init__(self, parent, app, on_toggle=None, on_editar_pct=None, on_toggle_bloqueo=None,
                 on_menu_contextual=None, on_menu_contextual_celda=None):
        """
        `app`: la ventana raíz (AppNutricion) — solo para que la leyenda de
          ayuda de abajo pueda colapsarse a un ícono (?) según
          ConfiguracionGlobal.mostrar_ayudas (ver src.ui.ayuda).
        `on_toggle(ruta)`: doble clic en un encabezado expandible/expandido.
        `on_editar_pct(ruta, texto)`: se confirmó un nuevo % efectivo (Enter o
          foco perdido) en la celda editable de una hoja.
        `on_toggle_bloqueo(ruta)`: clic en el candado de una hoja.
        `on_menu_contextual(ruta, event)`: clic derecho sobre el encabezado de
          una hoja o de un grupo expandido — el dueño decide qué hacer (ver
          AppNutricion._menu_contextual_componente); este widget no sabe de
          Ingredientes/Productos, solo expone la ruta tal como la arma
          construir_arbol_matriz ("tipo:id" en el último tramo).
        `on_menu_contextual_celda(ruta, clave_nutriente, valor_total, pct_efectivo,
          nombre, event)`: clic derecho sobre una CELDA de nutriente (fila ×
          columna) — habilita el Solver / Buscar objetivo con esa fila y esa
          columna preseleccionadas. No se ofrece en la columna Total ni en
          una columna bloqueada (no tiene sentido resolver una variable que
          no se puede mover).
        El dueño del widget decide qué hacer y vuelve a llamar a `actualizar()`
        — este widget no guarda ningún estado de edición/expansión/bloqueo.
        """
        super().__init__(parent, bg=BG)
        self._on_toggle = on_toggle
        self._on_editar_pct = on_editar_pct
        self._on_toggle_bloqueo = on_toggle_bloqueo
        self._on_menu_contextual = on_menu_contextual
        self._on_menu_contextual_celda = on_menu_contextual_celda
        self._canvas = tk.Canvas(self, bg=BG, highlightthickness=0, height=60)
        self._hbar = ttk.Scrollbar(self, orient="horizontal",
                                   command=self._canvas.xview)
        self._canvas.configure(xscrollcommand=self._hbar.set)
        self._canvas.pack(side="top", fill="x", expand=True)
        self._hbar.pack(side="bottom", fill="x")
        self._inner = tk.Frame(self._canvas, bg=BG)
        self._canvas.create_window((0, 0), window=self._inner, anchor="nw")

        fila_info = tk.Frame(self, bg=BG)
        fila_info.pack(side="bottom", fill="x", pady=(2, 0))
        # Σ receta — único dato que cambia en cada actualizar(): queda
        # siempre visible, nunca se colapsa (no es "ayuda", es el resultado).
        self._info = tk.Label(fila_info, text="", font=("Segoe UI", 8), bg=BG,
                              fg="#757575", justify="left", anchor="w")
        self._info.pack(side="left")
        # El resto (qué significan los colores/iconos, qué gestos hacer) es
        # la leyenda fija de ayuda — depende solo de qué callbacks se
        # pasaron, nunca cambia tras construirse, así que se arma una vez.
        extra = "  ·  ▶ doble clic en un Producto para ver su receta" if on_toggle else ""
        extra_pct = ("  ·  edita el % y Enter rebalancea el resto  ·  🔒 excluye del rebalanceo"
                    if on_editar_pct else "")
        extra_menu = "  ·  clic derecho: Ver ficha" if on_menu_contextual else ""
        if on_menu_contextual_celda:
            extra_menu += "  ·  clic derecho en una celda: también Buscar objetivo"
        AyudaContextual(
            fila_info, app,
            f"■ componente que más aporta{extra}{extra_pct}{extra_menu}\n"
            "Micronutrientes: aporte de los componentes; no incluye declaraciones "
            "propias del producto.",
            wraplength=620, bg=BG).pack(side="left", padx=(6, 0))

    def _limpiar(self):
        for w in self._inner.winfo_children():
            w.destroy()

    def _ajustar(self):
        self._inner.update_idletasks()
        self._canvas.configure(scrollregion=self._canvas.bbox("all"),
                               height=self._inner.winfo_reqheight())

    def mostrar_mensaje(self, texto: str):
        self._limpiar()
        self._info.config(text="")
        tk.Label(self._inner, text=texto, font=FONT, bg=BG,
                 fg="#757575").grid(row=0, column=0, padx=8, pady=10)
        self._ajustar()

    def _bind_doble_clic(self, widget, ruta):
        if self._on_toggle is not None:
            widget.bind("<Double-1>", lambda e, r=ruta: self._on_toggle(r))

    def _bind_menu_contextual(self, widget, ruta):
        if self._on_menu_contextual is not None:
            widget.bind("<Button-3>", lambda e, r=ruta: self._on_menu_contextual(r, e))
            widget.bind("<Button-2>", lambda e, r=ruta: self._on_menu_contextual(r, e))

    def _bind_menu_contextual_celda(self, widget, ruta, clave_nutriente, valor_total,
                                    pct_efectivo, nombre):
        if self._on_menu_contextual_celda is not None:
            cb = lambda e: self._on_menu_contextual_celda(
                ruta, clave_nutriente, valor_total, pct_efectivo, nombre, e)
            widget.bind("<Button-3>", cb)
            widget.bind("<Button-2>", cb)

    def actualizar(self, m: dict):
        """Redibuja la matriz a partir del resultado de construir_arbol_matriz()."""
        if m.get("error"):
            self.mostrar_mensaje("⚠️ " + m["error"])
            return
        if not m["hojas"]:
            self.mostrar_mensaje("Agrega componentes a la receta para ver su aporte.")
            return

        self._limpiar()
        hojas = m["hojas"]
        n = len(hojas)
        profundidad = m["profundidad"]          # niveles de agrupadores sobre las hojas
        fila_nombres = profundidad              # fila (0-index) del nombre de cada hoja
        fila_pct = profundidad + 1              # fila del % efectivo editable + candado
        filas_encabezado = profundidad + 2      # total de filas de encabezado (para rowspan)

        # ── Encabezados agrupadores (uno por nivel de expansión activo) ──
        # niveles[0] = el más próximo a la raíz (fila de arriba); el último
        # queda justo encima de la fila de nombres de hoja.
        for nivel, grupos in enumerate(m["niveles"]):
            for g in grupos:
                colspan = g["col_fin"] - g["col_inicio"]
                lbl = tk.Label(self._inner, text=f"▼ {g['nombre']}", font=FONT_BOLD,
                               bg=BG_GRUPO, cursor="hand2", pady=3)
                lbl.grid(row=nivel, column=g["col_inicio"] + 1, columnspan=colspan,
                         sticky="nsew", padx=(0, 1), pady=(0, 1))
                self._bind_doble_clic(lbl, g["ruta"])
                self._bind_menu_contextual(lbl, g["ruta"])

        # ── Esquina superior izquierda: etiqueta de la columna de nutrientes ──
        tk.Label(self._inner, text="Nutriente (por 100 g de producto)", font=FONT_BOLD,
                 bg=BG_ENCABEZADO, anchor="w", width=ANCHO_ETIQUETA, padx=6,
                 pady=4).grid(row=0, column=0, rowspan=filas_encabezado,
                              sticky="nsew", padx=(0, 1), pady=(0, 1))

        # ── Nombres de hoja: cada una ocupa desde su propio nivel hacia abajo
        # (rowspan) hasta la fila de nombres, para que la grilla quede
        # rectangular aunque otras ramas se hayan expandido más profundo. ──
        for j, h in enumerate(hojas, start=1):
            con_error = bool(h.get("error"))
            es_ing = h.get("tipo") == "ingrediente"
            expandible = h.get("expandible") and not con_error
            marca = "▶ " if expandible else ""
            texto = f"{marca}{h['nombre']}"
            if con_error:
                texto += "\n⚠️"
            lbl = tk.Label(self._inner, text=texto, font=FONT_BOLD,
                           bg=BG_ERROR if con_error else BG_ENCABEZADO,
                           fg=FG_ERROR if con_error else (FG_ING if es_ing else FG_PROD),
                           width=ANCHO_CELDA, wraplength=ANCHO_CELDA * 7,
                           pady=4, cursor="hand2" if expandible else "")
            lbl.grid(row=h["nivel"], column=j, rowspan=fila_nombres - h["nivel"] + 1,
                     sticky="nsew", padx=(0, 1), pady=(0, 1))
            if expandible:
                self._bind_doble_clic(lbl, h["ruta"])
            if not con_error:
                self._bind_menu_contextual(lbl, h["ruta"])

            # ── % efectivo editable + candado, siempre en la misma fila ──
            celda_pct = tk.Frame(self._inner, bg=BG_ENCABEZADO)
            celda_pct.grid(row=fila_pct, column=j, sticky="nsew", padx=(0, 1), pady=(0, 1))
            if con_error or h.get("pct_efectivo") is None:
                tk.Label(celda_pct, text="—", font=FONT, bg=BG_ERROR if con_error else BG_ENCABEZADO,
                         fg=FG_APAGADO, width=ANCHO_CELDA).pack(fill="both", expand=True)
            else:
                bloqueado = h.get("bloqueado", False)
                btn_candado = tk.Label(celda_pct, text="🔒" if bloqueado else "🔓",
                                       font=FONT, bg=BG_ENCABEZADO,
                                       fg=FG_ERROR if bloqueado else FG_APAGADO,
                                       cursor="hand2" if self._on_toggle_bloqueo else "")
                btn_candado.pack(side="left", padx=(2, 0))
                if self._on_toggle_bloqueo:
                    btn_candado.bind("<Button-1>",
                                     lambda e, r=h["ruta"]: self._on_toggle_bloqueo(r))
                var = tk.StringVar(value=f"{h['pct_efectivo']:.2f}")
                entry = tk.Entry(celda_pct, textvariable=var, font=FONT, width=6,
                                 justify="right", relief="solid", bd=1,
                                 state="disabled" if not self._on_editar_pct else "normal")
                entry.pack(side="left", fill="x", expand=True, padx=(2, 2))
                if self._on_editar_pct:
                    confirmar = lambda e, r=h["ruta"], v=var: self._on_editar_pct(r, v.get())
                    entry.bind("<Return>", confirmar)
                    entry.bind("<FocusOut>", confirmar)

        tk.Label(self._inner, text="TOTAL\nProducto", font=FONT_BOLD, bg=BG_TOTAL,
                 width=ANCHO_CELDA, pady=4).grid(
                     row=0, column=n + 1, rowspan=filas_encabezado, sticky="nsew", pady=(0, 1))

        # ── Filas de nutrientes ──
        for i, fila in enumerate(m["filas"], start=fila_pct + 1):
            bg = BG_FILA_PAR if i % 2 else BG_FILA_IMPAR
            tk.Label(self._inner, text=fila["etiqueta"], font=FONT, bg=bg,
                     anchor="w", width=ANCHO_ETIQUETA, padx=6).grid(
                         row=i, column=0, sticky="nsew", padx=(0, 1))
            for j, v in enumerate(fila["celdas"], start=1):
                top = fila["max_idx"] == j - 1
                h_col = hojas[j - 1]
                lbl_celda = tk.Label(self._inner, text=_fmt(v),
                         font=FONT_BOLD if top else FONT,
                         bg=BG_MAXIMO if top else bg,
                         fg=FG_MAXIMO if top else (FG_APAGADO if v == 0 else "#212121"),
                         anchor="e", width=ANCHO_CELDA, padx=6)
                lbl_celda.grid(row=i, column=j, sticky="nsew", padx=(0, 1))
                # Solver solo tiene sentido sobre una columna que de verdad se
                # puede mover — no una hoja en error ni una bloqueada.
                if not h_col.get("error") and not h_col.get("bloqueado"):
                    self._bind_menu_contextual_celda(
                        lbl_celda, h_col["ruta"], fila["clave"], fila["total"],
                        h_col.get("pct_efectivo"), h_col["nombre"])
            tk.Label(self._inner, text=_fmt(fila["total"]), font=FONT_BOLD,
                     bg=BG_TOTAL, anchor="e", width=ANCHO_CELDA, padx=6).grid(
                         row=i, column=n + 1, sticky="nsew")

        self._info.config(text=f"Σ receta: {m['suma_pct']:.2f}%")
        self._ajustar()
