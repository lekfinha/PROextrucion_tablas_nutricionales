"""
Taxonomía compartida entre Ingrediente y Producto, administrable sin tocar
código (ver AppNutricion.mostrar_gestor_categorias). Ej: Harinas,
Endulzantes, Sazonadores — un ingrediente suelto y un producto compuesto de
uso interno pueden convivir bajo la misma categoría.
"""

from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base


class Categoria(Base):
    __tablename__ = "categorias"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String, nullable=False, unique=True)

    def __repr__(self) -> str:
        return f"<Categoria '{self.nombre}'>"
