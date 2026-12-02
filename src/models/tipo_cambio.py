"""
Catálogo de tipos de cambio y helper de costeo de compra compartido por
Ingrediente y Empaque — ver auditoría, sección "Preparación para el Módulo
de Costos en 3 Niveles / Insumos y Empaques".
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, String
from sqlalchemy.orm import Mapped, mapped_column

from src.database import Base

# Monedas soportadas de entrada — la base de costeo interna siempre es CLP.
MONEDAS = ("CLP", "USD", "EUR")


class TipoCambio(Base):
    """
    Cuántos CLP vale 1 unidad de `moneda`. CLP siempre vale 1.0 (ancla).
    USD/EUR nacen en 1.0 como placeholder explícito — alguien de planta debe
    actualizarlos a la tasa vigente antes de confiar en un costo en esas
    monedas; no se inventa aquí un valor de mercado.
    """
    __tablename__ = "tipos_cambio"

    moneda: Mapped[str] = mapped_column(String, primary_key=True)
    tasa_clp: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    fecha_actualizacion: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, nullable=False)

    def __repr__(self) -> str:
        return f"<TipoCambio {self.moneda}=CLP {self.tasa_clp}>"


def costo_neto_compra_clp(precio_compra: float, factor_conversion_compra: float,
                          merma_compra_pct: float, moneda: str,
                          tipos_cambio: dict[str, float] | None) -> float:
    """
    Costo neto por unidad_base, en CLP, de un insumo/empaque comprado.

    `precio_compra`: precio por unidad_compra, en `moneda`.
    `factor_conversion_compra`: cuántas unidad_base trae una unidad_compra
      (ej. saco de 25 kg, unidad_compra="saco", unidad_base="kg" → 25.0).
    `merma_compra_pct`: fracción (0–1) de lo comprado que se pierde antes de
      poder usarse (ej. humedad residual que se tamiza).
    `tipos_cambio`: {"USD": tasa_clp, ...} — moneda ausente o `None` se
    asume tasa 1.0 (ver TipoCambio: no hay una tasa de mercado implícita).
    """
    if merma_compra_pct >= 1.0:
        raise ValueError(f"merma_compra_pct {merma_compra_pct} >= 1.0 es imposible.")
    if factor_conversion_compra <= 0:
        raise ValueError(
            f"factor_conversion_compra {factor_conversion_compra} debe ser > 0.")
    costo_por_unidad_base = precio_compra / factor_conversion_compra
    if merma_compra_pct > 0:
        costo_por_unidad_base /= (1.0 - merma_compra_pct)
    tasa = 1.0 if moneda == "CLP" else (tipos_cambio or {}).get(moneda, 1.0)
    return costo_por_unidad_base * tasa
