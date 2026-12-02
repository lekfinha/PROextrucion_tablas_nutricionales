"""
EntryConPlaceholder — Entry con un texto de ejemplo (placeholder) mostrado
en gris claro mientras está vacío, que desaparece al enfocarlo/escribir y
vuelve a aparecer si se deja vacío otra vez. El ejemplo NUNCA cuenta como
valor real: `.get()` devuelve "" mientras se muestra, así que todo el
código que ya lee estos campos (guardado, recálculo en vivo, etc.) sigue
funcionando sin cambios — ve "vacío" exactamente como antes.
"""

import tkinter as tk

COLOR_PLACEHOLDER = "#9E9E9E"


class EntryConPlaceholder(tk.Entry):
    def __init__(self, parent, placeholder: str, color_normal: str = "#212121", **kwargs):
        super().__init__(parent, fg=color_normal, **kwargs)
        self._placeholder = placeholder
        self._color_normal = color_normal
        self.bind("<FocusIn>", self._al_enfocar)
        self.bind("<FocusOut>", self._al_desenfocar)
        self._mostrar_placeholder()

    def _mostrando_placeholder(self) -> bool:
        return str(self.cget("fg")) == COLOR_PLACEHOLDER

    def _mostrar_placeholder(self):
        tk.Entry.delete(self, 0, tk.END)
        tk.Entry.insert(self, 0, self._placeholder)
        self.config(fg=COLOR_PLACEHOLDER)

    def _al_enfocar(self, _event=None):
        if self._mostrando_placeholder():
            tk.Entry.delete(self, 0, tk.END)
            self.config(fg=self._color_normal)

    def _al_desenfocar(self, _event=None):
        if not tk.Entry.get(self):
            self._mostrar_placeholder()

    def get(self) -> str:
        return "" if self._mostrando_placeholder() else tk.Entry.get(self)

    def delete(self, first, last=None):
        # Cualquier delete() explícito — p.ej. al cargar un valor real
        # existente, siempre seguido de insert() — ya no es el ejemplo.
        self.config(fg=self._color_normal)
        tk.Entry.delete(self, first, last)
