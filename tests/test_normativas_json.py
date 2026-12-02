"""
Motor Dinámico de Normativas Multi-País (JSON) — paridad exacta con la
lógica chilena de siempre y clonación/personalización de una normativa.

NOTA: database.asegurar_normativa_cl_rsa() (el seed real, contra
data/nutricion.db) se verificó a mano durante el desarrollo copiando la
base real a un archivo temporal — este archivo no la ejecuta contra la
base de verdad; construye la fila Normativa directamente en una BD en
memoria, que es lo que de verdad hace falta para probar el motor.

Ejecutar:  pytest tests/test_normativas_json.py
           python -m tests.test_normativas_json
"""

import json

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.database import Base
from src.models.ingrediente import Ingrediente
from src.models.producto import Producto, RecetaIngrediente, RecetaProducto
from src.models.normativa import Normativa
from src.models import micronutriente, categoria  # noqa: F401  (registra los mappers)
from src.etiquetado import consolidar_etiquetado
from src.normativas import (PERFIL_CL_RSA, obtener_perfil_cl_rsa, calcular_sellos,
                            calcular_sellos_json, evaluar_micronutrientes_json,
                            validar_alimento_infantil, redondear_valor_json)
from src.utils.redondeo import redondear_minsal


def _engine():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine


def _normativa_desde_perfil(session, codigo: str, perfil: dict, es_activa: bool = False) -> Normativa:
    norm = Normativa(codigo=codigo, nombre=perfil["metadata"]["nombre"],
                     pais=perfil["metadata"]["pais"],
                     configuracion_json=json.dumps(perfil, ensure_ascii=False),
                     es_activa=es_activa, es_sistema=False)
    session.add(norm)
    session.flush()
    return norm


# ──────────────────────────────────────────────────────────────────────────────
# Paridad: perfil CL_RSA (ida y vuelta por JSON) == lógica chilena hardcodeada
# ──────────────────────────────────────────────────────────────────────────────

def test_paridad_sellos_cl_rsa_via_json_guardado():
    """calcular_sellos("Chile...") (el camino de siempre) debe dar
    IDÉNTICO resultado que calcular_sellos_json() sobre el perfil CL_RSA
    reconstruido desde su JSON guardado en una Normativa — ida y vuelta
    completa por json.dumps/json.loads, no solo el dict en memoria."""
    engine = _engine()
    with Session(engine) as s:
        norm = _normativa_desde_perfil(s, "CL_RSA", PERFIL_CL_RSA, es_activa=True)
        s.commit()
        perfil_desde_bd = json.loads(s.get(Normativa, norm.id).configuracion_json)

    casos = [
        # (tabla_100g, tabla_porcion, critico)
        ({"energia_kcal": 300, "grasa_saturada_g": 5, "azucares_totales_g": 12,
          "sodio_mg": 500}, {"energia_kcal": 60}, True),
        ({"energia_kcal": 300, "grasa_saturada_g": 5, "azucares_totales_g": 12,
          "sodio_mg": 500}, {"energia_kcal": 60}, False),
        ({"energia_kcal": 50, "grasa_saturada_g": 1, "azucares_totales_g": 2,
          "sodio_mg": 50, "grasa_total_g": 0.3, "colesterol_mg": 0.1,
          "fibra_dietetica_g": 6, "fibra_soluble_g": 2}, {"energia_kcal": 20,
          "grasa_total_g": 0.1, "colesterol_mg": 0.05, "fibra_dietetica_g": 2.4,
          "fibra_soluble_g": 0.8, "sodio_mg": 20}, True),
        ({"sodio_mg": 399}, {"energia_kcal": 100, "sodio_mg": 140}, False),
        ({"sodio_mg": 400}, {"energia_kcal": 100, "sodio_mg": 141}, False),
    ]
    for d, e, critico in casos:
        viejo = calcular_sellos("Chile — Ley 20.606 / RSA Art. 120", d, e, critico)
        nuevo = calcular_sellos_json(perfil_desde_bd, d, e, critico)
        assert viejo == nuevo, (d, e, critico, viejo, nuevo)
    print("OK — paridad exacta de sellos/destacadores vía JSON guardado en BD")


def test_paridad_redondeo_minsal():
    perfil = obtener_perfil_cl_rsa()
    for valor in (383.676, 10.493, 2.007, 0.218, 0.0):
        assert redondear_valor_json(perfil, valor) == redondear_minsal(valor)
    print("OK — redondear_valor_json('minsal_cl') == redondear_minsal")


