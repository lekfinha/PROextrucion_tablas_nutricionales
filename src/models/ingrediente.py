from datetime import datetime, date
from typing import TYPE_CHECKING

from sqlalchemy import (String, Float, Integer, Boolean, DateTime, Date, JSON,
                        Text, UniqueConstraint, ForeignKey)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from src.database import Base

if TYPE_CHECKING:
    from src.models.micronutriente import IngredienteMicronutriente
    from src.models.categoria import Categoria


class IngredienteDocumento(Base):
    """
    Un archivo adjunto de un Ingrediente — ficha técnica, info nutricional,
    análisis de laboratorio... Relación 1:N porque muchos proveedores
    reparten la información en varios PDFs en vez de uno solo.
    """
    __tablename__ = "ingrediente_documentos"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ingrediente_id: Mapped[int] = mapped_column(
        ForeignKey("ingredientes.id", ondelete="CASCADE"), nullable=False)
    nombre_archivo: Mapped[str] = mapped_column(String)
    ruta_archivo: Mapped[str] = mapped_column(String)
    # Libre, no un enum: "Ficha Técnica" / "Info. Nutricional" / "Análisis Lab"
    # son solo las sugerencias del selector, no una lista cerrada.
    etiqueta_tipo: Mapped[str | None] = mapped_column(String, nullable=True, default=None)

    ingrediente: Mapped["Ingrediente"] = relationship(back_populates="documentos")


