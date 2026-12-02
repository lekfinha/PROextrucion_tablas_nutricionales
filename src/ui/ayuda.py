"""
AyudaContextual — texto de ayuda con dos estados según
ConfiguracionGlobal.mostrar_ayudas:

- Expandido (True): el texto completo en línea, ícono (?) oculto.
- Compacto (False): texto oculto (pack_forget, sin hueco vertical), en su
  lugar un ícono "(?)" discreto que despliega un tooltip flotante al pasar
  el mouse (con un pequeño retardo para no parpadear al pasar de largo).

`app` es la ventana raíz (AppNutricion, duck-typed: solo necesita
`_config_global()` y una lista `_ayudas_activas`) — cada instancia se
registra ahí al crearse, para que AppNutricion pueda refrescarlas todas en
caliente cuando se cambia el ajuste desde Configuración Global, sin
reiniciar la app.
"""

import tkinter as tk

FONT_AYUDA = ("Segoe UI", 9)
COLOR_AYUDA_TEXTO = "#757575"
COLOR_ICONO = "#9E9E9E"
COLOR_TOOLTIP_BORDE = "#BDBDBD"
COLOR_TOOLTIP_BG = "#FFFDE7"
COLOR_TOOLTIP_FG = "#212121"
RETARDO_TOOLTIP_MS = 250


class AyudaContextual(tk.Frame):
    def __init__(self, parent, app, texto: str, wraplength: int = 500,
                 bg: str = "#F5F5F5", justify: str = "left"):
        super().__init__(parent, bg=bg)
        self._app = app
        self._texto = texto
        self._wraplength = wraplength
        self._tooltip: tk.Toplevel | None = None
        self._id_after: str | None = None

        self._lbl_texto = tk.Label(self, text=texto, font=FONT_AYUDA, bg=bg,
                                   fg=COLOR_AYUDA_TEXTO, wraplength=wraplength,
                                   justify=justify)
        self._lbl_icono = tk.Label(self, text="(?)", font=FONT_AYUDA, bg=bg,
                                   fg=COLOR_ICONO, cursor="question_arrow")
        self._lbl_icono.bind("<Enter>", self._programar_mostrar)
        self._lbl_icono.bind("<Leave>", self._ocultar)
        self._lbl_icono.bind("<ButtonPress>", self._ocultar)

        if not hasattr(app, "_ayudas_activas"):
            app._ayudas_activas = []
        app._ayudas_activas.append(self)
        self.actualizar()

    def actualizar(self):
        """Aplica el modo vigente (ConfiguracionGlobal.mostrar_ayudas) —
        se llama al crearse y de nuevo, en caliente, desde
        AppNutricion._actualizar_ayudas_global() al guardar el ajuste."""
        if not self.winfo_exists():
            return
        if self._app._config_global()["mostrar_ayudas"]:
            self._ocultar()
            self._lbl_icono.pack_forget()
            if not self._lbl_texto.winfo_ismapped():
                self._lbl_texto.pack(anchor="w")
        else:
            self._lbl_texto.pack_forget()
            if not self._lbl_icono.winfo_ismapped():
                self._lbl_icono.pack(anchor="w")

    def _programar_mostrar(self, event):
        self._cancelar_pendiente()
        # Copia las coordenadas: el objeto `event` de Tkinter no sobrevive
        # más allá del callback que lo recibe.
        x_root, y_root = event.x_root, event.y_root
        self._id_after = self.after(
            RETARDO_TOOLTIP_MS, lambda: self._mostrar_tooltip(x_root, y_root))

    def _cancelar_pendiente(self):
        if self._id_after is not None:
            self.after_cancel(self._id_after)
            self._id_after = None

    def _mostrar_tooltip(self, x_root: int, y_root: int):
        self._ocultar()
        tip = tk.Toplevel(self)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.config(bg=COLOR_TOOLTIP_BORDE)
        tk.Label(tip, text=self._texto, font=FONT_AYUDA, bg=COLOR_TOOLTIP_BG,
                 fg=COLOR_TOOLTIP_FG, wraplength=self._wraplength, justify="left",
                 padx=8, pady=6).pack(padx=1, pady=1)
        tip.update_idletasks()

        ancho_tip, alto_tip = tip.winfo_width(), tip.winfo_height()
        ancho_pant, alto_pant = tip.winfo_screenwidth(), tip.winfo_screenheight()
        x = min(x_root + 12, ancho_pant - ancho_tip - 4)
        y = min(y_root + 12, alto_pant - alto_tip - 4)
        tip.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self._tooltip = tip

    def _ocultar(self, event=None):
        self._cancelar_pendiente()
        if self._tooltip is not None:
            self._tooltip.destroy()
            self._tooltip = None
