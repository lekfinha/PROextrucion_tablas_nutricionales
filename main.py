from src.database import (engine, Base, migrar_columnas_faltantes,
                          sincronizar_catalogo_micronutrientes,
                          asegurar_familia_version, migrar_vida_util_a_dias,
                          asegurar_configuracion_global, asegurar_gluten_desde_cereales,
                          asegurar_fabricante_generico, migrar_fichas_a_documentos,
                          asegurar_tipos_cambio, asegurar_normativa_cl_rsa,
                          asegurar_normativa_mx_nom051, asegurar_normativa_co_res2492,
                          asegurar_normativa_ar_ley27642)

# Importar TODOS los modelos para que Base.metadata los registre
# y create_all() cree sus tablas en data/nutricion.db
from src.models.ingrediente import Ingrediente, IngredienteDocumento  # noqa: F401
from src.models.empaque import Empaque                            # noqa: F401
from src.models.tipo_cambio import TipoCambio                     # noqa: F401
from src.models.normativa import Normativa                        # noqa: F401
from src.models.producto import (                                 # noqa: F401
    Producto,
    RecetaIngrediente,
    RecetaProducto,
    CostoOperativo,
)
from src.models.micronutriente import (                           # noqa: F401
    Micronutriente,
    ProductoMicronutriente,
    IngredienteMicronutriente,
)
from src.models.categoria import Categoria                        # noqa: F401
from src.models.configuracion import ConfiguracionGlobal           # noqa: F401
from src.ui.app import AppNutricion


def inicializar_sistema():
    # Crea todas las tablas que no existen aún en data/nutricion.db
    Base.metadata.create_all(engine)
    # Estandariza vida útil a días ANTES del paso genérico de columnas: ese
    # paso no sabe convertir valores, solo agregar columnas nuevas en blanco.
    migradas_dias = migrar_vida_util_a_dias()
    if migradas_dias:
        print("Vida útil migrada a días:", ", ".join(migradas_dias))
    # Traslada la ficha única (ruta_pdf_ficha) a ingrediente_documentos,
    # también ANTES del paso genérico de columnas (que es el que la borra).
    n_fichas = migrar_fichas_a_documentos()
    if n_fichas:
        print(f"Fichas técnicas migradas a documentos: {n_fichas}")
    # ...y agrega las columnas nuevas a las tablas que ya existían
    nuevas = migrar_columnas_faltantes()
    if nuevas:
        print("Columnas agregadas a la base de datos:", ", ".join(nuevas))
    nuevos_micros = sincronizar_catalogo_micronutrientes()
    if nuevos_micros:
        print("Micronutrientes agregados al catálogo:", ", ".join(nuevos_micros))
    n_familias = asegurar_familia_version()
    if n_familias:
        print(f"Productos sin versionar migrados a v1 de su propia familia: {n_familias}")
    asegurar_configuracion_global()
    creadas_tc = asegurar_tipos_cambio()
    if creadas_tc:
        print("Tipos de cambio inicializados (placeholder, editar tasa real):",
              ", ".join(creadas_tc))
    if asegurar_normativa_cl_rsa():
        print("Normativa CL_RSA (Chile) creada o actualizada al perfil vigente.")
    if asegurar_normativa_mx_nom051():
        print("Normativa MX_NOM051 (México) creada o actualizada al perfil vigente.")
    if asegurar_normativa_co_res2492():
        print("Normativa CO_RES2492 (Colombia) creada o actualizada al perfil vigente.")
    if asegurar_normativa_ar_ley27642():
        print("Normativa AR_LEY27642 (Argentina) creada o actualizada al perfil vigente.")
    n_gluten = asegurar_gluten_desde_cereales()
    if n_gluten:
        print(f"Ingredientes con cereal marcado sin su alérgeno Gluten corregidos: {n_gluten}")
    n_fabricante = asegurar_fabricante_generico()
    if n_fabricante:
        print(f"Ingredientes sin fabricante normalizados a 'Genérico': {n_fabricante}")

    # Iniciar la interfaz gráfica
    app = AppNutricion()
    app.mainloop()


if __name__ == "__main__":
    inicializar_sistema()