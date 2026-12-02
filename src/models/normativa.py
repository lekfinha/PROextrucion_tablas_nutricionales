"""
Normativa — perfil regulatorio de etiquetado nutricional, serializado como
JSON en `configuracion_json` (ver src.normativas.PERFIL_CL_RSA para la
estructura completa de 8 bloques y src.normativas para el motor que lo
consume). Permite representar marcos normativos de distintos países sin
tocar el motor de cálculo: una normativa nueva es una fila nueva, no código
nuevo.

`es_activa`: la normativa global por defecto — un Producto sin
`normativa_id` propio se evalúa contra ella. `es_sistema`: perfiles base
(ej. "CL_RSA") que el seed automático recrea si faltan; protege contra un
borrado accidental desde una futura UI de gestión.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base


class Normativa(Base):
    __tablename__ = "normativas"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    codigo: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    nombre: Mapped[str] = mapped_column(String, nullable=False)
    pais: Mapped[str] = mapped_column(String, nullable=False)
    descripcion: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    # Texto JSON — ver src.normativas para el esquema de 8 bloques y las
    # funciones que lo leen (calcular_sellos_json, evaluar_micronutrientes_json,
    # consolidar_etiquetado(perfil=...), validar_alimento_infantil(perfil=...)).
    configuracion_json: Mapped[str] = mapped_column(Text, nullable=False)
    es_activa: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    es_sistema: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, nullable=False)
    fecha_actualizacion: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)

    def __repr__(self) -> str:
        return f"<Normativa '{self.codigo}' ({self.pais}) activa={self.es_activa}>"
