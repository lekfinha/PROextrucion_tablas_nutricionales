"""
Configuración global de la planta — un único registro (id=1).

- unidad_vida_util: en qué unidad se MUESTRAN/INGRESAN los campos de vida
  útil en toda la app ("dias"/"semanas"/"meses"). La base de datos siempre
  guarda en días (Producto.vida_util_dias_override, Ingrediente.vida_util_dias);
  esto solo afecta la conversión de ida y vuelta en los formularios y vistas.
- texto_trazas_planta: leyenda única de contaminación cruzada de toda la
  fábrica (ya no se declara por ingrediente ni por producto individual —
  ver src.etiquetado.consolidar_etiquetado).
- planta_certificada_kosher/halal/sin_gluten: certificaciones VIGENTES de
  la fábrica — cumplir con los insumos no basta para declarar estas
  propiedades en el etiquetado si la planta no está certificada (ver
  src.normativas.validar_certificaciones_planta).
- mostrar_ayudas: si los textos explicativos largos de los formularios se
  muestran en línea (True) o se colapsan a un ícono (?) con tooltip (False)
  — ver src.ui.ayuda.AyudaContextual.
"""

from __future__ import annotations

from sqlalchemy import Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base

UNIDADES_VIDA_UTIL = ("dias", "semanas", "meses")


class ConfiguracionGlobal(Base):
    __tablename__ = "configuracion_global"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    unidad_vida_util: Mapped[str] = mapped_column(
        String, default="dias", server_default="'dias'")
    texto_trazas_planta: Mapped[str] = mapped_column(
        Text, default="", server_default="''")
    planta_certificada_kosher: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0")
    planta_certificada_halal: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0")
    planta_certificada_sin_gluten: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0")
    mostrar_ayudas: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="1")

    def __repr__(self) -> str:
        return (f"<ConfiguracionGlobal unidad_vida_util={self.unidad_vida_util!r} "
                f"texto_trazas_planta={self.texto_trazas_planta!r}>")