def test_paridad_consolidar_etiquetado_con_perfil_cl_rsa():
    """consolidar_etiquetado(producto) (perfil=None, de siempre) y
    consolidar_etiquetado(producto, perfil=PERFIL_CL_RSA) deben dar el
    mismo texto renderizado — las leyendas/negritas del perfil reproducen
    exactamente el comportamiento hardcodeado."""
    engine = _engine()
    with Session(engine) as s:
        aspartamo = Ingrediente(nombre="Aspartamo", fabricante="A",
                                declarables=["aspartamo"])
        sorbitol = Ingrediente(nombre="Sorbitol", fabricante="B",
                               declarables=["sorbitol"])
        leche = Ingrediente(nombre="Leche en Polvo", fabricante="C",
                            declarables=["leche"])
        guarana = Ingrediente(nombre="Guaraná", fabricante="D", cafeina_taurina=True)
        s.add_all([aspartamo, sorbitol, leche, guarana])
        s.flush()
        bebida = Producto(nombre="Bebida")
        bebida.receta_ingredientes = [
            RecetaIngrediente(ingrediente=aspartamo, proporcion=0.3),
            RecetaIngrediente(ingrediente=sorbitol, proporcion=0.3),
            RecetaIngrediente(ingrediente=leche, proporcion=0.3),
            RecetaIngrediente(ingrediente=guarana, proporcion=0.1),
        ]
        s.add(bebida)
        s.commit()

        sin_perfil = consolidar_etiquetado(bebida)
        con_perfil = consolidar_etiquetado(bebida, perfil=PERFIL_CL_RSA)
        assert sin_perfil.texto_ingredientes() == con_perfil.texto_ingredientes()
        assert sin_perfil.texto_contiene() == con_perfil.texto_contiene()
        assert sorted(sin_perfil.leyendas_obligatorias) == sorted(con_perfil.leyendas_obligatorias)
    print("OK — consolidar_etiquetado(perfil=PERFIL_CL_RSA) == comportamiento hardcodeado")


def test_paridad_micronutrientes():
    """evaluar_micronutrientes_json con el DDR de PERFIL_CL_RSA reproduce
    el umbral de 5% DDR y los descriptores 20%/10% de RSA Art 118/120."""
    perfil = obtener_perfil_cl_rsa()
    ddr_vitc = perfil["micronutrientes"]["ddr"]["Vitamina C"]["ddr"]   # 60.0
    aportes = {
        "Vitamina C": {"cantidad_100g": ddr_vitc * 0.25, "destacado": False,
                       "es_adicionado": False, "origen": "bom"},   # 25% DDR/100g
        "Hierro": {"cantidad_100g": 0.5, "destacado": False,
                  "es_adicionado": False, "origen": "bom"},        # casi nada
        "Calcio": {"cantidad_100g": 0.0, "destacado": True,
                  "es_adicionado": False, "origen": "declarado"},  # destacado fuerza inclusión
    }
    resultado = evaluar_micronutrientes_json(perfil, aportes, porcion_g=100.0)
    nombres_tabla = {r["nombre"] for r in resultado["tabla"]}
    assert "Vitamina C" in nombres_tabla      # 25% DDR >= umbral 5%
    assert "Hierro" not in nombres_tabla       # por debajo del umbral y no destacado
    assert "Calcio" in nombres_tabla           # destacado, aunque sea 0%
    assert "Excelente fuente de Vitamina C" in resultado["descriptores"]  # 25% >= 20%
    print("OK — evaluar_micronutrientes_json: umbral 5% + destacado + descriptores 20/10%")


def test_paridad_reglas_infantiles():
    tabla_100g = {"azucares_anadidos_g": 1.0, "fibra_dietetica_g": 6.0, "sodio_mg": 150.0}
    viejo = validar_alimento_infantil(tabla_100g)
    nuevo = validar_alimento_infantil(tabla_100g, perfil=PERFIL_CL_RSA)
    assert [r["nivel"] for r in viejo] == [r["nivel"] for r in nuevo]
    assert [r["mensaje"] for r in viejo] == [r["mensaje"] for r in nuevo]
    print("OK — validar_alimento_infantil(perfil=PERFIL_CL_RSA) == hardcodeado")


# ──────────────────────────────────────────────────────────────────────────────
# Clonación / personalización: una normativa propia cambia el resultado
# ──────────────────────────────────────────────────────────────────────────────

def test_normativa_personalizada_umbral_sello_mas_estricto():
    perfil = obtener_perfil_cl_rsa()
    for u in perfil["sellos_advertencia"]["umbrales_solidos"]:
        if u["campo"] == "sodio_mg":
            u["umbral"] = 50   # mucho más estricto que los 400 de CL_RSA

    d = {"sodio_mg": 100}
    e = {}
    resultado_custom = calcular_sellos_json(perfil, d, e, critico=False)
    resultado_cl = calcular_sellos_json(PERFIL_CL_RSA, d, e, critico=False)
    sello_custom = next(r for r in resultado_custom if r["nombre"] == "Alto en Sodio")
    sello_cl = next(r for r in resultado_cl if r["nombre"] == "Alto en Sodio")
    assert sello_custom["resultado"] == "Con Sello"
    assert sello_cl["resultado"] == "Sin Sello"
    print("OK — normativa personalizada con umbral de sodio más estricto cambia el sello")


