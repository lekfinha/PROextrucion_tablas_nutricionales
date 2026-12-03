"""
Orquestación de guardado/versionado de Producto — sin Tkinter.

Cada función recibe una Session abierta por el llamador y datos ya
parseados (dicts/listas, el mismo formato de `self._prod_receta`/
`self._prod_costos` de ProductoMixin), nunca widgets. No hace commit por
su cuenta (salvo que se indique lo contrario) para que el llamador pueda
encadenar varios pasos en una misma transacción. Las validaciones de
negocio lanzan ValueError con el mensaje para mostrarle al usuario;
duplicado de nombre se propaga como IntegrityError de SQLAlchemy, sin
capturarlo aquí — eso es decisión de la UI (mostrar messagebox, etc).
"""

from __future__ import annotations

from src.models.producto import (Producto, RecetaIngrediente, RecetaProducto,
                                  CostoOperativo, clonar_version)


def _reemplazar_receta_y_costos(session, producto_id: int, receta: list[dict],
                                costos: list[dict]) -> None:
    """Agrega a la sesión la receta_ingredientes/receta_productos/costos_operativos
    de `receta`/`costos` para `producto_id` (que ya debe tener las listas
    anteriores vacías — lo decide el llamador, antes de llamar a esto)."""
    for fila in receta:
        if fila["tipo"] == "ingrediente":
            session.add(RecetaIngrediente(producto_id=producto_id, ingrediente_id=fila["id"],
                                          proporcion=fila["pct"] / 100.0))
        else:
            session.add(RecetaProducto(padre_id=producto_id, hijo_id=fila["id"],
                                       proporcion=fila["pct"] / 100.0))
    for i, fila in enumerate(costos, 1):
        valor_db = fila["valor"] / 100.0 if fila["tipo"] == "porcentual" else fila["valor"]
        session.add(CostoOperativo(producto_id=producto_id, nombre=fila["nombre"],
                                   tipo=fila["tipo"], valor=valor_db, orden=i))


def crear_o_actualizar_producto(session, modo: str, prod_id: int | None, campos: dict,
                                receta: list[dict], costos: list[dict],
                                es_borrador: bool) -> Producto:
    """
    `modo`: "crear" o "editar". `campos`: el dict de _prod_leer_formulario()
    (nombre, descripcion, humedad_final, critico, es_vendible, tipo_alimento,
    categoria_id, porcion_g, gramaje_g, vida_util_dias_override,
    normativa_id, densidad). `normativa_id=None` significa "usa la
    normativa global activa", no "sin normativa" (ver Producto.normativa_id).
    `densidad=None` significa "sólido" (ver Producto.densidad).

    Reemplaza la receta/costos vigentes de `p` por `receta`/`costos`. No
    hace commit ni flush final — el llamador decide cuándo (para poder
    encadenar más pasos, ej. recetas anidadas, en la misma transacción).
    """
    if modo == "crear":
        p = Producto(nombre=campos["nombre"], descripcion=campos["descripcion"],
                    humedad_final=campos["humedad_final"], critico=campos["critico"],
                    es_vendible=campos["es_vendible"], porcion_g=campos["porcion_g"],
                    gramaje_g=campos["gramaje_g"],
                    vida_util_dias_override=campos["vida_util_dias_override"],
                    tipo_alimento=campos["tipo_alimento"],
                    categoria_id=campos["categoria_id"],
                    normativa_id=campos.get("normativa_id"),
                    densidad=campos.get("densidad"), es_borrador=es_borrador)
        session.add(p)
        session.flush()
        p.familia_id = p.id   # nace como v1 de su propia familia
    else:
        p = session.get(Producto, prod_id)
        if p is None:
            raise ValueError("Producto no encontrado.")
        p.nombre = campos["nombre"]
        p.descripcion = campos["descripcion"]
        p.humedad_final = campos["humedad_final"]
        p.critico = campos["critico"]
        p.es_vendible = campos["es_vendible"]
        p.porcion_g = campos["porcion_g"]
        p.gramaje_g = campos["gramaje_g"]
        p.vida_util_dias_override = campos["vida_util_dias_override"]
        p.tipo_alimento = campos["tipo_alimento"]
        p.categoria_id = campos["categoria_id"]
        p.normativa_id = campos.get("normativa_id")
        p.densidad = campos.get("densidad")
        p.es_borrador = es_borrador
        p.receta_ingredientes = []
        p.receta_productos = []
        p.costos_operativos = []
        session.flush()

    _reemplazar_receta_y_costos(session, p.id, receta, costos)
    session.flush()
    return p


