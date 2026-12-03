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
import os
import tempfile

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
                            validar_alimento_infantil, redondear_valor_json,
                            nutrientes_ocultos_tabla_json,
                            PERFIL_MX_NOM051, obtener_perfil_mx_nom051,
                            evaluar_leyendas_frontales_json,
                            PERFIL_CO_RES2492, obtener_perfil_co_res2492,
                            PERFIL_AR_LEY27642, obtener_perfil_ar_ley27642)
from src.services import normativa_service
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

    # sodio_mg ahora exige critico=True (Art. 120 bis: sodio AÑADIDO, igual
    # que azúcares/grasas saturadas) — sin eso ningún umbral importa.
    d = {"sodio_mg": 100}
    e = {}
    resultado_custom = calcular_sellos_json(perfil, d, e, critico=True)
    resultado_cl = calcular_sellos_json(PERFIL_CL_RSA, d, e, critico=True)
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


# ──────────────────────────────────────────────────────────────────────────────
# Fase 3: sólido/líquido, umbral adicional dinámico, reglas_condicionales,
# negrita de alérgenos (OR de flags), prefijo_trazas, import/export
# ──────────────────────────────────────────────────────────────────────────────

def test_sellos_producto_liquido_usa_umbrales_liquidos():
    """Mismo valor de sodio (150mg/100g): no alcanza el umbral sólido (400)
    pero sí el líquido (100) — es_liquido=True debe usar umbrales_liquidos."""
    # sodio_mg exige critico=True (Art. 120 bis: sodio añadido).
    d = {"sodio_mg": 150.0}
    e = {}
    solido = calcular_sellos_json(PERFIL_CL_RSA, d, e, critico=True, es_liquido=False)
    liquido = calcular_sellos_json(PERFIL_CL_RSA, d, e, critico=True, es_liquido=True)
    sello_solido = next(r for r in solido if r["nombre"] == "Alto en Sodio")
    sello_liquido = next(r for r in liquido if r["nombre"] == "Alto en Sodio")
    assert sello_solido["resultado"] == "Sin Sello"
    assert sello_liquido["resultado"] == "Con Sello"
    print("OK — es_liquido=True evalúa contra sellos_advertencia.umbrales_liquidos")


def test_sellos_liquido_cae_a_solidos_si_vacio():
    """Si un perfil clonado no define umbrales_liquidos, es_liquido=True no
    debe dejar de evaluar — cae a umbrales_solidos."""
    perfil = obtener_perfil_cl_rsa()
    perfil["sellos_advertencia"]["umbrales_liquidos"] = []
    d = {"sodio_mg": 450.0}
    resultado = calcular_sellos_json(perfil, d, {}, critico=True, es_liquido=True)
    sello = next(r for r in resultado if r["nombre"] == "Alto en Sodio")
    assert sello["resultado"] == "Con Sello"   # evaluado con el umbral sólido (400), no 0 sellos
    print("OK — umbrales_liquidos vacío cae a umbrales_solidos en vez de no evaluar nada")


def test_sello_adicional_grasas_trans_dinamico():
    """Un perfil clonado agrega un umbral para acidos_grasos_trans_g (no
    existe en CL_RSA) — calcular_sellos_json debe evaluarlo sin cambios de
    código, igual que los 4 nutrientes originales."""
    perfil = obtener_perfil_cl_rsa()
    perfil["sellos_advertencia"]["umbrales_solidos"].append({
        "campo": "acidos_grasos_trans_g", "umbral": 0.5,
        "nombre": "Alto en Grasas Trans", "requiere_critico": True})

    d_bajo = {"acidos_grasos_trans_g": 0.1}
    d_alto = {"acidos_grasos_trans_g": 0.8}
    resultado_bajo = calcular_sellos_json(perfil, d_bajo, {}, critico=True)
    resultado_alto = calcular_sellos_json(perfil, d_alto, {}, critico=True)
    nombres = [r["nombre"] for r in resultado_bajo if r["categoria"] == "Sello"]
    assert "Alto en Grasas Trans" in nombres
    assert next(r for r in resultado_bajo if r["nombre"] == "Alto en Grasas Trans")["resultado"] == "Sin Sello"
    assert next(r for r in resultado_alto if r["nombre"] == "Alto en Grasas Trans")["resultado"] == "Con Sello"
    # CL_RSA sin el umbral agregado no lo evalúa (no se filtró al original).
    assert "Alto en Grasas Trans" not in [
        r["nombre"] for r in calcular_sellos_json(PERFIL_CL_RSA, d_alto, {}, critico=True)]
    print("OK — un umbral nuevo (grasas trans) se evalúa dinámicamente sin tocar el motor")


