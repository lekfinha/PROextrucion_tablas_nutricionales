from src.database import (engine, Base, migrar_columnas_faltantes,
                          sincronizar_catalogo_micronutrientes,
                          asegurar_familia_version)

# Importar TODOS los modelos para que Base.metadata los registre
# y create_all() cree sus tablas en data/nutricion.db
from src.models.ingrediente import Ingrediente                    # noqa: F401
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
from src.ui.app import AppNutricion


def inicializar_sistema():
    # Crea todas las tablas que no existen aún en data/nutricion.db
    Base.metadata.create_all(engine)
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

    # Iniciar la interfaz gráfica
    app = AppNutricion()
    app.mainloop()


if __name__ == "__main__":
    inicializar_sistema()