def propagar_recetas_anidadas_modificadas(session, sub_ids_a_modificar: set[int],
                                          recetas_anidadas: dict[int, list[dict]]) -> None:
    """
    Persiste, en SU PROPIO Producto, la receta de cada sub-producto cuyo
    modo de guardado elegido fue "modificar la existente" (afecta a todo
    quien lo use como componente, no solo al producto que se está
    guardando). No toca costos_operativos — un sub-producto anidado no
    expone su propia cascada de costos en la matriz.
    """
    for sub_id in sub_ids_a_modificar:
        sub = session.get(Producto, sub_id)
        if sub is None:
            continue
        sub.receta_ingredientes = []
        sub.receta_productos = []
        session.flush()
        for fila in recetas_anidadas[sub_id]:
            if fila["tipo"] == "ingrediente":
                session.add(RecetaIngrediente(producto_id=sub_id, ingrediente_id=fila["id"],
                                              proporcion=fila["pct"] / 100.0))
            else:
                session.add(RecetaProducto(padre_id=sub_id, hijo_id=fila["id"],
                                           proporcion=fila["pct"] / 100.0))
    session.flush()


def clonar_sub_productos_anidados(session, sub_ids_a_clonar: dict[int, dict],
                                  orden_profundidad: list[int],
                                  recetas_anidadas: dict[int, list[dict]]) -> dict[int, int]:
    """
    Clona como nueva versión cada sub-producto en `orden_profundidad` (ya
    ordenado de más profundo a más superficial por el llamador, que es
    quien conoce la posición de cada uno en el árbol de la matriz en
    pantalla). `sub_ids_a_clonar`: {id: {"nota": str | None}}.

    Retorna {id_viejo: id_nuevo} para que el llamador repuntee sus
    referencias en memoria (self._prod_receta / self._prod_recetas_anidadas),
    que son estado de la UI y no le corresponden a este módulo.
    """
    repuntes: dict[int, int] = {}
    for sub_id in orden_profundidad:
        original = session.get(Producto, sub_id)
        if original is None:
            continue
        nota = sub_ids_a_clonar[sub_id]["nota"]
        nombre_temporal = f"{original.nombre} [clonando #{sub_id}]"
        nueva = clonar_version(session, original, nombre_temporal, nota=nota,
                               receta_override=recetas_anidadas.get(sub_id))
        session.flush()
        nueva.nombre = f"{original.nombre} — {nueva.etiqueta_version}"
        repuntes[sub_id] = nueva.id
    session.flush()
    return repuntes


def guardar_como_nueva_version(session, prod_id: int, campos: dict, receta: list[dict],
                               costos: list[dict], nota: str | None) -> Producto:
    """
    "🔀 Guardar como nueva versión": clona `prod_id` con el estado ACTUAL
    del formulario (receta, costos y campos generales), sin tocar la
    versión original ni a quienes ya la referencian.
    """
    original = session.get(Producto, prod_id)
    if original is None:
        raise ValueError("Producto no encontrado.")
    nombre_temporal = f"{original.nombre} [clonando #{prod_id}]"
    nueva = clonar_version(session, original, nombre_temporal, nota=nota,
                           receta_override=receta, costos_override=costos)
    session.flush()
    nueva.descripcion = campos["descripcion"]
    nueva.humedad_final = campos["humedad_final"]
    nueva.critico = campos["critico"]
    nueva.es_vendible = campos["es_vendible"]
    nueva.porcion_g = campos["porcion_g"]
    nueva.gramaje_g = campos["gramaje_g"]
    nueva.vida_util_dias_override = campos["vida_util_dias_override"]
    nueva.tipo_alimento = campos["tipo_alimento"]
    nueva.categoria_id = campos["categoria_id"]
    nueva.normativa_id = campos.get("normativa_id")
    nueva.densidad = campos.get("densidad")
    nueva.nombre = f"{campos['nombre']} — {nueva.etiqueta_version}"
    return nueva


def extraer_como_producto_nuevo(session, prod_id: int, nombre_nuevo: str) -> Producto:
    """
    "⤴ Guardar como producto nuevo": promueve la versión ya GUARDADA
    `prod_id` a un Producto independiente, con familia propia (nace v1).
    """
    original = session.get(Producto, prod_id)
    if original is None:
        raise ValueError("Producto no encontrado.")
    nueva = clonar_version(session, original, nombre_nuevo)
    session.flush()
    nueva.familia_id = nueva.id
    nueva.version_numero = 1
    nueva.version_nota = None
    return nueva
