"""
Material de empaque (primario/secundario/master/pallet) — análogo a
Ingrediente pero sin tabla nutricional: no es parte del árbol BOM de
nutrientes, solo del costeo de formatos de venta (fase futura, ver
auditoría sección "Formatos de Venta (SKUs) y Simulador de Orden").
"""

from __future__ import annotations

from sqlalchemy import Float, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base
from src.models.tipo_cambio import costo_neto_compra_clp

CATEGORIAS_EMPAQUE: dict[str, str] = {
    "primario":   "Primario",
    "secundario": "Secundario",
    "master":     "Master",
    "pallet":     "Pallet",
}


class Empaque(Base):
    __tablename__ = "empaques"
    __table_args__ = (
        UniqueConstraint("nombre", "categoria", name="_nombre_categoria_uc"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    codigo_sku: Mapped[str | None] = mapped_column(
        String, nullable=True, default=None, unique=True)
    nombre: Mapped[str] = mapped_column(String, nullable=False)
    categoria: Mapped[str] = mapped_column(
        String, default="primario", server_default="'primario'")
    unidad_base: Mapped[str] = mapped_column(
        String, default="unidad", server_default="'unidad'")
    unidad_compra: Mapped[str] = mapped_column(
        String, default="unidad", server_default="'unidad'")
    factor_conversion_compra: Mapped[float] = mapped_column(
        Float, default=1.0, server_default="1.0")
    merma_compra_pct: Mapped[float] = mapped_column(Float, default=0.0, server_default="0.0")
    precio_compra: Mapped[float] = mapped_column(Float, default=0.0, server_default="0.0")
    moneda: Mapped[str] = mapped_column(String, default="CLP", server_default="'CLP'")

    def costo_neto_unidad_base_clp(self, tipos_cambio: dict[str, float] | None = None) -> float:
        """Ver Ingrediente.costo_neto_unidad_base_clp — misma fórmula."""
        return costo_neto_compra_clp(self.precio_compra, self.factor_conversion_compra,
                                     self.merma_compra_pct, self.moneda, tipos_cambio)

    def __repr__(self) -> str:
        return f"<Empaque '{self.nombre}' ({self.categoria})>"
