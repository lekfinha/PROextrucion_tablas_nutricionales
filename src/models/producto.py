"""
Modelo unificado: Producto (nodo del árbol BOM).

Reemplaza SubProducto + ProductoFinal con un solo modelo self-referential.
Un Producto puede contener Ingredientes directos y/o otros Productos como
componentes, permitiendo composición recursiva infinita.

Ejemplo: "Barra de Cereal bañada en chocolate" contiene:
  - "PT Granel" (otro Producto) al 80%
  - "Cobertura Chocolate" (otro Producto) al 20%

Y "PT Granel" contiene:
  - "Extrusión" (Producto) al 70%
  - "Jarabe" (Producto) al 30%

Que a su vez "Extrusión" contiene Ingredientes puros.

Matemática (idéntica al Excel original de Pro Extrusion):

NUTRICIONAL:
  1. Suma ponderada lineal de nutrientes
  2. Humedad ponderada = Σ (proporción × humedad)
  3. Merma = humedad_ponderada − humedad_final
  4. Factor concentración = 1 / (1 − merma)
  5. Nutriente final = suma_lineal × factor

COSTOS:
  1. Costo base = suma ponderada de costos
  2. Cascada secuencial de CostoOperativo
     - Porcentual: costo / (1 − valor)
     - Fijo: costo + valor
"""

from __future__ import annotations

from datetime import datetime, date
from typing import TYPE_CHECKING