def test_reglas_condicionales_ocultan_desglose_de_grasas():
    """grasa_total/porción <= 3.0 oculta grasa_saturada/mono/poli/trans/
    colesterol (RSA Art 115, si no están en nutrientes_siempre_visibles);
    por encima, no oculta nada."""
    oculta = nutrientes_ocultos_tabla_json(
        PERFIL_CL_RSA, {"grasa_total_g": 0.4}, {"grasa_total_g": 0.1})
    assert oculta == {"grasa_saturada_g", "grasa_monoinsaturada_g",
                      "grasa_poliinsaturada_g", "acidos_grasos_trans_g",
                      "colesterol_mg"}
    sin_ocultar = nutrientes_ocultos_tabla_json(
        PERFIL_CL_RSA, {"grasa_total_g": 4.0}, {"grasa_total_g": 5.0})
    assert sin_ocultar == set()
    print("OK — reglas_condicionales oculta el desglose de grasas solo bajo el umbral")


def test_nutrientes_siempre_visibles_gana_a_la_regla():
    perfil = obtener_perfil_cl_rsa()
    perfil["tabla_nutricional"]["nutrientes_siempre_visibles"].append("colesterol_mg")
    oculta = nutrientes_ocultos_tabla_json(
        perfil, {"grasa_total_g": 0.4}, {"grasa_total_g": 0.1})
    assert "colesterol_mg" not in oculta
    assert "grasa_saturada_g" in oculta
    print("OK — nutrientes_siempre_visibles protege un nutriente puntual de la regla")


def test_negrita_alergenos_por_flag_de_alergenos_o_ingredientes():
    """alergenos.destacar_en_lista_ingredientes también activa la negrita
    de alérgenos, no solo ingredientes_y_aditivos.destacar_negrita.alergenos."""
    engine = _engine()
    with Session(engine) as s:
        leche = Ingrediente(nombre="Suero", fabricante="A", declarables=["leche"])
        s.add(leche)
        s.flush()
        prod = Producto(nombre="Postre Lácteo")
        prod.receta_ingredientes = [RecetaIngrediente(ingrediente=leche, proporcion=1.0)]
        s.add(prod)
        s.commit()

        perfil = obtener_perfil_cl_rsa()
        perfil["ingredientes_y_aditivos"]["destacar_negrita"]["alergenos"] = False
        perfil["alergenos"]["destacar_en_lista_ingredientes"] = True
        texto = consolidar_etiquetado(prod, perfil=perfil).texto_ingredientes()
        assert "**Suero (Leche)**" in texto, texto
    print("OK — alergenos.destacar_en_lista_ingredientes también activa la negrita")


def test_prefijo_trazas_se_aplica_sin_duplicar():
    engine = _engine()
    with Session(engine) as s:
        ing = Ingrediente(nombre="Base", fabricante="A")
        s.add(ing)
        s.flush()
        prod = Producto(nombre="Con Trazas")
        prod.receta_ingredientes = [RecetaIngrediente(ingrediente=ing, proporcion=1.0)]
        s.add(prod)
        s.commit()

        perfil = obtener_perfil_cl_rsa()
        perfil["alergenos"]["prefijo_trazas"] = "Puede contener trazas de:"

        ficha_sin_perfil = consolidar_etiquetado(prod, texto_trazas_planta="maní y soya.")
        assert ficha_sin_perfil.texto_trazas() == "maní y soya."   # sin perfil, texto libre intacto

        ficha_con_perfil = consolidar_etiquetado(
            prod, texto_trazas_planta="maní y soya.", perfil=perfil)
        assert ficha_con_perfil.texto_trazas() == "Puede contener trazas de: maní y soya."

        # Si el texto YA empieza con el prefijo, no se duplica.
        ficha_ya_prefijada = consolidar_etiquetado(
            prod, texto_trazas_planta="Puede contener trazas de: maní.", perfil=perfil)
        assert ficha_ya_prefijada.texto_trazas() == "Puede contener trazas de: maní."
    print("OK — prefijo_trazas se antepone con un perfil, nunca se duplica")