def test_normativa_personalizada_negritas():
    """Clon con negrita de edulcorantes apagada y negrita de alérgenos
    encendida: el mismo producto se renderiza distinto."""
    engine = _engine()
    with Session(engine) as s:
        aspartamo = Ingrediente(nombre="Aspartamo", fabricante="A", declarables=["aspartamo"])
        leche = Ingrediente(nombre="Suero", fabricante="B", declarables=["leche"])
        s.add_all([aspartamo, leche])
        s.flush()
        prod = Producto(nombre="Postre")
        prod.receta_ingredientes = [
            RecetaIngrediente(ingrediente=aspartamo, proporcion=0.5),
            RecetaIngrediente(ingrediente=leche, proporcion=0.5),
        ]
        s.add(prod)
        s.commit()

        perfil_custom = obtener_perfil_cl_rsa()
        perfil_custom["ingredientes_y_aditivos"]["destacar_negrita"] = {
            "edulcorantes_no_nutritivos": False, "colorantes_criticos": True,
            "alergenos": True,
        }

        texto_cl = consolidar_etiquetado(prod, perfil=PERFIL_CL_RSA).texto_ingredientes()
        texto_custom = consolidar_etiquetado(prod, perfil=perfil_custom).texto_ingredientes()

        assert "**ASPARTAMO**" in texto_cl
        # edulcorantes_no_nutritivos=False apaga negrita Y mayúsculas juntas
        # (son la misma idea de "destacar", ver LineaIngrediente.formateada).
        assert "**ASPARTAMO**" not in texto_custom and "Aspartamo" in texto_custom
        assert "**Suero (Leche)**" in texto_custom   # alérgeno ahora destacado
        assert "**Suero (Leche)**" not in texto_cl
    print("OK — normativa personalizada con otras negritas cambia el texto de ingredientes")


def test_normativa_personalizada_ddr_y_sulfitos():
    """Clon con el DDR de una vitamina cambiado: el % DDR calculado cambia
    en consecuencia (y por lo tanto si se declara o no)."""
    perfil_custom = obtener_perfil_cl_rsa()
    ddr_original = perfil_custom["micronutrientes"]["ddr"]["Vitamina C"]["ddr"]
    perfil_custom["micronutrientes"]["ddr"]["Vitamina C"]["ddr"] = ddr_original * 10
    perfil_custom["alergenos"]["umbral_sulfitos_mg_kg"] = 2.0

    aportes = {"Vitamina C": {"cantidad_100g": ddr_original * 0.25, "destacado": False,
                              "es_adicionado": False, "origen": "bom"}}
    resultado_cl = evaluar_micronutrientes_json(PERFIL_CL_RSA, aportes, porcion_g=100.0)
    resultado_custom = evaluar_micronutrientes_json(perfil_custom, aportes, porcion_g=100.0)

    pct_cl = next(r["pct_ddr"] for r in resultado_cl["tabla"] if r["nombre"] == "Vitamina C")
    # Con el DDR x10, el % DDR cae a un décimo y ya no llega al umbral de
    # declaración (5%) ni a "Excelente/Buena fuente".
    nombres_custom = {r["nombre"] for r in resultado_custom["tabla"]}
    assert round(pct_cl, 2) == 25.0
    assert "Vitamina C" not in nombres_custom
    assert not resultado_custom["descriptores"]
    # umbral_sulfitos_mg_kg es un campo de esquema todavía no conectado a
    # ninguna regla (ver nota en normativas.PERFIL_CL_RSA) — se guarda y se
    # puede leer, que es lo que de verdad hace falta probar en esta fase.
    assert perfil_custom["alergenos"]["umbral_sulfitos_mg_kg"] == 2.0
    assert PERFIL_CL_RSA["alergenos"]["umbral_sulfitos_mg_kg"] == 10.0   # el original no se mutó
    print("OK — normativa personalizada con otro DDR cambia declaración/descriptores; "
         "umbral_sulfitos_mg_kg se clona y edita independientemente")


def test_obtener_perfil_cl_rsa_no_muta_el_original():
    copia = obtener_perfil_cl_rsa()
    copia["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] = 999999
    assert PERFIL_CL_RSA["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] != 999999
    print("OK — obtener_perfil_cl_rsa() devuelve una copia profunda independiente")


if __name__ == "__main__":
    test_paridad_sellos_cl_rsa_via_json_guardado()
    test_paridad_redondeo_minsal()
    test_paridad_consolidar_etiquetado_con_perfil_cl_rsa()
    test_paridad_micronutrientes()
    test_paridad_reglas_infantiles()
    test_normativa_personalizada_umbral_sello_mas_estricto()
    test_normativa_personalizada_negritas()
    test_normativa_personalizada_ddr_y_sulfitos()
    test_obtener_perfil_cl_rsa_no_muta_el_original()
