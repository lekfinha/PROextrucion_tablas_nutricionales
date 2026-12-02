"""
Orquestación de Normativa — sin Tkinter. Mismo patrón que producto_service.py:
cada función recibe una Session abierta por el llamador, no hace commit por
su cuenta, y lanza ValueError con el mensaje para mostrarle al usuario si
algo no es válido.
"""

from __future__ import annotations

import json

from src.models.normativa import Normativa

# Las 8 claves de primer nivel que exige el esquema — ver src.normativas.PERFIL_CL_RSA.
BLOQUES_ESQUEMA = ("metadata", "tabla_nutricional", "sellos_advertencia",
                   "micronutrientes", "alergenos", "ingredientes_y_aditivos",
                   "descriptores_nutricionales", "reglas_infantiles")


def validar_configuracion_json(texto: str) -> dict:
    """
    Valida sintaxis JSON y presencia de los 8 bloques del esquema.
    Retorna el dict ya parseado. Lanza ValueError con el mensaje exacto
    para mostrarle al usuario si la sintaxis es inválida, si la raíz no es
    un objeto, o si falta algún bloque obligatorio.
    """
    try:
        perfil = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"JSON inválido: {exc.msg} (línea {exc.lineno}, columna {exc.colno}).") from exc
    if not isinstance(perfil, dict):
        raise ValueError(
            "El JSON debe ser un objeto (los bloques como claves), no una lista ni un valor suelto.")
    faltantes = [b for b in BLOQUES_ESQUEMA if b not in perfil]
    if faltantes:
        raise ValueError(f"Faltan bloques obligatorios del esquema: {', '.join(faltantes)}.")
    return perfil


def clonar_normativa(session, origen_id: int, codigo: str, nombre: str, pais: str) -> Normativa:
    """
    Clona el configuracion_json de `origen_id` en una Normativa nueva,
    es_sistema=False, es_activa=False — nunca reemplaza ni desactiva nada
    por su cuenta. `codigo` debe ser único (lo valida el UNIQUE de la
    columna al hacer flush/commit, propagado como IntegrityError).
    """
    origen = session.get(Normativa, origen_id)
    if origen is None:
        raise ValueError("Normativa de origen no encontrada.")
    codigo = codigo.strip()
    nombre = nombre.strip()
    pais = pais.strip()
    if not codigo or not nombre or not pais:
        raise ValueError("Código, nombre y país no pueden quedar vacíos.")
    nueva = Normativa(codigo=codigo, nombre=nombre, pais=pais,
                      descripcion=origen.descripcion,
                      configuracion_json=origen.configuracion_json,
                      es_activa=False, es_sistema=False)
    session.add(nueva)
    session.flush()
    return nueva


def establecer_activa(session, normativa_id: int) -> None:
    """Marca `normativa_id` como la normativa global activa y desactiva
    todas las demás, en la misma transacción (unicidad de es_activa)."""
    objetivo = session.get(Normativa, normativa_id)
    if objetivo is None:
        raise ValueError("Normativa no encontrada.")
    session.query(Normativa).filter(Normativa.id != normativa_id).update({"es_activa": False})
    objetivo.es_activa = True


def eliminar_normativa(session, normativa_id: int) -> None:
    """
    Elimina una normativa no-sistema. Bloqueado si es_sistema=True (hay que
    clonarla para editar/reemplazarla, nunca borrar el perfil oficial). Los
    Producto.normativa_id que la referenciaban vuelven solos a None
    (ondelete="SET NULL", aplicado porque PRAGMA foreign_keys está activo).
    """
    normativa = session.get(Normativa, normativa_id)
    if normativa is None:
        raise ValueError("Normativa no encontrada.")
    if normativa.es_sistema:
        raise ValueError(
            f"'{normativa.nombre}' es una normativa de sistema protegida; no se puede eliminar.")
    session.delete(normativa)


def actualizar_configuracion(session, normativa_id: int, texto_json: str,
                             nombre: str | None = None, pais: str | None = None,
                             descripcion: str | None = None) -> Normativa:
    """
    Valida y guarda un configuracion_json nuevo (y, si se pasan, los campos
    generales) para una normativa existente. Vuelve a bloquear
    es_sistema=True por si se llega a este servicio por otro camino que no
    sea el editor (que ya lo bloquea en modo solo-lectura) — clonar es la
    única forma de personalizar un perfil oficial.
    """
    normativa = session.get(Normativa, normativa_id)
    if normativa is None:
        raise ValueError("Normativa no encontrada.")
    if normativa.es_sistema:
        raise ValueError(
            f"'{normativa.nombre}' es una normativa de sistema protegida; clónala para editar.")
    perfil = validar_configuracion_json(texto_json)
    normativa.configuracion_json = json.dumps(perfil, ensure_ascii=False, indent=2)
    if nombre is not None and nombre.strip():
        normativa.nombre = nombre.strip()
    if pais is not None and pais.strip():
        normativa.pais = pais.strip()
    if descripcion is not None:
        normativa.descripcion = descripcion.strip() or None
    return normativa