def test_exportar_importar_perfil_json_roundtrip():
    """Ida y vuelta por archivo (lo que hacen los botones Exportar/Importar
    de normativa_mixin.py): validar_configuracion_json es la validación
    real que corre al importar."""
    datos_exportados = {
        "codigo": "TEST_EXPORT", "nombre": "Test Export", "pais": "Testlandia",
        "descripcion": "normativa de prueba", "configuracion_json": PERFIL_CL_RSA,
    }
    with tempfile.TemporaryDirectory() as tmp:
        ruta = os.path.join(tmp, "exportado.json")
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(datos_exportados, f, indent=2, ensure_ascii=False)

        with open(ruta, "r", encoding="utf-8") as f:
            importado = json.load(f)
        assert importado["codigo"] == "TEST_EXPORT"
        perfil_validado = normativa_service.validar_configuracion_json(
            json.dumps(importado["configuracion_json"]))
        assert perfil_validado == PERFIL_CL_RSA
    print("OK — exportar/importar un perfil completo por archivo da ida y vuelta exacta")


def test_importar_archivo_malformado_falla_con_error_claro():
    with tempfile.TemporaryDirectory() as tmp:
        ruta_sin_json = os.path.join(tmp, "roto.json")
        with open(ruta_sin_json, "w", encoding="utf-8") as f:
            f.write("{esto no es json valido")
        with open(ruta_sin_json, "r", encoding="utf-8") as f:
            texto = f.read()
        try:
            json.loads(texto)
        except json.JSONDecodeError:
            pass
        else:
            raise AssertionError("el archivo de prueba debía ser JSON inválido")

        ruta_sin_bloques = os.path.join(tmp, "incompleto.json")
        with open(ruta_sin_bloques, "w", encoding="utf-8") as f:
            json.dump({"metadata": {}}, f)
        with open(ruta_sin_bloques, "r", encoding="utf-8") as f:
            incompleto = json.load(f)
        try:
            normativa_service.validar_configuracion_json(json.dumps(incompleto))
        except ValueError as exc:
            assert "Faltan bloques" in str(exc)
        else:
            raise AssertionError("debía fallar por bloques faltantes")
    print("OK — importar un archivo malformado (JSON inválido o bloques faltantes) falla claro")


# ──────────────────────────────────────────────────────────────────────────────
# PERFIL_MX_NOM051 — México, NOM-051 (Mod. 2020 / Fase 3)
# ──────────────────────────────────────────────────────────────────────────────

def test_mx_pct_energia_azucares_saturadas_trans():
    """tipo="pct_energia": el sello depara del % de energía que aporta el
    nutriente, no de su valor absoluto."""
    tabla_sobre_umbral = {"energia_kcal": 200, "azucares_totales_g": 6,
                          "grasa_saturada_g": 3, "acidos_grasos_trans_g": 1,
                          "sodio_mg": 50}
    resultados = calcular_sellos_json(PERFIL_MX_NOM051, tabla_sobre_umbral, {}, critico=True)
    por_nombre = {r["nombre"]: r["resultado"] for r in resultados if r["categoria"] == "Sello"}
    # azúcares: 6*4/200*100 = 12% >= 10 → Con Sello
    assert por_nombre["Exceso Azúcares"] == "Con Sello"
    # saturadas: 3*9/200*100 = 13.5% >= 10 → Con Sello
    assert por_nombre["Exceso Grasas Saturadas"] == "Con Sello"
    # trans: 1*9/200*100 = 4.5% >= 1 → Con Sello
    assert por_nombre["Exceso Grasas Trans"] == "Con Sello"

    tabla_bajo_umbral = {"energia_kcal": 200, "azucares_totales_g": 1,
                         "grasa_saturada_g": 0.1, "acidos_grasos_trans_g": 0.0,
                         "sodio_mg": 0}
    resultados_bajo = calcular_sellos_json(PERFIL_MX_NOM051, tabla_bajo_umbral, {}, critico=True)
    por_nombre_bajo = {r["nombre"]: r["resultado"]
                       for r in resultados_bajo if r["categoria"] == "Sello"}
    # azúcares: 1*4/200*100 = 2% < 10 → Sin Sello
    assert por_nombre_bajo["Exceso Azúcares"] == "Sin Sello"
    print("OK — MX_NOM051: pct_energia evalúa % de energía, no valor absoluto")


