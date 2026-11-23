"""
Widget de la matriz comparativa de aporte nutricional.

Filas = nutrientes; una columna por componente directo de la receta (con su %
en el encabezado); última columna = Total del producto por 100 g. En cada fila
se resalta suavemente el componente que más aporta.

Se dibuja con una grilla de Labels (y no un Treeview) porque el resaltado es
por celda. Tiene scroll horizontal por si hay muchos componentes; el vertical
lo aporta el formulario que lo contiene.
"""

import tkinter as tk
from tkinter import ttk

from src.utils.redondeo import redondear_minsal

BG            = "#F5F5F5"
BG_FILA_PAR   = "#FFFFFF"
BG_FILA_IMPAR = "#F0F4F8"
BG_ENCABEZADO = "#E0E6ED"
BG_MAXIMO     = "#FFE9A8"   # tono suave para el componente que más aporta
FG_MAXIMO     = "#6B4500"
BG_TOTAL      = "#DCEBFA"
FG_ING        = "#1B5E20"
FG_PROD       = "#0D47A1"
FG_APAGADO    = "#9E9E9E"

FONT        = ("Segoe UI", 9)
FONT_BOLD   = ("Segoe UI", 9, "bold")

ANCHO_ETIQUETA = 30   # caracteres
ANCHO_CELDA    = 10


def _fmt(valor: float) -> str:
    return "–" if valor == 0 else redondear_minsal(valor)


class MatrizNutricional(tk.Frame):
    def __init__(self, parent):
        super().__init__(parent, bg=BG)
        self._canvas = tk.Canvas(self, bg=BG, highlightthickness=0, height=60)
        self._hbar = ttk.Scrollbar(self, orient="horizontal",
                                   command=self._canvas.xview)
        self._canvas.configure(xscrollcommand=self._hbar.set)
        self._canvas.pack(side="top", fill="x", expand=True)
        self._hbar.pack(side="bottom", fill="x")
        self._inner = tk.Frame(self._canvas, bg=BG)
        self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._info = tk.Label(self, text="", font=("Segoe UI", 8), bg=BG,
                              fg="#757575", justify="left", anchor="w")
        self._info.pack(side="bottom", fill="x", pady=(2, 0))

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

    def actualizar(self, m: dict):
        """Redibuja la matriz a partir del resultado de construir_matriz()."""
        if m.get("error"):
            self.mostrar_mensaje("⚠️ " + m["error"])
            return
        if not m["columnas"]:
            self.mostrar_mensaje("Agrega componentes a la receta para ver su aporte.")
            return

        self._limpiar()
        cols = m["columnas"]
        n = len(cols)

        # ── Encabezado ──
        tk.Label(self._inner, text="Nutriente (por 100 g de producto)", font=FONT_BOLD,
                 bg=BG_ENCABEZADO, anchor="w", width=ANCHO_ETIQUETA,
                 padx=6, pady=4).grid(row=0, column=0, sticky="nsew", padx=(0, 1), pady=(0, 1))
        for j, c in enumerate(cols, start=1):
            es_ing = c["tipo"] == "ingrediente"
            tk.Label(self._inner,
                     text=f"{c['nombre']}\n{c['pct']:.2f}%",
                     font=FONT_BOLD, bg=BG_ENCABEZADO,
                     fg=FG_ING if es_ing else FG_PROD,
                     width=ANCHO_CELDA, wraplength=ANCHO_CELDA * 7,
                     pady=4).grid(row=0, column=j, sticky="nsew", padx=(0, 1), pady=(0, 1))
        tk.Label(self._inner, text="TOTAL\nProducto", font=FONT_BOLD, bg=BG_TOTAL,
                 width=ANCHO_CELDA, pady=4).grid(
                     row=0, column=n + 1, sticky="nsew", pady=(0, 1))

        # ── Filas ──
        for i, fila in enumerate(m["filas"], start=1):
            bg = BG_FILA_PAR if i % 2 else BG_FILA_IMPAR
            tk.Label(self._inner, text=fila["etiqueta"], font=FONT, bg=bg,
                     anchor="w", width=ANCHO_ETIQUETA, padx=6).grid(
                         row=i, column=0, sticky="nsew", padx=(0, 1))
            for j, v in enumerate(fila["celdas"], start=1):
                top = fila["max_idx"] == j - 1
                tk.Label(self._inner, text=_fmt(v),
                         font=FONT_BOLD if top else FONT,
                         bg=BG_MAXIMO if top else bg,
                         fg=FG_MAXIMO if top else (FG_APAGADO if v == 0 else "#212121"),
                         anchor="e", width=ANCHO_CELDA, padx=6).grid(
                             row=i, column=j, sticky="nsew", padx=(0, 1))
            tk.Label(self._inner, text=_fmt(fila["total"]), font=FONT_BOLD,
                     bg=BG_TOTAL, anchor="e", width=ANCHO_CELDA, padx=6).grid(
                         row=i, column=n + 1, sticky="nsew")

        f = m["factor"]
        self._info.config(text=(
            f"Σ receta: {m['suma_pct']:.2f}%   ·   Concentración por proceso: "
            f"×{f:.5f} (ya aplicada a cada celda)   ·   ■ componente que más aporta\n"
            "Micronutrientes: aporte de los componentes; no incluye declaraciones "
            "propias del producto."))
        self._ajustar()
