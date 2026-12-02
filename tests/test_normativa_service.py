"""
src.services.normativa_service — clonar, activar (unicidad de es_activa),
eliminar (bloqueado en es_sistema) y validar configuracion_json.

Cada test abre su propia BD en memoria con StaticPool: a diferencia de
"sqlite://" simple (que crea una base nueva y vacía por cada conexión),
StaticPool comparte una sola conexión entre las varias Session(engine) que
usa cada test — el mismo patrón que la app real usa contra un archivo.

Ejecutar:  pytest tests/test_normativa_service.py
           python -m tests.test_normativa_service
"""

import json

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from src.database import Base
from src.models.normativa import Normativa
from src.models import producto, ingrediente, categoria  # noqa: F401  (registra los mappers)
from src.normativas import PERFIL_CL_RSA
from src.services import normativa_service as svc


def _engine_con_cl_rsa() -> tuple:
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Normativa(codigo="CL_RSA", nombre=PERFIL_CL_RSA["metadata"]["nombre"],
                        pais="Chile", configuracion_json=json.dumps(PERFIL_CL_RSA),
                        es_activa=True, es_sistema=True))
        s.commit()
        cl_id = s.query(Normativa).filter_by(codigo="CL_RSA").one().id
    return engine, cl_id


def test_clonar_normativa():
    engine, cl_id = _engine_con_cl_rsa()
    with Session(engine) as s:
        nueva = svc.clonar_normativa(s, cl_id, "MX_NOM051", "México - NOM-051", "México")
        s.commit()
        mx_id = nueva.id
    with Session(engine) as s:
        mx = s.get(Normativa, mx_id)
        assert mx.es_sistema is False and mx.es_activa is False
        assert json.loads(mx.configuracion_json) == PERFIL_CL_RSA
    print("OK — clonar_normativa: copia el JSON, nace no-sistema y no-activa")


def test_clonar_codigo_duplicado_falla():
    engine, cl_id = _engine_con_cl_rsa()
    with Session(engine) as s:
        svc.clonar_normativa(s, cl_id, "MX_NOM051", "México", "México")
        s.commit()
    try:
        with Session(engine) as s:
            svc.clonar_normativa(s, cl_id, "MX_NOM051", "Otra", "México")
            s.commit()
    except IntegrityError:
        print("OK — código duplicado levanta IntegrityError")
    else:
        raise AssertionError("debía fallar por código duplicado")


def test_establecer_activa_es_unica():
    engine, cl_id = _engine_con_cl_rsa()
    with Session(engine) as s:
        mx_id = svc.clonar_normativa(s, cl_id, "MX_NOM051", "México", "México").id
        s.commit()
    with Session(engine) as s:
        svc.establecer_activa(s, mx_id)
        s.commit()
    with Session(engine) as s:
        activas = s.query(Normativa).filter_by(es_activa=True).all()
        assert len(activas) == 1 and activas[0].id == mx_id
        assert s.get(Normativa, cl_id).es_activa is False
    print("OK — establecer_activa deja exactamente una normativa activa")


def test_eliminar_bloqueada_en_sistema():
    engine, cl_id = _engine_con_cl_rsa()
    try:
        with Session(engine) as s:
            svc.eliminar_normativa(s, cl_id)
    except ValueError as exc:
        assert "sistema" in str(exc)
        print("OK — eliminar_normativa bloqueada en es_sistema=True")
    else:
        raise AssertionError("debía bloquear eliminar es_sistema=True")


def test_eliminar_normativa_no_sistema():
    engine, cl_id = _engine_con_cl_rsa()
    with Session(engine) as s:
        mx_id = svc.clonar_normativa(s, cl_id, "MX_NOM051", "México", "México").id
        s.commit()
    with Session(engine) as s:
        svc.eliminar_normativa(s, mx_id)
        s.commit()
    with Session(engine) as s:
        assert s.get(Normativa, mx_id) is None
    print("OK — eliminar_normativa en una normativa no-sistema sí funciona")


