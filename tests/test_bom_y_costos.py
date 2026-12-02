"""
Comportamiento del árbol BOM recursivo (Producto) y su cascada de costos —
referencia para el refactor de "Etapas de Proceso": estos tests deben seguir
pasando igual antes y después, porque todo lo nuevo es aditivo (valores por
defecto que reproducen exactamente el comportamiento de hoy).

Ejecutar:  pytest tests/test_bom_y_costos.py  (o  python -m tests.test_bom_y_costos)
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.database import Base
from src.models.ingrediente import Ingrediente
from src.models.empaque import Empaque
from src.models.producto import (Producto, RecetaIngrediente, RecetaProducto,
                                  CostoOperativo, CicloBomError)
from src.models import micronutriente  # noqa: F401  (registra los mappers)
from src.models import categoria  # noqa: F401  (registra los mappers)
from src.models import normativa  # noqa: F401  (registra los mappers)


def _engine():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine


def test_composicion_recursiva_multinivel():
    """Final = 50% Extrusión (70% Harina + 30% Azúcar) + 50% Azúcar directa."""
    engine = _engine()
    with Session(engine) as s:
        # Humedad en 0 a propósito: esta prueba es sobre la composición
        # recursiva (suma ponderada), no sobre la merma — esa se prueba
        # aparte en test_merma_por_evaporacion.
        harina = Ingrediente(nombre="Harina", fabricante="A", costo_kg=500.0,
                             energia_kcal=360.0, humedad_porcentaje=0.0)
        azucar = Ingrediente(nombre="Azúcar", fabricante="B", costo_kg=800.0,
                             energia_kcal=400.0, humedad_porcentaje=0.0)
        s.add_all([harina, azucar])
        s.flush()

        extrusion = Producto(nombre="Extrusión", humedad_final=0.0)
        extrusion.receta_ingredientes = [
            RecetaIngrediente(ingrediente=harina, proporcion=0.7),
            RecetaIngrediente(ingrediente=azucar, proporcion=0.3),
        ]
        final = Producto(nombre="Final", humedad_final=0.0)
        s.add_all([extrusion, final])
        s.flush()
        final.receta_productos = [RecetaProducto(hijo=extrusion, proporcion=0.5)]
        final.receta_ingredientes = [RecetaIngrediente(ingrediente=azucar, proporcion=0.5)]
        s.commit()

        energia_extrusion = 0.7 * 360.0 + 0.3 * 400.0
        energia_final_esperada = 0.5 * energia_extrusion + 0.5 * 400.0
        assert round(final.tabla_nutricional_100g()["energia_kcal"], 6) == \
            round(energia_final_esperada, 6)

        costo_extrusion = 0.7 * 500.0 + 0.3 * 800.0
        costo_final_esperado = 0.5 * costo_extrusion + 0.5 * 800.0
        assert round(final.costo_base_kg(), 6) == round(costo_final_esperado, 6)

    print("OK — composición recursiva multinivel (nutrientes + costo base)")


def test_merma_por_evaporacion():
    """humedad_ponderada 20%, humedad_final 5% → merma 15%, factor 1/0.85."""
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Masa Húmeda", fabricante="A",
                          humedad_porcentaje=0.20, energia_kcal=100.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Extruido", humedad_final=0.05)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        s.add(p)
        s.commit()

        assert round(p.merma(), 6) == 0.15
        assert round(p.factor_concentracion(), 6) == round(1.0 / 0.85, 6)
        assert round(p.tabla_nutricional_100g()["energia_kcal"], 6) == \
            round(100.0 / 0.85, 6)

    print("OK — merma por evaporación concentra los nutrientes")


def test_merma_mayor_o_igual_a_cien_por_ciento_es_invalida():
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Seco", fabricante="A", humedad_porcentaje=0.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Imposible", humedad_final=0.5)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        # humedad_ponderada (0.0) - humedad_final (0.5) < 0 → merma() = 0, no hay error.
        # Fuerza el caso imposible subiendo humedad_final por encima de la ponderada
        # no alcanza: hace falta humedad_ponderada > 1.0, que no es físicamente posible
        # por ingrediente — se prueba directo sobre merma()/factor_concentracion()
        # con una receta cuya ponderada SÍ supera humedad_final + 1.0.
        ing2 = Ingrediente(nombre="Puro Humedad", fabricante="B", humedad_porcentaje=1.0)
        s.add(ing2)
        s.flush()
        p2 = Producto(nombre="Imposible2", humedad_final=0.0)
        p2.receta_ingredientes = [RecetaIngrediente(ingrediente=ing2, proporcion=1.0)]
        s.add_all([p, p2])
        s.commit()

        try:
            p2.factor_concentracion()
        except ValueError as exc:
            assert "imposible" in str(exc) or ">= 1.0" in str(exc)
        else:
            raise AssertionError("debía rechazar una merma >= 1.0")

    print("OK — merma >= 100% se rechaza con un error claro")


def test_ciclo_en_receta_productos_no_cuelga():
    """Un Producto que se referencia a sí mismo (directa o vía otro nodo) debe
    levantar CicloBomError, no RecursionError."""
    engine = _engine()
    with Session(engine) as s:
        a = Producto(nombre="A", humedad_final=0.0)
        b = Producto(nombre="B", humedad_final=0.0)
        s.add_all([a, b])
        s.flush()
        # B contiene a A, y A contiene a B: ciclo de 2 nodos.
        a.receta_productos = [RecetaProducto(hijo=b, proporcion=1.0)]
        b.receta_productos = [RecetaProducto(hijo=a, proporcion=1.0)]
        s.commit()

        for metodo in ("tabla_nutricional_100g", "costo_base_kg",
                      "critico_calculado", "componentes_vida_util"):
            try:
                getattr(a, metodo)()
            except CicloBomError:
                pass
            else:
                raise AssertionError(f"{metodo} no detectó el ciclo")

    print("OK — ciclo en receta_productos levanta CicloBomError en todos los métodos")


def test_metodos_decorados_no_se_confunden_con_reentrada_del_mismo_nodo():
    """tabla_nutricional_100g() llama internamente a factor_concentracion() →
    merma() → _humedad_ponderada() sobre el MISMO self — eso no es un ciclo."""
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Simple", fabricante="A", humedad_porcentaje=0.1,
                          energia_kcal=50.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Simple", humedad_final=0.0)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        s.add(p)
        s.commit()

        # No debe levantar CicloBomError pese a la re-entrada sobre el mismo id.
        tabla = p.tabla_nutricional_100g()
        assert tabla["energia_kcal"] > 0

    print("OK — la re-entrada de un método decorado sobre el mismo nodo no es un falso ciclo")


def test_costo_cascada_porcentual_y_fijo():
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Base", fabricante="A", costo_kg=100.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Con Costos", humedad_final=0.0)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        p.costos_operativos = [
            CostoOperativo(nombre="Tamizado", tipo="porcentual", valor=0.01, orden=1),
            CostoOperativo(nombre="Energía", tipo="fijo", valor=20.0, orden=2),
        ]
        s.add(p)
        s.commit()

        esperado = (100.0 / (1.0 - 0.01)) + 20.0
        assert round(p.costo_final_kg(), 6) == round(esperado, 6)

    print("OK — cascada de costos porcentual + fijo, en orden")


def test_etapa_de_masa_concentra_nutrientes_y_encarece_el_costo():
    """merma_porcentual del 10% debe multiplicar nutrientes Y costo por
    1/0.9, exactamente igual que una merma por humedad — una sola fuente de
    verdad (factor_rendimiento_etapas), consumida por ambos cálculos."""
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Base", fabricante="A", costo_kg=100.0,
                          energia_kcal=50.0, humedad_porcentaje=0.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Con Merma Mecánica", humedad_final=0.0)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        p.costos_operativos = [
            CostoOperativo(nombre="Tamizado mecánico", tipo="fijo",
                          tipo_etapa="merma_porcentual", valor=0.10, orden=1),
        ]
        s.add(p)
        s.commit()

        factor_esperado = 1.0 / 0.90
        assert round(p.factor_rendimiento_etapas(), 6) == round(factor_esperado, 6)
        assert round(p.tabla_nutricional_100g()["energia_kcal"], 6) == \
            round(50.0 * factor_esperado, 6)
        assert round(p.costo_final_kg(), 6) == round(100.0 * factor_esperado, 6)

    print("OK — etapa de masa (merma_porcentual) concentra nutrientes y costo por igual")


def test_etapa_merma_fija_kg_usa_volumen_lote():
    """merma_fija_kg: 5 kg perdidos sobre un lote de 100 kg = 5% de merma."""
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Base", fabricante="A", costo_kg=200.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Con Merma de Arranque", humedad_final=0.0)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        p.costos_operativos = [
            CostoOperativo(nombre="Arranque de línea", tipo="fijo",
                          tipo_etapa="merma_fija_kg", valor=5.0,
                          volumen_lote_kg=100.0, orden=1),
        ]
        s.add(p)
        s.commit()

        assert round(p.factor_rendimiento_etapas(), 6) == round(1.0 / 0.95, 6)

    print("OK — merma_fija_kg se escala por volumen_lote_kg")


def test_etapas_de_costo_nuevas_equivalen_a_las_legadas():
    """costo_porcentual/costo_fijo_kg (tipo_etapa) deben dar el mismo
    resultado que "porcentual"/"fijo" (tipo legado) con el mismo valor."""
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Base", fabricante="A", costo_kg=100.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Costos Nuevos", humedad_final=0.0)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        p.costos_operativos = [
            CostoOperativo(nombre="Tamizado", tipo="fijo",
                          tipo_etapa="costo_porcentual", valor=0.01, orden=1),
            CostoOperativo(nombre="Energía", tipo="fijo",
                          tipo_etapa="costo_fijo_kg", valor=20.0, orden=2),
        ]
        s.add(p)
        s.commit()

        esperado = (100.0 / (1.0 - 0.01)) + 20.0
        assert round(p.costo_final_kg(), 6) == round(esperado, 6)

    print("OK — tipo_etapa costo_porcentual/costo_fijo_kg equivalen a los legados")


def test_etapa_de_masa_no_afecta_productos_sin_etapas():
    """Backward-compat explícito: factor_rendimiento_etapas() es 1.0 para
    cualquier Producto que no declare etapas de masa (todos los de hoy)."""
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Base", fabricante="A", costo_kg=100.0)
        s.add(ing)
        s.flush()
        p = Producto(nombre="Sin Etapas", humedad_final=0.0)
        p.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        s.add(p)
        s.commit()
        assert p.factor_rendimiento_etapas() == 1.0

    print("OK — sin etapas de masa, factor_rendimiento_etapas() es 1.0 (sin cambios)")


def test_ingrediente_costo_neto_default_igual_a_costo_kg():
    """
    Con los defaults de columna (kg/kg, factor 1.0, merma 0%, CLP),
    costo_neto_unidad_base_clp() == costo_kg — backward-compat con
    cualquier ingrediente ya cargado. default= de SQLAlchemy solo se
    aplica al flush, por eso se pasan explícitos aquí (no se abre sesión).
    """
    ing = Ingrediente(nombre="X", fabricante="A", costo_kg=321.5,
                      factor_conversion_compra=1.0, merma_compra_pct=0.0, moneda="CLP")
    assert ing.costo_neto_unidad_base_clp() == 321.5
    print("OK — costo_neto_unidad_base_clp() con defaults == costo_kg")


def test_ingrediente_costo_neto_con_conversion_merma_y_moneda():
    """Saco de 25 kg a USD 10, con 4% de merma de compra y tasa 900 CLP/USD."""
    ing = Ingrediente(nombre="Saco", fabricante="A", costo_kg=10.0,
                      unidad_compra="saco", factor_conversion_compra=25.0,
                      merma_compra_pct=0.04, moneda="USD")
    costo_por_kg_usd = (10.0 / 25.0) / (1.0 - 0.04)
    esperado_clp = costo_por_kg_usd * 900.0
    assert round(ing.costo_neto_unidad_base_clp({"USD": 900.0}), 6) == round(esperado_clp, 6)
    # Sin tabla de tipos de cambio: tasa 1.0 (no se inventa un valor de mercado).
    assert round(ing.costo_neto_unidad_base_clp(), 6) == round(costo_por_kg_usd, 6)
    print("OK — costo_neto_unidad_base_clp() con conversión de compra, merma y tipo de cambio")


def test_empaque_costo_neto():
    emp = Empaque(nombre="Bolsa", categoria="primario", precio_compra=50.0,
                 factor_conversion_compra=1.0, merma_compra_pct=0.0, moneda="CLP")
    assert emp.costo_neto_unidad_base_clp() == 50.0
    print("OK — Empaque.costo_neto_unidad_base_clp()")


if __name__ == "__main__":
    test_composicion_recursiva_multinivel()
    test_merma_por_evaporacion()
    test_merma_mayor_o_igual_a_cien_por_ciento_es_invalida()
    test_ciclo_en_receta_productos_no_cuelga()
    test_metodos_decorados_no_se_confunden_con_reentrada_del_mismo_nodo()
    test_costo_cascada_porcentual_y_fijo()
    test_etapa_de_masa_concentra_nutrientes_y_encarece_el_costo()
    test_etapa_merma_fija_kg_usa_volumen_lote()
    test_etapas_de_costo_nuevas_equivalen_a_las_legadas()
    test_etapa_de_masa_no_afecta_productos_sin_etapas()
    test_ingrediente_costo_neto_default_igual_a_costo_kg()
    test_ingrediente_costo_neto_con_conversion_merma_y_moneda()
    test_empaque_costo_neto()