def test_mx_compuesto_or_sodio():
    """tipo="compuesto_or": sodio dispara por mg/kcal (≥1.0) O por valor
    absoluto (≥300 sólidos), cualquiera que se cumpla primero."""
    # Solo la condición mg/kcal se cumple: 60/50 = 1.2 >= 1.0, pero 60 < 300.
    solo_mg_kcal = {"energia_kcal": 50, "sodio_mg": 60}
    r1 = calcular_sellos_json(PERFIL_MX_NOM051, solo_mg_kcal, {}, critico=True)
    sodio1 = next(r["resultado"] for r in r1 if r["nombre"] == "Exceso Sodio")
    assert sodio1 == "Con Sello"

    # Solo la condición absoluta se cumple: 350 >= 300, pero 350/1000 = 0.35 < 1.0.
    solo_absoluto = {"energia_kcal": 1000, "sodio_mg": 350}
    r2 = calcular_sellos_json(PERFIL_MX_NOM051, solo_absoluto, {}, critico=True)
    sodio2 = next(r["resultado"] for r in r2 if r["nombre"] == "Exceso Sodio")
    assert sodio2 == "Con Sello"

    # Ninguna condición se cumple.
    ninguna = {"energia_kcal": 1000, "sodio_mg": 100}
    r3 = calcular_sellos_json(PERFIL_MX_NOM051, ninguna, {}, critico=True)
    sodio3 = next(r["resultado"] for r in r3 if r["nombre"] == "Exceso Sodio")
    assert sodio3 == "Sin Sello"
    print("OK — MX_NOM051: compuesto_or de sodio dispara por mg/kcal O por valor absoluto")


def test_mx_cualquiera_habilita_todos_gatea_por_critico():
    """modo_critico="cualquiera_habilita_todos": sin NINGÚN ingrediente
    crítico (azúcar/grasa/sodio añadidos), no hay sellos aunque los
    valores superen los umbrales; con al menos uno, se evalúan todos."""
    tabla_sobre_todos_los_umbrales = {
        "energia_kcal": 400, "azucares_totales_g": 20, "grasa_saturada_g": 20,
        "acidos_grasos_trans_g": 10, "sodio_mg": 500,
    }
    sin_critico = calcular_sellos_json(PERFIL_MX_NOM051, tabla_sobre_todos_los_umbrales, {},
                                       critico=False)
    assert not any(r["categoria"] == "Sello" for r in sin_critico)

    con_critico = calcular_sellos_json(PERFIL_MX_NOM051, tabla_sobre_todos_los_umbrales, {},
                                       critico=True)
    sellos_con_critico = [r for r in con_critico if r["categoria"] == "Sello"]
    assert len(sellos_con_critico) == 5
    assert all(r["resultado"] == "Con Sello" for r in sellos_con_critico)
    print("OK — MX_NOM051: cualquiera_habilita_todos gatea todos los sellos por crítico")


def test_mx_leyenda_frontal_edulcorantes_bloquea_destacadores():
    """La leyenda frontal de edulcorantes se dispara por la ficha de
    etiquetado (sin pasar por ningún sello) y, al combinarse con
    bloquear_si_tiene_cualquier_sello, apaga los destacadores aunque no
    haya ningún sello de por sí."""
    engine = _engine()
    with Session(engine) as s:
        aspartamo = Ingrediente(nombre="Aspartamo", fabricante="A", declarables=["aspartamo"])
        s.add(aspartamo)
        s.flush()
        prod = Producto(nombre="Gelatina Light")
        prod.receta_ingredientes = [RecetaIngrediente(ingrediente=aspartamo, proporcion=1.0)]
        s.add(prod)
        s.commit()

        ficha = consolidar_etiquetado(prod, perfil=PERFIL_MX_NOM051)
        leyendas = evaluar_leyendas_frontales_json(PERFIL_MX_NOM051, ficha)
        assert "CONTIENE EDULCORANTES, NO RECOMENDABLE EN NIÑOS" in leyendas

        tabla_100g_sin_sellos = {"grasa_total_g": 0.0, "energia_kcal": 50}
        tabla_porcion_libre = {"grasa_total_g": 0.0, "colesterol_mg": 0.0}

        sin_leyenda = calcular_sellos_json(PERFIL_MX_NOM051, tabla_100g_sin_sellos,
                                           tabla_porcion_libre, critico=False,
                                           hay_leyenda_frontal=False)
        libre_sin_leyenda = next(r["resultado"] for r in sin_leyenda if r["nombre"] == "Grasa Total")
        assert libre_sin_leyenda != ""

        con_leyenda = calcular_sellos_json(PERFIL_MX_NOM051, tabla_100g_sin_sellos,
                                           tabla_porcion_libre, critico=False,
                                           hay_leyenda_frontal=True)
        libre_con_leyenda = next(r["resultado"] for r in con_leyenda if r["nombre"] == "Grasa Total")
        assert libre_con_leyenda == ""
    print("OK — MX_NOM051: leyenda frontal de edulcorantes bloquea destacadores positivos")