from sqlalchemy import (Boolean, DateTime, Date, Float, ForeignKey, Integer,
                         String, Text, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database import Base

if TYPE_CHECKING:
    from src.models.ingrediente import Ingrediente
    from src.models.micronutriente import ProductoMicronutriente
    from src.models.categoria import Categoria


# ──────────────────────────────────────────────────────────────────────────────
# Campos nutricionales que se propagan en el árbol BOM
# Orden: Colesterol agrupado bajo Grasas (RSA Art 115)
# ──────────────────────────────────────────────────────────────────────────────

NUTRIENTES = [
    "energia_kcal",
    "proteinas_g",
    "grasa_total_g",
    "grasa_saturada_g",
    "grasa_monoinsaturada_g",
    "grasa_poliinsaturada_g",
    "acidos_grasos_trans_g",
    "colesterol_mg",
    "carbohidratos_disp_g",
    "azucares_totales_g",
    "azucares_anadidos_g",
    "sorbitol_g",
    "maltitol_g",
    "fibra_dietetica_g",
    "fibra_soluble_g",
    "fibra_insoluble_g",
    "sodio_mg",
]

# Umbral de declaración de micronutrientes en la tabla nutricional.
# RSA Art 118: se declaran solo los que aportan >= 5% de la DDR por porción.
UMBRAL_DECLARACION_DDR = 5.0

# Clasificación del Producto por tipo de alimento (RSA D.S. 977/1996, Título
# XXVIII para "infantil"). Determina qué validaciones normativas adicionales
# se aplican en la Tabla Nutricional — ver src.normativas.validar_alimento_infantil.
# "mascotas" existe como valor posible pero el formulario no deja elegirlo
# todavía (ver AppNutricion._prod_tipo_alimento_cambiado).
TIPOS_ALIMENTO: dict[str, str] = {
    "adulto":   "Adulto",
    "infantil": "Infantil / Bebés",
    "mascotas": "Mascotas (Próximamente)",
}

# Etiquetas legibles — colesterol indentado bajo grasas
ETIQUETAS_NUTRIENTES: dict[str, str] = {
    "energia_kcal":             "Energía (kcal)",
    "proteinas_g":              "Proteínas (g)",
    "grasa_total_g":            "Grasa Total (g)",
    "grasa_saturada_g":         "    Grasa Saturada (g)",
    "grasa_monoinsaturada_g":   "    Grasa Monoinsaturada (g)",
    "grasa_poliinsaturada_g":   "    Grasa Poliinsaturada (g)",
    "acidos_grasos_trans_g":    "    Ácidos Grasos Trans (g)",
    "colesterol_mg":            "    Colesterol (mg)",
    "carbohidratos_disp_g":     "H. de Carbono Disponibles (g)",
    "azucares_totales_g":       "    Azúcares Totales (g)",
    "azucares_anadidos_g":      "        Azúcares Añadidos (g)",
    "sorbitol_g":               "    Sorbitol (g)",
    "maltitol_g":               "    Maltitol (g)",
    "fibra_dietetica_g":        "Fibra Dietética (g)",
    "fibra_soluble_g":          "    Fibra Soluble (g)",
    "fibra_insoluble_g":        "    Fibra Insoluble (g)",
    "sodio_mg":                 "Sodio (mg)",
}


# ──────────────────────────────────────────────────────────────────────────────
# Tabla de asociación: Producto ↔ Ingrediente
# ──────────────────────────────────────────────────────────────────────────────

class RecetaIngrediente(Base):
    """
    Qué fracción (0.0–1.0) de un Ingrediente forma parte de un Producto.
    Ejemplo: Harina de Arroz al 35.75% → proporcion = 0.3575
    """
    __tablename__ = "receta_ingrediente"

    producto_id: Mapped[int] = mapped_column(
        ForeignKey("productos.id", ondelete="CASCADE"),
        primary_key=True,
    )
    ingrediente_id: Mapped[int] = mapped_column(
        ForeignKey("ingredientes.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    proporcion: Mapped[float] = mapped_column(Float, default=0.0)

    producto: Mapped["Producto"] = relationship(
        back_populates="receta_ingredientes")
    ingrediente: Mapped["Ingrediente"] = relationship()


# ──────────────────────────────────────────────────────────────────────────────
# Tabla de asociación: Producto ↔ Producto (self-referential)
# ──────────────────────────────────────────────────────────────────────────────

class RecetaProducto(Base):
    """
    Composición recursiva: un Producto (padre) contiene otro Producto (hijo).
    Ejemplo: "PT Granel" contiene 70% de "Extrusión" y 30% de "Jarabe".
    """
    __tablename__ = "receta_producto"

    padre_id: Mapped[int] = mapped_column(
        ForeignKey("productos.id", ondelete="CASCADE"),
        primary_key=True,
    )
    hijo_id: Mapped[int] = mapped_column(
        ForeignKey("productos.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    proporcion: Mapped[float] = mapped_column(Float, default=0.0)

    padre: Mapped["Producto"] = relationship(
        "Producto", foreign_keys=[padre_id],
        back_populates="receta_productos",
    )
    hijo: Mapped["Producto"] = relationship(
        "Producto", foreign_keys=[hijo_id],
    )


# ──────────────────────────────────────────────────────────────────────────────
# Cascada de Costos Operativos (una sola tabla para todos los productos)
# ──────────────────────────────────────────────────────────────────────────────

class CostoOperativo(Base):
    """
    Un paso en la cascada de costos de un Producto.

    - tipo = "porcentual": costo_nuevo = costo_anterior / (1 − valor)
      Ejemplo: Tamizado pierde 1% → valor = 0.01

    - tipo = "fijo": costo_nuevo = costo_anterior + valor
      Ejemplo: Energía suma $200 CLP/kg → valor = 200
    """
    __tablename__ = "costos_operativos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True,
                                    autoincrement=True)
    producto_id: Mapped[int] = mapped_column(
        ForeignKey("productos.id", ondelete="CASCADE"),
    )
    nombre: Mapped[str] = mapped_column(String, nullable=False)
    tipo: Mapped[str] = mapped_column(String, nullable=False)
    valor: Mapped[float] = mapped_column(Float, default=0.0)
    orden: Mapped[int] = mapped_column(Integer, default=0)

    producto: Mapped["Producto"] = relationship(
        back_populates="costos_operativos")

    def aplicar(self, costo_entrada: float) -> float:
        """Aplica este paso al costo de entrada y retorna el costo de salida."""
        if self.tipo == "porcentual":
            if self.valor >= 1.0:
                raise ValueError(
                    f"CostoOperativo '{self.nombre}': valor porcentual "
                    f"{self.valor} debe ser < 1.0.")
            return costo_entrada / (1.0 - self.valor)
        elif self.tipo == "fijo":
            return costo_entrada + self.valor
        else:
            raise ValueError(f"Tipo '{self.tipo}' no reconocido.")

    def __repr__(self) -> str:
        return (f"<CostoOperativo '{self.nombre}' tipo={self.tipo} "
                f"valor={self.valor} orden={self.orden}>")


# ──────────────────────────────────────────────────────────────────────────────
# Modelo principal: Producto (nodo unificado del BOM)
# ──────────────────────────────────────────────────────────────────────────────

class Producto(Base):
    """
    No hay distinción entre producto intermedio y producto terminado: un
    Producto es un Producto, y cualquiera puede etiquetarse o usarse como
    componente de otro. Su receta mezcla libremente:
    - Ingredientes puros (vía receta_ingredientes)
    - Otros Productos (vía receta_productos) — composición recursiva

    Atributos clave:
    - humedad_final: fracción (0.0–1.0) de humedad post-proceso
    - critico: bool — afecta sellos de advertencia. Auto-detectable.
    """
    __tablename__ = "productos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True,
                                    autoincrement=True)
    nombre: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    descripcion: Mapped[str | None] = mapped_column(Text, default="")
    critico: Mapped[bool] = mapped_column(Boolean, default=False)
    # Clasificación comercial: ¿se vende tal cual (Producto Terminado) o es
    # una preparación de uso interno? No afecta la receta — cualquier
    # Producto, sea o no vendible, puede seguir siendo componente de otro.
    es_vendible: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="1")

    # Datos de etiquetado
    porcion_g: Mapped[float] = mapped_column(Float, default=25.0)
    gramaje_g: Mapped[float] = mapped_column(Float, default=200.0)

    # Humedad final post-proceso como fracción (ej: 0.03 = 3%)
    humedad_final: Mapped[float] = mapped_column(Float, default=0.0)

    # Riesgo de contaminación cruzada propio del proceso o la línea donde se
    # elabora este nodo. Sube hasta la raíz igual que el de los ingredientes.
    trazas: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)

    # Clasificación por tipo de alimento — ver TIPOS_ALIMENTO. Habilita las
    # validaciones normativas de alimentos infantiles en la Tabla Nutricional.
    tipo_alimento: Mapped[str] = mapped_column(
        String, default="adulto", server_default="'adulto'")

    # Taxonomía compartida con Ingrediente — ver src.models.categoria.Categoria.
    categoria_id: Mapped[int | None] = mapped_column(
        ForeignKey("categorias.id"), nullable=True, default=None)
    categoria: Mapped["Categoria | None"] = relationship()

    # Trazabilidad
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, nullable=False)
    # Sobrescritura manual de la vida útil, en días. Si es None se usa la
    # calculada en cascada desde los componentes. Unidad base siempre en
    # días — la UI convierte según ConfiguracionGlobal.unidad_vida_util.
    vida_util_dias_override: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None)

    # ── Control de versiones ──────────────────────────────────────────────────
    # Todas las versiones de "el mismo" producto comparten familia_id — el de
    # la v1 (su propio id). Sin FK real a propósito: una versión vieja debe
    # poder seguir existiendo aunque la v1 que le dio origen se borre.
    # "¿Qué versión referencia este padre?" no depende de esto — eso ya lo fija
    # RecetaProducto.hijo_id apuntando al id exacto de la versión elegida.
    familia_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    version_numero: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    version_nota: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)

    # Borrador: receta guardada incompleta a propósito (suma != 100%, campos
    # pendientes) para no perder el progreso. Se excluye de los cálculos/
    # validaciones de catálogo normales hasta que se guarde como definitivo.
    es_borrador: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

    # ── Relaciones ORM ────────────────────────────────────────────────────────
    receta_ingredientes: Mapped[list[RecetaIngrediente]] = relationship(
        back_populates="producto",
        cascade="all, delete-orphan",
    )
    receta_productos: Mapped[list[RecetaProducto]] = relationship(
        "RecetaProducto",
        foreign_keys=[RecetaProducto.padre_id],
        back_populates="padre",
        cascade="all, delete-orphan",
    )
    costos_operativos: Mapped[list[CostoOperativo]] = relationship(
        back_populates="producto",
        cascade="all, delete-orphan",
        order_by="CostoOperativo.orden",
    )
    micronutrientes: Mapped[list["ProductoMicronutriente"]] = relationship(
        back_populates="producto",
        cascade="all, delete-orphan",
    )

    # ══════════════════════════════════════════════════════════════════════════
    # CÁLCULOS NUTRICIONALES
    # ══════════════════════════════════════════════════════════════════════════

    def _humedad_ponderada(self) -> float:
        """Σ (proporción × humedad) de todos los componentes."""
        humedad = 0.0
        for rel in self.receta_ingredientes:
            humedad += rel.proporcion * rel.ingrediente.humedad_porcentaje
        for comp in self.receta_productos:
            humedad += comp.proporcion * comp.hijo.humedad_final
        return humedad

    def merma(self) -> float:
        """merma = humedad_ponderada − humedad_final"""
        return max(0.0, self._humedad_ponderada() - self.humedad_final)

    def factor_concentracion(self) -> float:
        """factor = 1 / (1 − merma)"""
        m = self.merma()
        if m >= 1.0:
            raise ValueError(
                f"Producto '{self.nombre}': merma {m} >= 1.0 es imposible.")
        return 1.0 / (1.0 - m) if m > 0 else 1.0

    def tabla_nutricional_100g(self) -> dict[str, float]:
        """
        Nutrientes por 100g del producto.

        1. Suma ponderada lineal de ingredientes directos
        2. Suma ponderada lineal de productos hijos (sus tablas ya incluyen concentración)
        3. Multiplicar por factor de concentración
        """
        acumulado: dict[str, float] = {n: 0.0 for n in NUTRIENTES}

        for rel in self.receta_ingredientes:
            ing = rel.ingrediente
            for nutriente in NUTRIENTES:
                acumulado[nutriente] += rel.proporcion * getattr(ing, nutriente, 0.0)

        for comp in self.receta_productos:
            hijo_tabla = comp.hijo.tabla_nutricional_100g()
            for nutriente in NUTRIENTES:
                acumulado[nutriente] += comp.proporcion * hijo_tabla[nutriente]

        factor = self.factor_concentracion()
        if factor != 1.0:
            for nutriente in NUTRIENTES:
                acumulado[nutriente] *= factor

        return acumulado

    def tabla_nutricional_porcion(self, porcion_g: float | None = None) -> dict[str, float]:
        """Nutrientes escalados a la porción (default: self.porcion_g)."""
        pg = porcion_g if porcion_g is not None else self.porcion_g
        base = self.tabla_nutricional_100g()
        factor = pg / 100.0
        return {n: v * factor for n, v in base.items()}

    def humedad_porcentaje_display(self) -> float:
        """Humedad final como porcentaje para mostrar en UI."""
        return self.humedad_final * 100.0

    # ══════════════════════════════════════════════════════════════════════════
    # MICRONUTRIENTES DINÁMICOS (RSA Art 118)
    # ══════════════════════════════════════════════════════════════════════════

    def micronutrientes_agregados_100g(self) -> dict[int, dict]:
        """
        Micronutrientes que aporta el árbol BOM, por 100 g de este producto.

        Mismo algoritmo que tabla_nutricional_100g(): suma ponderada de los
        aportes de los ingredientes directos y de los productos hijos, todo
        escalado por el factor de concentración — el agua que se evapora en la
        extrusión concentra las vitaminas y minerales igual que los macros.

        Retorna {micronutriente_id: {"micro": Micronutriente, "cantidad_100g": float}}
        """
        acumulado: dict[int, dict] = {}

        def _sumar(micro, cantidad: float) -> None:
            reg = acumulado.setdefault(
                micro.id, {"micro": micro, "cantidad_100g": 0.0})
            reg["cantidad_100g"] += cantidad

        for rel in self.receta_ingredientes:
            for im in rel.ingrediente.micronutrientes:
                _sumar(im.micronutriente, rel.proporcion * im.cantidad_100g)

        # Los hijos aportan su valor efectivo (BOM + sus propias declaraciones),
        # que ya viene concentrado por el factor del hijo.
        for comp in self.receta_productos:
            for reg in comp.hijo.micronutrientes_efectivos_100g().values():
                _sumar(reg["micro"], comp.proporcion * reg["cantidad_100g"])

        factor = self.factor_concentracion()
        if factor != 1.0:
            for reg in acumulado.values():
                reg["cantidad_100g"] *= factor

        return acumulado

    def micronutrientes_efectivos_100g(self) -> dict[int, dict]:
        """
        Micronutrientes totales por 100 g: lo que aporta el BOM combinado con
        las declaraciones propias del producto (ProductoMicronutriente).

        Regla de combinación:
        - es_adicionado=True  → la declaración es una fortificación y se SUMA
          al aporte nativo de las materias primas.
        - es_adicionado=False → la declaración es un valor medido u oficial
          (ej. análisis de laboratorio) y REEMPLAZA al valor calculado, que
          siempre es una estimación.

        Retorna {micronutriente_id: {"micro", "cantidad_100g", "destacado",
                                     "es_adicionado", "origen"}}
        """
        efectivo: dict[int, dict] = {
            mid: {
                "micro":         reg["micro"],
                "cantidad_100g": reg["cantidad_100g"],
                "destacado":     False,
                "es_adicionado": False,
                "origen":        "bom",
            }
            for mid, reg in self.micronutrientes_agregados_100g().items()
        }

        for pm in self.micronutrientes:
            micro = pm.micronutriente
            nativo = efectivo.get(micro.id, {}).get("cantidad_100g", 0.0)
            efectivo[micro.id] = {
                "micro":         micro,
                "cantidad_100g": (nativo + pm.cantidad_100g if pm.es_adicionado
                                  else pm.cantidad_100g),
                "destacado":     pm.destacado_en_envase,
                "es_adicionado": pm.es_adicionado,
                "origen":        "fortificado" if pm.es_adicionado else "declarado",
            }

        return efectivo

    def tabla_micronutrientes_filtrada(
        self, porcion_g: float | None = None,
    ) -> list[dict]:
        """
        Micronutrientes declarables en la tabla nutricional impresa.

        RSA Art 118: solo se declara un micronutriente si aporta al menos el
        5% de su DDR por porción. Los que quedan por debajo se omiten, salvo
        que estén destacados en el envase (ahí la declaración es obligatoria).

        Fórmula % DDR (RSA Art 115/118):
          ((cantidad_por_100g / 100) * tamaño_porción) / valor_ddr * 100

        Retorna: [{"nombre", "cantidad_100g", "cantidad_porcion",
                   "unidad", "pct_ddr", "destacado", "es_adicionado",
                   "origen"}, ...]  ordenado por el catálogo.
        """
        pg = porcion_g if porcion_g is not None else self.porcion_g
        factor = pg / 100.0
        resultado = []

        for reg in self.micronutrientes_efectivos_100g().values():
            micro = reg["micro"]
            cant_porcion = reg["cantidad_100g"] * factor
            pct_ddr = (cant_porcion / micro.ddr * 100.0) if micro.ddr > 0 else 0.0

            if pct_ddr >= UMBRAL_DECLARACION_DDR or reg["destacado"]:
                resultado.append({
                    "nombre":           micro.nombre,
                    "cantidad_100g":    reg["cantidad_100g"],
                    "cantidad_porcion": cant_porcion,
                    "unidad":           micro.unidad,
                    "pct_ddr":          pct_ddr,
                    "destacado":        reg["destacado"],
                    "es_adicionado":    reg["es_adicionado"],
                    "origen":           reg["origen"],
                })

        resultado.sort(key=lambda r: r["nombre"])
        return resultado

    def evaluar_descriptores_micronutrientes(
        self, porcion_g: float | None = None,
    ) -> list[str]:
        """
        Evalúa descriptores nutricionales legales (RSA Art 120) por porción,
        sobre el valor efectivo (BOM + declaraciones).

        - % DDR >= 20%                        → "Excelente fuente de {nombre}"
        - 10% <= % DDR < 20%                  → "Buena fuente de {nombre}"
        - es_adicionado=True AND % DDR >= 10% → "Fortificado en {nombre}"
        """
        pg = porcion_g if porcion_g is not None else self.porcion_g
        factor = pg / 100.0
        descriptores = []

        for reg in self.micronutrientes_efectivos_100g().values():
            micro = reg["micro"]
            cant_porcion = reg["cantidad_100g"] * factor
            pct_ddr = (cant_porcion / micro.ddr * 100.0) if micro.ddr > 0 else 0.0

            if pct_ddr >= 20.0:
                descriptores.append(f"Excelente fuente de {micro.nombre}")
            elif pct_ddr >= 10.0:
                descriptores.append(f"Buena fuente de {micro.nombre}")

            if reg["es_adicionado"] and pct_ddr >= 10.0:
                descriptores.append(f"Fortificado en {micro.nombre}")

        return sorted(descriptores)

    # ══════════════════════════════════════════════════════════════════════════
    # CÁLCULOS DE COSTOS
    # ══════════════════════════════════════════════════════════════════════════

    def costo_base_kg(self) -> float:
        """Suma ponderada de costos de ingredientes y productos hijos."""
        costo = 0.0
        for rel in self.receta_ingredientes:
            costo += rel.proporcion * rel.ingrediente.costo_kg
        for comp in self.receta_productos:
            costo += comp.proporcion * comp.hijo.costo_final_kg()
        return costo

    def costo_final_kg(self) -> float:
        """Costo final por kg después de la cascada de costos operativos."""
        costo = self.costo_base_kg()
        for paso in self.costos_operativos:
            costo = paso.aplicar(costo)
        return costo

    def costo_por_porcion(self) -> float:
        """Costo de una porción."""
        return self.costo_final_kg() * (self.porcion_g / 1000.0)

    def costo_empaque(self) -> float:
        """Costo del gramaje completo del empaque."""
        return self.costo_final_kg() * (self.gramaje_g / 1000.0)

    # ══════════════════════════════════════════════════════════════════════════
    # CRÍTICO — AUTO-DETECCIÓN
    # ══════════════════════════════════════════════════════════════════════════

    def critico_calculado(self) -> bool:
        """
        Auto-detecta si el producto debería ser 'crítico' basándose en
        si algún ingrediente en todo el árbol de receta tiene critico=True.
        """
        for rel in self.receta_ingredientes:
            if rel.ingrediente.critico:
                return True
        for comp in self.receta_productos:
            if comp.hijo.critico_calculado():
                return True
        return False

    # ══════════════════════════════════════════════════════════════════════════
    # VIDA ÚTIL EN CASCADA (días)
    #
    # Unidad base siempre en días — la UI convierte según
    # ConfiguracionGlobal.unidad_vida_util, estos cálculos no la conocen.
    #
    # - Ingrediente (hoja): vida_util_dias.
    # - Producto: mínimo de los días de todos sus componentes (ingredientes
    #   y productos hijos), propagado recursivamente hacia arriba.
    # - vida_util_dias_override permite fijar manualmente el valor (ej. por
    #   el proceso), sin afectar el cálculo ni el desglose de componentes.
    # ══════════════════════════════════════════════════════════════════════════

    def vida_util_dias_calculada(self) -> int | None:
        """Mínimo de días entre los componentes directos (None si no hay datos)."""
        valores = [c["dias"] for c in self.componentes_vida_util()
                   if c["dias"] is not None]
        return min(valores) if valores else None

    def vida_util_dias_efectiva(self) -> int | None:
        """Valor vigente: la sobrescritura manual si existe, si no la calculada."""
        if self.vida_util_dias_override is not None:
            return self.vida_util_dias_override
        return self.vida_util_dias_calculada()

    def componentes_vida_util(self) -> list[dict]:
        """
        Componentes de UN nivel, ordenados de menor a mayor duración
        (los que no tienen dato quedan al final).

        Cada elemento: {"tipo": "ingrediente"|"producto", "id", "nombre", "dias"}
        Para productos hijos, "dias" es su duración efectiva.
        """
        items = []
        for rel in self.receta_ingredientes:
            ing = rel.ingrediente
            items.append({"tipo": "ingrediente", "id": ing.id,
                          "nombre": ing.nombre, "dias": ing.vida_util_dias})
        for comp in self.receta_productos:
            h = comp.hijo
            items.append({"tipo": "producto", "id": h.id, "nombre": h.nombre,
                          "dias": h.vida_util_dias_efectiva()})
        items.sort(key=lambda c: (c["dias"] is None, c["dias"] or 0))
        return items

    # ══════════════════════════════════════════════════════════════════════════
    # CONTROL DE VERSIONES
    # ══════════════════════════════════════════════════════════════════════════

    @property
    def etiqueta_version(self) -> str:
        """Texto para el selector de versión: 'v1 (Original)' / 'v2 (Ajuste proteína)'."""
        base = f"v{self.version_numero}"
        if self.version_nota:
            return f"{base} ({self.version_nota})"
        return f"{base} (Original)" if self.version_numero == 1 else base

    # ══════════════════════════════════════════════════════════════════════════

    def __repr__(self) -> str:
        return f"<Producto id={self.id} nombre='{self.nombre}'>"