class Ingrediente(Base):
    """
    Materia prima pura (nodo hoja del BOM).

    Almacena la composición nutricional por cada 100g (macronutrientes como
    columnas fijas, micronutrientes como filas en ingrediente_micronutriente),
    costo por kg y datos de trazabilidad del proveedor.
    """
    __tablename__ = "ingredientes"
    __table_args__ = (
        UniqueConstraint('nombre', 'fabricante', name='_nombre_fabricante_uc'),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    nombre: Mapped[str] = mapped_column(String)
    fabricante: Mapped[str] = mapped_column(String, default="Genérico")
    critico: Mapped[bool] = mapped_column(Boolean, default=False)
    costo_kg: Mapped[float] = mapped_column(Float, default=0.0)
    # g/ml — para ingredientes cuya ficha reporta la tabla nutricional por
    # 100 ml (aceites, jarabes, concentrados...) en vez de por 100 g. Se usa
    # solo como ayuda de conversión en el formulario de ingreso; lo que se
    # guarda en las columnas de nutrientes de abajo SIEMPRE es por 100 g.
    densidad: Mapped[float | None] = mapped_column(
        Float, nullable=True, default=1.0, server_default="1.0")

    # Taxonomía compartida con Producto — ver src.models.categoria.Categoria.
    # Sin índice/enforcement especial: eliminar la categoría solo debe dejar
    # esto en NULL ("Sin categoría"), nunca arrastrar el ingrediente.
    categoria_id: Mapped[int | None] = mapped_column(
        ForeignKey("categorias.id"), nullable=True, default=None)
    categoria: Mapped["Categoria | None"] = relationship()

    # ── Trazabilidad ──────────────────────────────────────────────────────────
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, nullable=False)
    # Las fichas técnicas no caducan: son válidas hasta que el proveedor emita
    # una nueva versión. Solo se registra cuándo ingresó la ficha al sistema.
    fecha_ingreso_ficha: Mapped[date | None] = mapped_column(
        Date, nullable=True, default=date.today)
    # Vida útil de la materia prima, en días (hoja del árbol de vida útil).
    # Unidad base siempre en días — la UI convierte según
    # ConfiguracionGlobal.unidad_vida_util (ver src.ui.app).
    vida_util_dias: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None)

    # ── Etiquetado: alérgenos, colorantes, edulcorantes, polialcoholes ────────
    # Códigos del catálogo src.etiquetado.DECLARABLES: alérgenos oficiales
    # (Res. Ex. 427/2010), colorantes de rotulación destacada (Art. 136),
    # edulcorantes no nutritivos (Art. 146) y polialcoholes (Art. 151).
    # Reasignar la lista completa al editar — SQLAlchemy no detecta
    # mutaciones in-place de una columna JSON.
    declarables: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False, server_default="'[]'")
    # Cafeína añadida o taurina (bebidas energéticas/fantasía, Art. 106 bis):
    # dispara la leyenda de advertencia, no es parte del catálogo anterior
    # porque no tiene un "nombre declarado" propio en la lista de ingredientes.
    cafeina_taurina: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0")
    # Advertencia de contaminación cruzada, tal como irá impresa.
    # Ej: "Puede contener maní." / "Elaborado en líneas que procesan leche."
    trazas: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)

    # Requerimientos alimentarios. El producto final solo los hereda si TODAS
    # sus materias primas los cumplen, por eso el default conservador es False.
    halal:         Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    kosher:        Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    vegetariano:   Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    vegano:        Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    apto_celiacos: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

    # ── Calorías y Proteínas ──────────────────────────────────────────────────
    energia_kcal: Mapped[float] = mapped_column(Float, default=0.0)
    proteinas_g: Mapped[float] = mapped_column(Float, default=0.0)

    # ── Desglose de Grasas ────────────────────────────────────────────────────
    grasa_total_g: Mapped[float] = mapped_column(Float, default=0.0)
    grasa_saturada_g: Mapped[float] = mapped_column(Float, default=0.0)
    grasa_monoinsaturada_g: Mapped[float] = mapped_column(Float, default=0.0)
    grasa_poliinsaturada_g: Mapped[float] = mapped_column(Float, default=0.0)
    acidos_grasos_trans_g: Mapped[float] = mapped_column(Float, default=0.0)
    colesterol_mg: Mapped[float] = mapped_column(Float, default=0.0)

    # ── Desglose de Carbohidratos ─────────────────────────────────────────────
    carbohidratos_disp_g: Mapped[float] = mapped_column(Float, default=0.0)
    azucares_totales_g: Mapped[float] = mapped_column(Float, default=0.0)
    # ¿El azúcar de este ingrediente es un endulzante agregado a la mezcla
    # (sacarosa, jarabes, dextrosa...) o es intrínseco de una materia prima
    # natural (puré/jugo de fruta...)? Un mismo ingrediente es siempre
    # enteramente uno u otro — no se declara en gramos aparte, se deriva de
    # este flag (ver Ingrediente.azucares_anadidos_g).
    es_azucar_anadido: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    sorbitol_g: Mapped[float] = mapped_column(Float, default=0.0)
    maltitol_g: Mapped[float] = mapped_column(Float, default=0.0)

    # ── Desglose de Fibra ─────────────────────────────────────────────────────
    fibra_dietetica_g: Mapped[float] = mapped_column(Float, default=0.0)
    fibra_soluble_g: Mapped[float] = mapped_column(Float, default=0.0)
    fibra_insoluble_g: Mapped[float] = mapped_column(Float, default=0.0)

    # ── Otros ─────────────────────────────────────────────────────────────────
    sodio_mg: Mapped[float] = mapped_column(Float, default=0.0)
    humedad_porcentaje: Mapped[float] = mapped_column(Float, default=0.0)

    # ── Micronutrientes nativos (vitaminas y minerales por 100g) ─────────────
    micronutrientes: Mapped[list["IngredienteMicronutriente"]] = relationship(
        back_populates="ingrediente",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    # ── Documentos adjuntos (fichas técnicas, info nutricional, análisis) ────
    documentos: Mapped[list[IngredienteDocumento]] = relationship(
        back_populates="ingrediente",
        cascade="all, delete-orphan",
        order_by=IngredienteDocumento.id,
    )

    @property
    def id_unico(self) -> str:
        return f"{self.nombre} - {self.fabricante}"

    @property
    def azucares_anadidos_g(self) -> float:
        """Azúcares añadidos por 100g — todo o nada: ver es_azucar_anadido."""
        return self.azucares_totales_g if self.es_azucar_anadido else 0.0

    def __repr__(self) -> str:
        return f"<Ingrediente '{self.nombre}' ({self.fabricante})>"