def test_mx_negrita_alergenos_si_no_edulcorantes_ni_colorantes():
    """MX_NOM051 invierte el patrón de negritas de Chile: destaca
    alérgenos pero NO edulcorantes ni colorantes (al revés de CL_RSA)."""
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

        texto_cl = consolidar_etiquetado(prod, perfil=PERFIL_CL_RSA).texto_ingredientes()
        texto_mx = consolidar_etiquetado(prod, perfil=PERFIL_MX_NOM051).texto_ingredientes()

        assert "**ASPARTAMO**" in texto_cl
        assert "**Suero (Leche)**" not in texto_cl

        assert "**ASPARTAMO**" not in texto_mx and "Aspartamo" in texto_mx
        assert "**Suero (Leche)**" in texto_mx
    print("OK — MX_NOM051: negrita de alérgenos sin edulcorantes/colorantes (al revés de CL_RSA)")


def test_obtener_perfil_mx_nom051_no_muta_el_original():
    perfil = obtener_perfil_mx_nom051()
    perfil["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] = 999
    assert PERFIL_MX_NOM051["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] != 999
    print("OK — obtener_perfil_mx_nom051() devuelve una copia profunda independiente")


# ──────────────────────────────────────────────────────────────────────────────
# PERFIL_CO_RES2492 — Colombia, Res. 810/2021 modificada por Res. 2492/2022
# ──────────────────────────────────────────────────────────────────────────────

def test_co_sin_sello_de_calorias_pero_con_los_4_restantes():
    """Colombia no tiene octágono de calorías: energia_kcal alta por sí
    sola nunca genera sello, pero azúcares/grasas saturadas/trans/sodio
    sobre su umbral sí los 4, con ingrediente crítico presente."""
    tabla_sobre_umbral = {"energia_kcal": 400, "azucares_totales_g": 20,
                          "grasa_saturada_g": 20, "acidos_grasos_trans_g": 10,
                          "sodio_mg": 500}
    resultados = calcular_sellos_json(PERFIL_CO_RES2492, tabla_sobre_umbral, {}, critico=True)
    sellos = [r for r in resultados if r["categoria"] == "Sello"]
    assert not any("Calor" in r["nombre"] for r in sellos)
    assert len(sellos) == 4
    assert all(r["resultado"] == "Con Sello" for r in sellos)
    print("OK — CO_RES2492: sin octágono de calorías, con los 4 de azúcares/grasas/sodio")


def test_co_leyenda_edulcorantes_independiente_de_criticos_anadidos():
    """El 5º octágono de edulcorantes se dispara por la ficha de
    etiquetado, sin importar si el producto tiene o no azúcares/grasas/
    sodio añadidos (a diferencia de los sellos, que sí lo exigen)."""
    engine = _engine()
    with Session(engine) as s:
        aspartamo = Ingrediente(nombre="Aspartamo", fabricante="A", declarables=["aspartamo"])
        s.add(aspartamo)
        s.flush()
        prod = Producto(nombre="Agua Saborizada")
        prod.receta_ingredientes = [RecetaIngrediente(ingrediente=aspartamo, proporcion=1.0)]
        s.add(prod)
        s.commit()

        ficha = consolidar_etiquetado(prod, perfil=PERFIL_CO_RES2492)
        leyendas = evaluar_leyendas_frontales_json(PERFIL_CO_RES2492, ficha)
        assert leyendas == ["CONTIENE EDULCORANTES"]

        tabla_sin_criticos = {"energia_kcal": 50, "azucares_totales_g": 0,
                              "grasa_saturada_g": 0, "acidos_grasos_trans_g": 0,
                              "sodio_mg": 0}
        sellos = calcular_sellos_json(PERFIL_CO_RES2492, tabla_sin_criticos, {}, critico=False)
        assert not any(r["categoria"] == "Sello" for r in sellos)
    print("OK — CO_RES2492: CONTIENE EDULCORANTES se dispara sin azúcares/grasas/sodio añadidos")


def test_co_micronutrientes_obligatorios_aunque_aporten_0_pct():
    """Vitamina A/D, Hierro, Calcio y Zinc deben aparecer en la tabla con
    0 y 0% DDR si el producto no los declara, en vez de desaparecer."""
    resultado = evaluar_micronutrientes_json(PERFIL_CO_RES2492, aportes_100g={}, porcion_g=100.0)
    por_nombre = {r["nombre"]: r for r in resultado["tabla"]}
    for nombre in ("Vitamina A", "Vitamina D", "Hierro", "Calcio", "Zinc"):
        assert nombre in por_nombre, f"{nombre} debía aparecer aunque el aporte sea 0"
        assert por_nombre[nombre]["cantidad_100g"] == 0.0
        assert por_nombre[nombre]["pct_ddr"] == 0.0
    # Un micronutriente NO obligatorio y sin aporte no debe aparecer.
    assert "Vitamina C" not in por_nombre
    print("OK — CO_RES2492: micronutrientes obligatorios se declaran con 0/0% si faltan")


def test_co_sello_bloquea_claims_y_negrita_alergenos():
    """Con un sello activo (azúcares añadidos sobre umbral) los
    destacadores se bloquean, y el alérgeno (leche) se ve en negrita en
    la lista de ingredientes (al revés de edulcorantes/colorantes)."""
    engine = _engine()
    with Session(engine) as s:
        leche = Ingrediente(nombre="Suero", fabricante="B", declarables=["leche"])
        s.add(leche)
        s.flush()
        prod = Producto(nombre="Postre Colombia")
        prod.receta_ingredientes = [RecetaIngrediente(ingrediente=leche, proporcion=1.0)]
        s.add(prod)
        s.commit()

        texto = consolidar_etiquetado(prod, perfil=PERFIL_CO_RES2492).texto_ingredientes()
        assert "**Suero (Leche)**" in texto

        tabla_con_sello = {"energia_kcal": 200, "azucares_totales_g": 20,
                           "grasa_saturada_g": 0, "acidos_grasos_trans_g": 0, "sodio_mg": 0}
        tabla_porcion_libre = {"grasa_total_g": 0.0, "colesterol_mg": 0.0}
        resultados = calcular_sellos_json(PERFIL_CO_RES2492, tabla_con_sello,
                                          tabla_porcion_libre, critico=True)
        assert any(r["resultado"] == "Con Sello" for r in resultados if r["categoria"] == "Sello")
        destacadores = [r for r in resultados if r["categoria"] == "Destacador"]
        assert destacadores and all(r["resultado"] == "" for r in destacadores)
    print("OK — CO_RES2492: sello bloquea destacadores; alérgeno en negrita (leche)")


def test_obtener_perfil_co_res2492_no_muta_el_original():
    perfil = obtener_perfil_co_res2492()
    perfil["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] = 999
    assert PERFIL_CO_RES2492["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] != 999
    print("OK — obtener_perfil_co_res2492() devuelve una copia profunda independiente")


# ──────────────────────────────────────────────────────────────────────────────
# PERFIL_AR_LEY27642 — Argentina, Ley 27.642 (Decreto 151/2022 — Etapa 2 / OPS)
# ──────────────────────────────────────────────────────────────────────────────

def test_ar_exceso_grasas_totales_y_sin_octagono_trans():
    """Argentina evalúa Grasas Totales (>=30% kcal), algo que ningún otro
    perfil usa, y NO tiene octágono de Grasas Trans en absoluto."""
    tabla = {"energia_kcal": 300, "grasa_total_g": 12,  # 12*9/300*100 = 36%
            "azucares_totales_g": 0, "grasa_saturada_g": 0, "sodio_mg": 0,
            "acidos_grasos_trans_g": 50}  # trans alto: no debe generar sello
    resultados = calcular_sellos_json(PERFIL_AR_LEY27642, tabla, {}, critico=True)
    sellos = {r["nombre"]: r["resultado"] for r in resultados if r["categoria"] == "Sello"}
    assert sellos["Exceso en Grasas Totales"] == "Con Sello"
    assert not any("Trans" in nombre for nombre in sellos)
    print("OK — AR_LEY27642: Exceso en Grasas Totales (%kcal) y sin octágono de Grasas Trans")


def test_ar_umbrales_liquidos_calorias_y_sodio():
    """Líquidos: energia_kcal >= 25.0 y sodio_mg >= 40.0 (absoluto) cuando
    la razón mg/kcal no alcanza 1.0 por sí sola."""
    sobre_calorias = {"energia_kcal": 25, "grasa_total_g": 0, "azucares_totales_g": 0,
                      "grasa_saturada_g": 0, "sodio_mg": 0}
    bajo_calorias = {"energia_kcal": 24, "grasa_total_g": 0, "azucares_totales_g": 0,
                     "grasa_saturada_g": 0, "sodio_mg": 0}
    r_sobre = calcular_sellos_json(PERFIL_AR_LEY27642, sobre_calorias, {}, critico=True,
                                   es_liquido=True)
    r_bajo = calcular_sellos_json(PERFIL_AR_LEY27642, bajo_calorias, {}, critico=True,
                                  es_liquido=True)
    assert next(r["resultado"] for r in r_sobre if r["nombre"] == "Exceso en Calorías") == "Con Sello"
    assert next(r["resultado"] for r in r_bajo if r["nombre"] == "Exceso en Calorías") == "Sin Sello"

    # mg/kcal = 45/200 = 0.225 < 1.0, pero 45 >= 40 (absoluto) → Con Sello.
    sodio_absoluto = {"energia_kcal": 200, "sodio_mg": 45, "grasa_total_g": 0,
                      "azucares_totales_g": 0, "grasa_saturada_g": 0}
    sodio_bajo = {"energia_kcal": 200, "sodio_mg": 35, "grasa_total_g": 0,
                 "azucares_totales_g": 0, "grasa_saturada_g": 0}
    r_sodio_ok = calcular_sellos_json(PERFIL_AR_LEY27642, sodio_absoluto, {}, critico=True,
                                      es_liquido=True)
    r_sodio_no = calcular_sellos_json(PERFIL_AR_LEY27642, sodio_bajo, {}, critico=True,
                                      es_liquido=True)
    assert next(r["resultado"] for r in r_sodio_ok if r["nombre"] == "Exceso en Sodio") == "Con Sello"
    assert next(r["resultado"] for r in r_sodio_no if r["nombre"] == "Exceso en Sodio") == "Sin Sello"
    print("OK — AR_LEY27642: umbrales líquidos de calorías (25kcal) y sodio (40mg) correctos")


def test_ar_leyendas_frontales_independientes_de_criticos_anadidos():
    """Edulcorantes y cafeína/taurina se disparan por la ficha de
    etiquetado, sin necesidad de azúcares/grasas/sodio añadidos."""
    engine = _engine()
    with Session(engine) as s:
        aspartamo = Ingrediente(nombre="Aspartamo", fabricante="A", declarables=["aspartamo"])
        energizante = Ingrediente(nombre="Guaraná", fabricante="B", cafeina_taurina=True)
        s.add_all([aspartamo, energizante])
        s.flush()
        prod = Producto(nombre="Bebida Funcional")
        prod.receta_ingredientes = [
            RecetaIngrediente(ingrediente=aspartamo, proporcion=0.5),
            RecetaIngrediente(ingrediente=energizante, proporcion=0.5),
        ]
        s.add(prod)
        s.commit()

        ficha = consolidar_etiquetado(prod, perfil=PERFIL_AR_LEY27642)
        leyendas = evaluar_leyendas_frontales_json(PERFIL_AR_LEY27642, ficha)
        assert "CONTIENE EDULCORANTES, NO RECOMENDABLE EN NIÑOS/AS" in leyendas
        assert "CONTIENE CAFEÍNA. EVITAR EN NIÑOS/AS" in leyendas

        tabla_sin_criticos = {"energia_kcal": 50, "azucares_totales_g": 0,
                              "grasa_total_g": 0, "grasa_saturada_g": 0, "sodio_mg": 0}
        sellos = calcular_sellos_json(PERFIL_AR_LEY27642, tabla_sin_criticos, {}, critico=False)
        assert not any(r["categoria"] == "Sello" for r in sellos)
    print("OK — AR_LEY27642: leyendas de edulcorantes y cafeína independientes de críticos añadidos")


def test_ar_bloqueo_claims_vdr_mercosur_y_terminologia():
    """Un sello o leyenda frontal bloquea destacadores; VDR Mercosur
    (Zinc 7mg, Vitamina A 600µg) y terminología Maní/Soja."""
    assert PERFIL_AR_LEY27642["micronutrientes"]["ddr"]["Zinc"]["ddr"] == 7.0
    assert PERFIL_AR_LEY27642["micronutrientes"]["ddr"]["Vitamina A"]["ddr"] == 600.0
    por_codigo = {g["codigo"]: g["nombre"] for g in PERFIL_AR_LEY27642["alergenos"]["grupos_oficiales"]}
    assert por_codigo["mani"] == "Maní"
    assert por_codigo["soya"] == "Soja"

    tabla_con_sello = {"energia_kcal": 300, "azucares_totales_g": 20, "grasa_total_g": 0,
                       "grasa_saturada_g": 0, "sodio_mg": 0}
    tabla_porcion_libre = {"grasa_total_g": 0.0, "colesterol_mg": 0.0}
    resultados = calcular_sellos_json(PERFIL_AR_LEY27642, tabla_con_sello,
                                      tabla_porcion_libre, critico=True)
    assert any(r["resultado"] == "Con Sello" for r in resultados if r["categoria"] == "Sello")
    destacadores = [r for r in resultados if r["categoria"] == "Destacador"]
    assert destacadores and all(r["resultado"] == "" for r in destacadores)

    # Sin sello pero con leyenda frontal: también bloquea.
    resultados_leyenda = calcular_sellos_json(PERFIL_AR_LEY27642, {"grasa_total_g": 0.0,
                                              "energia_kcal": 50}, tabla_porcion_libre,
                                              critico=False, hay_leyenda_frontal=True)
    destacadores_leyenda = [r for r in resultados_leyenda if r["categoria"] == "Destacador"]
    assert destacadores_leyenda and all(r["resultado"] == "" for r in destacadores_leyenda)
    print("OK — AR_LEY27642: bloqueo de claims por sello/leyenda, VDR Mercosur y terminología Maní/Soja")


def test_obtener_perfil_ar_ley27642_no_muta_el_original():
    perfil = obtener_perfil_ar_ley27642()
    perfil["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] = 999
    assert PERFIL_AR_LEY27642["sellos_advertencia"]["umbrales_solidos"][0]["umbral"] != 999
    print("OK — obtener_perfil_ar_ley27642() devuelve una copia profunda independiente")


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
    test_sellos_producto_liquido_usa_umbrales_liquidos()
    test_sellos_liquido_cae_a_solidos_si_vacio()
    test_sello_adicional_grasas_trans_dinamico()
    test_reglas_condicionales_ocultan_desglose_de_grasas()
    test_nutrientes_siempre_visibles_gana_a_la_regla()
    test_negrita_alergenos_por_flag_de_alergenos_o_ingredientes()
    test_prefijo_trazas_se_aplica_sin_duplicar()
    test_exportar_importar_perfil_json_roundtrip()
    test_importar_archivo_malformado_falla_con_error_claro()
    test_mx_pct_energia_azucares_saturadas_trans()
    test_mx_compuesto_or_sodio()
    test_mx_cualquiera_habilita_todos_gatea_por_critico()
    test_mx_leyenda_frontal_edulcorantes_bloquea_destacadores()
    test_mx_negrita_alergenos_si_no_edulcorantes_ni_colorantes()
    test_obtener_perfil_mx_nom051_no_muta_el_original()
    test_co_sin_sello_de_calorias_pero_con_los_4_restantes()
    test_co_leyenda_edulcorantes_independiente_de_criticos_anadidos()
    test_co_micronutrientes_obligatorios_aunque_aporten_0_pct()
    test_co_sello_bloquea_claims_y_negrita_alergenos()
    test_obtener_perfil_co_res2492_no_muta_el_original()
    test_ar_exceso_grasas_totales_y_sin_octagono_trans()
    test_ar_umbrales_liquidos_calorias_y_sodio()
    test_ar_leyendas_frontales_independientes_de_criticos_anadidos()
    test_ar_bloqueo_claims_vdr_mercosur_y_terminologia()
    test_obtener_perfil_ar_ley27642_no_muta_el_original()