def arbol_contiene(session, raiz_id: int, objetivo_id: int) -> bool:
    """
    ¿El árbol BOM de `raiz_id` contiene a `objetivo_id` en algún nivel,
    directo o indirecto (vía receta_productos)? Usado al permutar un
    componente por un Producto — si el candidato ya contiene (o es) el
    producto cuya receta se está editando, insertarlo crearía un ciclo.
    """
    visitados: set[int] = set()

    def _recorrer(pid: int) -> bool:
        if pid in visitados:
            return False
        visitados.add(pid)
        p = session.get(Producto, pid)
        if p is None:
            return False
        for comp in p.receta_productos:
            if comp.hijo_id == objetivo_id or _recorrer(comp.hijo_id):
                return True
        return False

    return _recorrer(raiz_id)


def clonar_version(session, original: "Producto", nombre_nuevo: str,
                   nota: str | None = None, receta_override: list[dict] | None = None,
                   costos_override: list[dict] | None = None) -> "Producto":
    """
    Crea una nueva versión de `original`: datos generales iguales, en una
    fila propia — no modifica `original` ni a quienes lo referencian (su
    RecetaProducto.hijo_id sigue apuntando a la versión vieja).

    `receta_override`/`costos_override`: si se pasan (formato de
    src.ui.app — [{"tipo","id","nombre","pct"}, ...] / [{"nombre","tipo",
    "valor"}, ...], valores en %/0-100), la nueva versión nace con ESOS
    componentes/costos en vez de copiar los que `original` tiene guardados
    en la BD — así el editor puede clonar exactamente lo que el usuario
    está viendo en pantalla (aún no guardado), no la versión vieja.

    El llamador decide qué hacer con la nueva fila (ej. repuntar la receta
    del producto que se estaba editando para que use esta versión en vez de
    la anterior). Requiere session.flush() previo en `original` si viene de
    una edición en memoria aún no volcada a la BD.
    """
    siguiente = (session.query(func.max(Producto.version_numero))
                .filter(Producto.familia_id == original.familia_id).scalar() or 0) + 1
    nueva = Producto(
        nombre=nombre_nuevo,
        descripcion=original.descripcion,
        critico=original.critico,
        es_vendible=original.es_vendible,
        porcion_g=original.porcion_g,
        gramaje_g=original.gramaje_g,
        humedad_final=original.humedad_final,
        trazas=original.trazas,
        tipo_alimento=original.tipo_alimento,
        categoria_id=original.categoria_id,
        vida_util_dias_override=original.vida_util_dias_override,
        familia_id=original.familia_id,
        version_numero=siguiente,
        version_nota=nota,
    )
    session.add(nueva)
    session.flush()

    if receta_override is not None:
        for fila in receta_override:
            if fila["tipo"] == "ingrediente":
                session.add(RecetaIngrediente(producto_id=nueva.id,
                                              ingrediente_id=fila["id"],
                                              proporcion=fila["pct"] / 100.0))
            else:
                session.add(RecetaProducto(padre_id=nueva.id, hijo_id=fila["id"],
                                           proporcion=fila["pct"] / 100.0))
    else:
        for rel in original.receta_ingredientes:
            session.add(RecetaIngrediente(producto_id=nueva.id,
                                          ingrediente_id=rel.ingrediente_id,
                                          proporcion=rel.proporcion))
        for comp in original.receta_productos:
            session.add(RecetaProducto(padre_id=nueva.id, hijo_id=comp.hijo_id,
                                       proporcion=comp.proporcion))

    if costos_override is not None:
        for i, fila in enumerate(costos_override, 1):
            valor_db = (fila["valor"] / 100.0 if fila["tipo"] == "porcentual"
                       else fila["valor"])
            session.add(CostoOperativo(producto_id=nueva.id, nombre=fila["nombre"],
                                       tipo=fila["tipo"], valor=valor_db, orden=i))
        return nueva
    for co in original.costos_operativos:
        session.add(CostoOperativo(producto_id=nueva.id, nombre=co.nombre,
                                   tipo=co.tipo, valor=co.valor, orden=co.orden))
    return nueva