def test_validar_configuracion_json():
    try:
        svc.validar_configuracion_json("{not valid json")
    except ValueError as exc:
        assert "JSON inválido" in str(exc)
    else:
        raise AssertionError("debía fallar por sintaxis")

    try:
        svc.validar_configuracion_json(json.dumps({"metadata": {}}))
    except ValueError as exc:
        assert "Faltan bloques" in str(exc)
    else:
        raise AssertionError("debía fallar por bloques faltantes")

    assert svc.validar_configuracion_json(json.dumps(PERFIL_CL_RSA)) == PERFIL_CL_RSA
    print("OK — validar_configuracion_json: sintaxis + los 8 bloques obligatorios")


def test_actualizar_configuracion():
    engine, cl_id = _engine_con_cl_rsa()
    with Session(engine) as s:
        ar_id = svc.clonar_normativa(s, cl_id, "AR_TEST", "Argentina Test", "Argentina").id
        s.commit()

    try:
        with Session(engine) as s:
            svc.actualizar_configuracion(s, cl_id, json.dumps(PERFIL_CL_RSA))
    except ValueError as exc:
        assert "sistema" in str(exc)
    else:
        raise AssertionError("debía bloquear editar es_sistema=True")

    perfil_modificado = json.loads(json.dumps(PERFIL_CL_RSA))  # copia profunda
    perfil_modificado["micronutrientes"]["umbral_minimo_declaracion_pct"] = 10.0
    with Session(engine) as s:
        svc.actualizar_configuracion(s, ar_id, json.dumps(perfil_modificado),
                                     nombre="Argentina Editada")
        s.commit()
    with Session(engine) as s:
        ar = s.get(Normativa, ar_id)
        assert ar.nombre == "Argentina Editada"
        guardado = json.loads(ar.configuracion_json)
        assert guardado["micronutrientes"]["umbral_minimo_declaracion_pct"] == 10.0
    print("OK — actualizar_configuracion: bloqueo en es_sistema, edición real en un clon")


def test_asegurar_normativa_cl_rsa_sincroniza_perfil_desactualizado():
    """
    database.asegurar_normativa_cl_rsa() — no es parte de normativa_service
    pero vive al lado conceptualmente (persistencia de Normativa): si la
    fila CL_RSA (es_sistema=True) quedó con un configuracion_json viejo
    (ej. de una versión anterior de la app, antes de un ajuste normativo),
    la sincroniza con el PERFIL_CL_RSA vigente. Nunca toca un clon del
    usuario (es_sistema=False), aunque tenga el mismo perfil viejo.
    """
    import src.database as dbmod

    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    perfil_viejo = json.loads(json.dumps(PERFIL_CL_RSA))   # copia profunda
    perfil_viejo["sellos_advertencia"]["umbrales_solidos"][-1]["requiere_critico"] = False
    with Session(engine) as s:
        s.add(Normativa(codigo="CL_RSA", nombre="vieja", pais="Chile",
                        configuracion_json=json.dumps(perfil_viejo),
                        es_activa=True, es_sistema=True))
        s.add(Normativa(codigo="CLON_USUARIO", nombre="clon", pais="Chile",
                        configuracion_json=json.dumps(perfil_viejo),
                        es_activa=False, es_sistema=False))
        s.commit()

    engine_original = dbmod.engine
    dbmod.engine = engine
    try:
        actualizo_primera = dbmod.asegurar_normativa_cl_rsa()
        actualizo_segunda = dbmod.asegurar_normativa_cl_rsa()   # idempotente
    finally:
        dbmod.engine = engine_original

    assert actualizo_primera is True
    assert actualizo_segunda is False
    with Session(engine) as s:
        cl = s.query(Normativa).filter_by(codigo="CL_RSA").one()
        assert json.loads(cl.configuracion_json) == PERFIL_CL_RSA
        clon = s.query(Normativa).filter_by(codigo="CLON_USUARIO").one()
        assert json.loads(clon.configuracion_json) == perfil_viejo   # el clon no se tocó
    print("OK — asegurar_normativa_cl_rsa sincroniza CL_RSA desactualizado, nunca toca clones")


if __name__ == "__main__":
    test_clonar_normativa()
    test_clonar_codigo_duplicado_falla()
    test_establecer_activa_es_unica()
    test_eliminar_bloqueada_en_sistema()
    test_eliminar_normativa_no_sistema()
    test_validar_configuracion_json()
    test_actualizar_configuracion()
    test_asegurar_normativa_cl_rsa_sincroniza_perfil_desactualizado()
