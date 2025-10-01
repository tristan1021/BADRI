# -*- coding: utf-8 -*-
import os
import json
import xmlrpc.client
import pandas as pd
import time
import pickle
import math
from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict
import logging

# Configuración básica de logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Constantes y configuraciones
EXCLUIR_PALABRAS = ["urna", "ropa mascota", "(copia)", "halloween", "navidad"]

# Configuraciones de tiendas y rutas ahora se cargan dinámicamente desde config_ajustes.json
# Las constantes hardcodeadas fueron removidas para usar configuración flexible

COLUMNS_OUT = [
    "Código", 
    "Referencia Interna", 
    "Descripción", 
    "Cantidad", 
    "Categoría",
    "Inventario Sucursal",
    "Inventario Bodega", 
    "Promedio Venta Mensual",
    "Es Nuevo",
    "Meses Inventario Antes",
    "Meses Inventario Después",
    "Total Solicitado",
    "Unidad de Reposición",
    "Mínimo Establecido"
]

CATEGORIAS_EXCLUIR = ["insumos", "otros"]

CONFIG_DEFAULT = {
    "meses_inventario": {
        "general": 1,
        "categorias": {
            "alimento": {"regular": 1, "chica": 1},
            "accesorio": {"regular": 1, "chica": 1},
            "medicamento": {"regular": 2, "chica": 1}
        }
    },
    "minimos_alimentos": {"regular": 1, "chica": 1},
    "minimos_accesorios": {
        "regular": {"default": 3, "correa": 2, "collar": 2, "juguete": 1},
        "chica": {"default": 2, "correa": 1, "collar": 1, "juguete": 1}
    },
    "minimos_medicamentos": {"regular": 1, "chica": 1},
    "minimos_para_pedir": {
        "regular": {"default": 2},
        "chica": {"default": 1}
    },
    "opciones_productos_grandes": {"excluir_de_tiendas_chicas": True},
    "reglas_stock_cero": {
        "aplicar_minimo_sin_ventas": True,
        "considerar_ventas_minimas": True,
        "umbral_ventas_minimas": 1
    }
}

# --- Funciones auxiliares ---

def limpiar_nombre_producto(nombre):
    if not nombre:
        return ""
    nombre = nombre.replace("(copia)", "").strip()
    while "  " in nombre:
        nombre = nombre.replace("  ", " ")
    return nombre

def obtener_ruta(tienda, config=None):
    """Obtiene la ruta de distribución de una tienda desde la configuración."""
    if config is None:
        logger.warning("No se proporcionó configuración para obtener_ruta, devolviendo SIN_RUTA")
        return "SIN_RUTA"
        
    tienda = tienda.lower()
    rutas = config.get("configuracion_tiendas", {}).get("rutas", {})
    
    for ruta, tiendas in rutas.items():
        if tienda in [t.lower() for t in tiendas]:
            return ruta
    return "SIN_RUTA"

def obtener_rutas_configuradas(config):
    """Obtiene todas las rutas configuradas desde el JSON"""
    return config.get("configuracion_tiendas", {}).get("rutas", {})

def crear_item_producto(product_info, cantidad, categoria_nombre, stock_sucursal, stock_bodega, promedio_venta, es_nuevo, meses_antes, meses_despues, total_solicitado):
    # Obtener unidad de reposición y mínimo establecido desde el product_info
    unidad_reposicion = obtener_unidad_reposicion(product_info)
    minimo_establecido = obtener_minimo_establecido(product_info)
    
    return {
        "Código": product_info.get("barcode", ""),
        "Referencia Interna": product_info.get("default_code", ""),
        "Descripción": product_info.get("nombre_correcto", ""),
        "Cantidad": cantidad,
        "Categoría": categoria_nombre,
        "Inventario Sucursal": stock_sucursal,
        "Inventario Bodega": stock_bodega,
        "Promedio Venta Mensual": promedio_venta,
        "Es Nuevo": "Sí" if es_nuevo else "No",
        "Meses Inventario Antes": meses_antes,
        "Meses Inventario Después": meses_despues,
        "Total Solicitado": total_solicitado,
        "Unidad de Reposición": unidad_reposicion,
        "Mínimo Establecido": minimo_establecido
    }

def determinar_tipo_producto(categoria_nombre, nombre_producto):
    categoria = str(categoria_nombre).lower()
    nombre = str(nombre_producto).lower()
    if any(palabra in nombre or palabra in categoria for palabra in EXCLUIR_PALABRAS):
        return "otros"
    if "insumo" in categoria or "gasto" in categoria:
        return "insumos"
    if "alimento" in categoria or "medicado" in categoria or "treat" in categoria:
        return "alimentos"
    elif "accesorio" in categoria:
        return "accesorios"
    elif "medicamento" in categoria or "vacuna" in categoria or "vacunas" in categoria:
        return "medicamentos"
    return "otros"

def es_producto_halloween_o_navidad(product_info):
    if product_info.get("x_studio_halloween", False):
        return True, "Campo x_studio_halloween = True"
    if product_info.get("x_studio_navidad", False):
        return True, "Campo x_studio_navidad = True"
    nombre = str(product_info.get("nombre_correcto", "")).lower()
    if "halloween" in nombre:
        return True, "Palabra 'halloween' en nombre"
    if "navidad" in nombre:
        return True, "Palabra 'navidad' en nombre"
    categoria = ""
    if product_info.get("categ_id") and len(product_info["categ_id"]) > 1:
        categoria = str(product_info["categ_id"][1]).lower()
    if "halloween" in categoria:
        return True, "Palabra 'halloween' en categoría"
    if "navidad" in categoria:
        return True, "Palabra 'navidad' en categoría"
    template = product_info.get("product_template", {})
    if template.get("x_studio_halloween", False):
        return True, "Campo x_studio_halloween en template = True"
    if template.get("x_studio_navidad", False):
        return True, "Campo x_studio_navidad en template = True"
    template_name = str(template.get("name", "")).lower()
    if "halloween" in template_name:
        return True, "Palabra 'halloween' en nombre template"
    if "navidad" in template_name:
        return True, "Palabra 'navidad' en nombre template"
    return False, ""

def es_producto_solo_clinica(product_info):
    if product_info.get("x_studio_solo_clinica", False):
        return True, "Campo x_studio_solo_clinica = True en variante"
    template = product_info.get("product_template", {})
    if template.get("x_studio_solo_clinica", False):
        return True, "Campo x_studio_solo_clinica = True en template"
    return False, ""

def tienda_tiene_clinica(tienda):
    """FUNCIÓN HEREDADA: Mantiene compatibilidad pero ahora usa configuración por defecto
    RECOMENDADO: Usar tienda_tiene_clinica_config(tienda, config) en su lugar"""
    # Lista hardcodeada como fallback para compatibilidad
    tiendas_con_clinica_default = {
        "plaza emporio", "ocean mall", "bella vista", "albrook fields", 
        "brisas del golf", "calle 50", "santa maria", "villa zaita"
    }
    return tienda.lower() in tiendas_con_clinica_default

def sugerido_top2_6meses(linea):
    ventas = [
        linea.get('qty_month0', 0),
        linea.get('qty_month1', 0),
        linea.get('qty_month2', 0),
        linea.get('qty_month3', 0),
        linea.get('qty_month4', 0),
        linea.get('qty_month5', 0),
    ]
    ventas = [float(v) for v in ventas if v is not None]
    if not ventas:
        return 0
    top2 = sorted(ventas, reverse=True)[:2]
    return int(round(sum(top2) / 2))

def obtener_unidad_reposicion(product_info):
    try:
        unidad_variante = int(product_info.get("x_studio_unidad_de_reposicin", 0))
        if unidad_variante > 0:
            return unidad_variante
    except Exception:
        pass
    plantilla = product_info.get("product_template", {})
    try:
        unidad_plantilla = int(plantilla.get("x_studio_unidad_de_reposicin", 0))
        if unidad_plantilla > 0:
            return unidad_plantilla
    except Exception:
        pass
    return 1

def obtener_minimo_establecido(product_info):
    """Obtiene el mínimo establecido del producto desde los campos de Odoo"""
    try:
        # Primero intentar desde la variante
        minimo_variante = int(product_info.get("x_studio_inventario_minimo", 0))
        if minimo_variante > 0:
            return minimo_variante
    except Exception:
        pass
    
    # Luego intentar desde la plantilla
    plantilla = product_info.get("product_template", {})
    try:
        minimo_plantilla = int(plantilla.get("x_studio_inventario_minimo", 0))
        if minimo_plantilla > 0:
            return minimo_plantilla
    except Exception:
        pass
    
    return 0

def verificar_antiguedad_datos_reposicion(odoo):
    """Verifica la antigüedad de los datos de reposición en Odoo"""
    try:
        logger.info("Verificando antigüedad de datos de reposición...")
        
        # Buscar registros de stock.warehouse.orderpoint más recientes
        registros_reposicion = odoo.execute(
            'stock.warehouse.orderpoint',
            'search_read',
            [[]],
            {'fields': ['create_date'], 'limit': 1, 'order': 'create_date desc'}
        )
        
        if not registros_reposicion:
            logger.warning("No se encontraron registros de reposición")
            return {
                'es_antiguo': True,
                'mensaje': 'No se encontraron datos de reposición en el sistema',
                'fecha_creacion': None,
                'dias_antiguedad': None
            }
        
        fecha_creacion_str = registros_reposicion[0]['create_date']
        # Convertir la fecha de Odoo a datetime
        fecha_creacion = datetime.strptime(fecha_creacion_str, '%Y-%m-%d %H:%M:%S')
        fecha_actual = datetime.now()
        
        # Calcular diferencia en días
        diferencia = fecha_actual - fecha_creacion
        dias_antiguedad = diferencia.days
        
        es_antiguo = dias_antiguedad > 1
        
        resultado = {
            'es_antiguo': es_antiguo,
            'fecha_creacion': fecha_creacion_str,
            'dias_antiguedad': dias_antiguedad,
            'mensaje': f'Los datos de reposición fueron creados hace {dias_antiguedad} día(s)'
        }
        
        if es_antiguo:
            resultado['mensaje'] = f'⚠️ ALERTA: Los datos de reposición tienen {dias_antiguedad} día(s) de antigüedad. Se recomienda actualizar los datos en Odoo.'
            resultado['instrucciones'] = 'Vaya a Odoo → Módulo de reposición estimada → Archivar las actuales → Generar nuevas para las tiendas'
        
        logger.info(f"Verificación completada: {resultado['mensaje']}")
        return resultado
        
    except Exception as e:
        logger.error(f"Error verificando antigüedad de datos: {e}")
        return {
            'es_antiguo': True,
            'mensaje': f'Error verificando datos de reposición: {str(e)}',
            'fecha_creacion': None,
            'dias_antiguedad': None
        }

def cargar_configuracion(path="config_ajustes.json"):
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
        logger.info(f"Configuración cargada desde {path}")
        return config
    except Exception as e:
        logger.warning(f"No se pudo cargar {path}, usando configuración por defecto: {e}")
        return CONFIG_DEFAULT

# NUEVAS FUNCIONES PARA CONFIGURACIÓN DINÁMICA DE TIENDAS

def obtener_configuracion_tienda(tienda, config):
    """Obtiene la configuración de una tienda específica desde el JSON"""
    tiendas_config = config.get("configuracion_tiendas", {}).get("tiendas", {})
    tienda_normalizada = tienda.lower().strip()
    
    # Buscar configuración exacta
    if tienda_normalizada in tiendas_config:
        return tiendas_config[tienda_normalizada]
    
    # Configuración por defecto
    return {
        "tamano": "grande",
        "tiene_clinica": False
    }

def obtener_tipo_tienda_dinamico(tienda, config):
    """Determina si una tienda es 'regular' (grande) o 'chica' basado en configuración"""
    tienda_config = obtener_configuracion_tienda(tienda, config)
    tamano = tienda_config.get("tamano", "grande")
    return "chica" if tamano == "chica" else "regular"

def tienda_tiene_clinica_config(tienda, config):
    """NUEVA FUNCIÓN: Verifica si una tienda tiene clínica usando configuración JSON"""
    tienda_config = obtener_configuracion_tienda(tienda, config)
    return tienda_config.get("clinica", False)

def obtener_tiendas_por_tipo(config):
    """Obtiene listas de tiendas regulares y chicas desde configuración"""
    tiendas_config = config.get("configuracion_tiendas", {}).get("tiendas", {})
    tiendas_regulares = set()
    tiendas_chicas = set()
    
    for nombre, configuracion in tiendas_config.items():
        if configuracion.get("tamano", "grande") == "chica":
            tiendas_chicas.add(nombre.lower())
        else:
            tiendas_regulares.add(nombre.lower())
    
    return tiendas_regulares, tiendas_chicas

def obtener_tiendas_con_clinica(config):
    """Obtiene lista de tiendas que tienen clínica desde configuración"""
    tiendas_config = config.get("configuracion_tiendas", {}).get("tiendas", {})
    tiendas_con_clinica = set()
    
    for nombre, configuracion in tiendas_config.items():
        if configuracion.get("clinica", False):
            tiendas_con_clinica.add(nombre.lower())
    
    return tiendas_con_clinica

def obtener_meses_inventario_por_categoria_y_tienda(categoria_nombre, tipo_tienda, config, tienda_nombre=None):
    """Obtiene meses de inventario específicos por categoría y tipo de tienda con factor de clínica"""
    categoria = categoria_nombre.lower() if categoria_nombre else ""
    meses_generales = config.get("meses_inventario", {}).get("general", 1)
    categorias_config = config.get("meses_inventario", {}).get("categorias", {})
    meses_categoria = meses_generales
    
    # Buscar configuración específica por categoría y tipo
    if categoria in categorias_config:
        meses_categoria = categorias_config[categoria].get(tipo_tienda, meses_generales)
    
    # Lógica especial para Calle 50 (mantener compatibilidad)
    if tienda_nombre and tienda_nombre.strip().lower() == "calle 50":
        meses_categoria += 0.5
    
    # NUEVO: Aplicar factor adicional para medicamentos en tiendas con clínica
    if tienda_nombre and ("medicamento" in categoria or "vacuna" in categoria):
        if tienda_tiene_clinica_config(tienda_nombre, config):
            factor_clinica = config.get("factor_clinica", 1.5)
            meses_categoria = meses_categoria * factor_clinica
            
    return meses_categoria

def obtener_minimo_categoria(subcategoria, tipo_tienda, config):
    minimos_accesorios = config.get("minimos_accesorios", {})
    if not subcategoria:
        return minimos_accesorios.get(tipo_tienda, {}).get("default", 3)
    subcategoria = subcategoria.lower()
    minimos_tipo = minimos_accesorios.get(tipo_tienda, {})
    for clave, valor in minimos_tipo.items():
        if clave.lower() in subcategoria:
            return valor
    return minimos_tipo.get("default", 3)

def obtener_minimo_alimento(tipo_tienda, config):
    minimos_alimentos = config.get("minimos_alimentos", {})
    return minimos_alimentos.get(tipo_tienda, 1)

def obtener_minimo_medicamento(tipo_tienda, config, tienda=None):
    """Obtiene mínimo específico para medicamentos con factor adicional para clínicas"""
    minimos_medicamentos = config.get("minimos_medicamentos", {})
    minimo_base = minimos_medicamentos.get(tipo_tienda, 1)
    
    # Aplicar factor adicional si la tienda tiene clínica
    if tienda and tienda_tiene_clinica_config(tienda, config):
        stock_adicional = config.get("stock_adicional_clinica", 5)
        minimo_base = max(minimo_base, stock_adicional)
        
    return minimo_base

def obtener_minimo_para_pedir(subcategoria, tipo_tienda, config):
    minimos_pedir = config.get("minimos_para_pedir", {})
    if not subcategoria:
        return minimos_pedir.get(tipo_tienda, {}).get("default", 2)
    subcategoria = subcategoria.lower()
    minimos_tipo = minimos_pedir.get(tipo_tienda, {})
    for clave, valor in minimos_tipo.items():
        if clave.lower() in subcategoria:
            return valor
    return minimos_tipo.get("default", 2)

def debe_excluir_producto_grande(product_info, tienda, config):
    opciones = config.get("opciones_productos_grandes", {})
    if not opciones.get("excluir_de_tiendas_chicas", True):
        return False
    es_producto_grande = product_info.get("product_template", {}).get("x_studio_producto_grande", False)
    if not es_producto_grande:
        return False
    tipo_tienda = obtener_tipo_tienda_dinamico(tienda, config)
    return tipo_tienda == "chica"

def aplicar_reglas_stock_cero_mejoradas(promedio_top2, config):
    reglas = config.get("reglas_stock_cero", {})
    if not reglas.get("aplicar_minimo_sin_ventas", True):
        return False
    if reglas.get("considerar_ventas_minimas", True):
        umbral = reglas.get("umbral_ventas_minimas", 1)
        return promedio_top2 <= umbral
    return promedio_top2 == 0

# --- Clase para conexión Odoo ---

class OdooConnection:
    def __init__(self):
        self.url = "https://blackdogpanama.odoo.com"
        self.db = "dev-psdc-blackdogpanama-prod-3782039"
        self.username = "mercadeo@blackdogpanama.com"
        self.password = "Emanuel1010."
        self.uid = None
        self.models = None
        self.connect()

    def connect(self):
        logger.info("Conectando a Odoo...")
        if not self.url.startswith("http://") and not self.url.startswith("https://"):
            raise ValueError("La URL de Odoo debe empezar con http:// o https://")
        try:
            common = xmlrpc.client.ServerProxy(f'{self.url}/xmlrpc/2/common')
            self.uid = common.authenticate(self.db, self.username, self.password, {})
            self.models = xmlrpc.client.ServerProxy(f'{self.url}/xmlrpc/2/object')
            logger.info("Conexión exitosa con Odoo")
        except Exception as e:
            logger.error(f"Error conectando a Odoo: {e}")
            raise

    def execute(self, model, method, *args, **kwargs):
        try:
            return self.models.execute_kw(
                self.db, self.uid, self.password,
                model, method, *args, **kwargs
            )
        except Exception as e:
            logger.error(f"Error ejecutando {method} en {model}: {e}")
            raise

# --- Caché productos ---

def get_cache_path():
    return Path("cache/products_cache.pkl")

def get_cache_metadata_path():
    return Path("cache/cache_metadata.json")

def is_cache_valid():
    metadata_path = get_cache_metadata_path()
    if not metadata_path.exists():
        return False
    try:
        with open(metadata_path, 'r') as f:
            metadata = json.load(f)
        last_update = datetime.fromisoformat(metadata['last_update'])
        return datetime.now() - last_update < timedelta(days=5)  # 5 días de validez
    except Exception as e:
        logger.error(f"Error verificando metadata del caché: {e}")
        return False

def save_products_cache(products_info):
    cache_path = get_cache_path()
    metadata_path = get_cache_metadata_path()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cache_path, 'wb') as f:
        pickle.dump(products_info, f)
    metadata = {
        'last_update': datetime.now().isoformat(),
        'products_count': len(products_info)
    }
    with open(metadata_path, 'w') as f:
        json.dump(metadata, f)
    logger.info(f"Caché actualizado con {len(products_info)} productos")

def load_products_cache():
    cache_path = get_cache_path()
    try:
        with open(cache_path, 'rb') as f:
            return pickle.load(f)
    except Exception as e:
        logger.error(f"Error cargando caché: {e}")
        return None

def get_product_info_with_cache(odoo, product_ids):
    if is_cache_valid():
        logger.info("Usando caché de productos...")
        cached_products = load_products_cache()
        if cached_products is not None:
            logger.info(f"Caché cargado con {len(cached_products)} productos")
            return cached_products
    logger.info("Caché no válido o no existe, consultando productos desde Odoo...")
    products_info = get_product_info_in_batches(odoo, product_ids)
    save_products_cache(products_info)
    return products_info

def get_product_info_in_batches(odoo, product_ids, batch_size=100):
    context_en = {'lang': 'en_US'}
    logger.info("Descargando todas las plantillas de productos (en inglés)...")

    all_templates = odoo.execute(
        'product.template',
        'search_read',
        [[]],
        {'fields': [
            'id', 'name', 'barcode', 'default_code',
            'x_studio_unidad_de_reposicin',
            'x_studio_halloween', 'x_studio_navidad', 'x_studio_solo_clinica',
            'x_studio_inventario_maximo', 'x_studio_inventario_minimo', 'x_studio_producto_grande',
            'create_date'
        ],
         'context': context_en}
    )

    template_by_barcode = {}
    template_by_ref = {}
    template_by_id = {}
    for template in all_templates:
        if template.get('barcode'):
            template_by_barcode[template['barcode']] = template
        if template.get('default_code'):
            template_by_ref[template['default_code']] = template
        template_by_id[template['id']] = template

    logger.info(f"{len(all_templates)} plantillas descargadas")
    products_info = {}
    total_products = len(product_ids)
    product_ids_list = list(product_ids)
    total_batches = (total_products + batch_size - 1) // batch_size

    logger.info(f"Progreso de consulta de productos: Total productos: {total_products}, Total lotes: {total_batches}")

    for batch_num, i in enumerate(range(0, total_products, batch_size), 1):
        batch = product_ids_list[i:i + batch_size]
        progress = (batch_num / total_batches) * 100
        logger.info(f"[{batch_num}/{total_batches}] {progress:.1f}% completado")

        try:
            batch_products = odoo.execute(
                'product.product',
                'read',
                [batch],
                {'fields': [
                    'id',
                    'barcode',
                    'default_code',
                    'name',
                    'display_name',
                    'categ_id',
                    'create_date',
                    'product_tmpl_id',
                    'uom_po_id',
                    'x_studio_unidad_de_reposicin',
                    'x_studio_inventario_minimo',
                    'x_studio_navidad',
                    'x_studio_halloween',
                    'x_studio_solo_clinica'
                ],
                'context': context_en}
            )

            for product in batch_products:
                template = None
                if product.get('product_tmpl_id'):
                    tmpl_id = product['product_tmpl_id'][0]
                    template = template_by_id.get(tmpl_id)
                if not template and product.get('barcode'):
                    template = template_by_barcode.get(product['barcode'])
                if not template and product.get('default_code'):
                    template = template_by_ref.get(product['default_code'])

                if template:
                    product['nombre_correcto'] = limpiar_nombre_producto(template['name'])
                    product['x_studio_halloween'] = template.get('x_studio_halloween', False)
                    product['x_studio_navidad'] = template.get('x_studio_navidad', False)
                    product['x_studio_solo_clinica'] = template.get('x_studio_solo_clinica', False)
                    product['product_template'] = template
                else:
                    product['nombre_correcto'] = limpiar_nombre_producto(product.get('name', ''))
                    product['x_studio_halloween'] = False
                    product['x_studio_navidad'] = False
                    product['x_studio_solo_clinica'] = False
                    product['product_template'] = {}

                products_info[product['id']] = product

        except Exception as e:
            logger.error(f"Error procesando lote {batch_num}: {e}")
            continue

        time.sleep(0.05)

    logger.info("Consulta de productos completada")
    return products_info

def aplicar_reglas_cantidad_corregida(
    product_info, promedio_top2, stock_tienda, tienda, tipo, subcategoria=None,
    meses_inventario=1, disponible=0, productos_unidad_repos_invalida=None, config=None
):
    try:
        unidad_repos = obtener_unidad_reposicion(product_info)
        if not isinstance(unidad_repos, int) or unidad_repos < 1:
            if productos_unidad_repos_invalida is not None:
                productos_unidad_repos_invalida.append({
                    "producto": product_info.get("nombre_correcto", ""),
                    "codigo": product_info.get("default_code", "SIN CODIGO"),
                    "categoria": str(product_info.get("categ_id", ["", ""])[1]) if product_info.get("categ_id") else ""
                })
            return 0, "Unidad de reposición inválida"

        if disponible < unidad_repos:
            return 0, "Stock en bodega insuficiente"

        tipo_tienda = obtener_tipo_tienda_dinamico(tienda, config)

        if stock_tienda == 0 and aplicar_reglas_stock_cero_mejoradas(promedio_top2, config) and disponible >= unidad_repos:
            cantidad_minima = 0
            motivo = "Pedido mínimo por stock 0"
            
            if tipo == "accesorios":
                cantidad_minima = obtener_minimo_categoria(subcategoria, tipo_tienda, config)
                motivo = "Pedido mínimo por stock 0 (accesorios)"
            elif tipo == "alimentos":
                cantidad_minima = obtener_minimo_alimento(tipo_tienda, config)
                motivo = "Pedido mínimo por stock 0 (alimentos)"
            elif tipo == "medicamentos":
                cantidad_minima = obtener_minimo_medicamento(tipo_tienda, config, tienda)
                motivo = "Pedido mínimo por stock 0 (medicamentos)"

            minimo_producto = product_info.get("product_template", {}).get("x_studio_inventario_minimo", 0)
            if minimo_producto and minimo_producto > 0:
                if minimo_producto > cantidad_minima:
                    cantidad_minima = minimo_producto
                    motivo = "Pedido mínimo por stock 0 (mínimo producto)"

            cantidad = int(math.ceil(float(cantidad_minima) / unidad_repos) * unidad_repos)

            if cantidad > disponible:
                cantidad = (disponible // unidad_repos) * unidad_repos
                motivo += " - ajustado por stock bodega"
            
            if cantidad >= unidad_repos:
                minimo_pedir = obtener_minimo_para_pedir(subcategoria, tipo_tienda, config)
                if cantidad < minimo_pedir:
                    return 0, f"Cantidad {cantidad} menor que mínimo para pedir {minimo_pedir}"
                return cantidad, motivo

        cantidad_objetivo = promedio_top2 * meses_inventario
        cantidad_a_pedir = max(0, cantidad_objetivo - stock_tienda)

        cantidad_minima_categoria = 0
        motivo = "Pedido basado en ventas"
        
        if tipo == "accesorios" and subcategoria:
            minimo_categoria = obtener_minimo_categoria(subcategoria, tipo_tienda, config)
            if stock_tienda < minimo_categoria:
                cantidad_minima_categoria = minimo_categoria - stock_tienda
                motivo = "Pedido ajustado por mínimo categoría (accesorios)"
        elif tipo == "alimentos":
            minimo_alimento = obtener_minimo_alimento(tipo_tienda, config)
            if stock_tienda < minimo_alimento:
                cantidad_minima_categoria = minimo_alimento - stock_tienda
                motivo = "Pedido ajustado por mínimo categoría (alimentos)"
        elif tipo == "medicamentos":
            minimo_medicamento = obtener_minimo_medicamento(tipo_tienda, config, tienda)
            if stock_tienda < minimo_medicamento:
                cantidad_minima_categoria = minimo_medicamento - stock_tienda
                motivo = "Pedido ajustado por mínimo categoría (medicamentos)"

        minimo_producto = product_info.get("product_template", {}).get("x_studio_inventario_minimo", 0)
        cantidad_minima_producto = 0
        if minimo_producto and minimo_producto > 0:
            if stock_tienda < minimo_producto:
                cantidad_minima_producto = minimo_producto - stock_tienda
                motivo = "Pedido ajustado para alcanzar mínimo de inventario (producto)"

        cantidad = max(cantidad_a_pedir, cantidad_minima_categoria, cantidad_minima_producto)

        if cantidad > 0:
            cantidad = int(math.ceil(float(cantidad) / unidad_repos) * unidad_repos)

        maximo_producto = product_info.get("product_template", {}).get("x_studio_inventario_maximo", 0)
        if maximo_producto and maximo_producto > 0:
            maximo_pedido_posible = maximo_producto - stock_tienda
            if maximo_pedido_posible <= 0:
                return 0, "Stock en sucursal supera máximo permitido"
            else:
                maximo_pedido_redondeado = int(math.ceil(float(maximo_pedido_posible) / unidad_repos) * unidad_repos)
                if cantidad > maximo_pedido_redondeado:
                    cantidad = maximo_pedido_redondeado
                    motivo = "Pedido ajustado por inventario máximo"

        if cantidad <= 0:
            return 0, "Cantidad calculada <= 0"

        if cantidad > disponible:
            cantidad = (disponible // unidad_repos) * unidad_repos
            motivo += " - ajustado por stock bodega"

        minimo_pedir = obtener_minimo_para_pedir(subcategoria, tipo_tienda, config)
        if cantidad < minimo_pedir:
            return 0, f"Cantidad {cantidad} menor que mínimo para pedir {minimo_pedir}"

        if cantidad < unidad_repos:
            return 0, "Cantidad menor que unidad de reposición tras ajuste"

        return int(cantidad), motivo
        
    except Exception as e:
        logger.error(f"Error en aplicar_reglas_cantidad para producto {product_info.get('default_code', '')}: {e}")
        return 0, f"Error: {e}"

def consolidar_productos(productos):
    consolidado = {}
    for p in productos:
        key = (p["Código"], p["Referencia Interna"], p["Descripción"], p["Categoría"], p["Inventario Sucursal"], p["Inventario Bodega"], p["Promedio Venta Mensual"], p["Es Nuevo"])
        if key in consolidado:
            consolidado[key]["Cantidad"] += p["Cantidad"]
        else:
            consolidado[key] = p.copy()
    return list(consolidado.values())

def exportar_excel_pedido(df, path):
    try:
        df = df.sort_values(["Categoría", "Descripción"])
        
        # Usar xlsxwriter para mejor formato
        with pd.ExcelWriter(path, engine='xlsxwriter') as writer:
            df.to_excel(writer, sheet_name='Pedido', index=False)
            
            # Obtener el workbook y worksheet para aplicar formato
            workbook = writer.book
            worksheet = writer.sheets['Pedido']
            
            # Definir formatos
            header_format = workbook.add_format({
                'bold': True,
                'text_wrap': True,
                'valign': 'top',
                'fg_color': '#D7E4BC',
                'border': 1
            })
            
            money_format = workbook.add_format({'num_format': '#,##0'})
            decimal_format = workbook.add_format({'num_format': '#,##0.00'})
            nuevo_format = workbook.add_format({'fg_color': '#FFE6CC'})  # Naranja claro para productos nuevos
            
            # Aplicar formato a los encabezados
            for col_num, value in enumerate(df.columns.values):
                worksheet.write(0, col_num, value, header_format)
            
            # Aplicar formato a las celdas de datos
            for row in range(1, len(df) + 1):
                # Formato para cantidades (columnas numéricas)
                if 'Cantidad' in df.columns:
                    cantidad_col = list(df.columns).index('Cantidad')
                    worksheet.write(row, cantidad_col, df.iloc[row-1, cantidad_col], money_format)
                
                if 'Inventario Sucursal' in df.columns:
                    inv_suc_col = list(df.columns).index('Inventario Sucursal')
                    worksheet.write(row, inv_suc_col, df.iloc[row-1, inv_suc_col], money_format)
                
                if 'Inventario Bodega' in df.columns:
                    inv_bod_col = list(df.columns).index('Inventario Bodega')
                    worksheet.write(row, inv_bod_col, df.iloc[row-1, inv_bod_col], money_format)
                
                if 'Promedio Venta Mensual' in df.columns:
                    prom_col = list(df.columns).index('Promedio Venta Mensual')
                    worksheet.write(row, prom_col, df.iloc[row-1, prom_col], decimal_format)
                
                if 'Meses Inventario Antes' in df.columns:
                    meses_antes_col = list(df.columns).index('Meses Inventario Antes')
                    worksheet.write(row, meses_antes_col, df.iloc[row-1, meses_antes_col], decimal_format)
                
                if 'Meses Inventario Después' in df.columns:
                    meses_despues_col = list(df.columns).index('Meses Inventario Después')
                    worksheet.write(row, meses_despues_col, df.iloc[row-1, meses_despues_col], decimal_format)
                
                # Resaltar productos nuevos
                if 'Es Nuevo' in df.columns:
                    es_nuevo_col = list(df.columns).index('Es Nuevo')
                    if df.iloc[row-1, es_nuevo_col] == 'Sí':
                        # Aplicar formato de fondo a toda la fila para productos nuevos
                        for col in range(len(df.columns)):
                            cell_value = df.iloc[row-1, col]
                            worksheet.write(row, col, cell_value, nuevo_format)
            
            # Ajustar ancho de columnas
            for i, column in enumerate(df.columns):
                max_length = max(
                    df[column].astype(str).map(len).max(),  # Longitud máxima en la columna
                    len(str(column))  # Longitud del encabezado
                ) + 2
                worksheet.set_column(i, i, min(max_length, 50))  # Máximo 50 caracteres de ancho
            
            # Agregar filtros automáticos
            worksheet.autofilter(0, 0, len(df), len(df.columns) - 1)
            
    except Exception as e:
        logger.error(f"Error exportando Excel {path}: {e}")
        # Fallback a export simple si falla el formato
        try:
            df.to_excel(path, index=False)
        except Exception as e2:
            logger.error(f"Error en fallback export {path}: {e2}")

def exportar_excel_pedido_con_no_suplidos(df_pedido, df_no_suplidos, path):
    """Exporta un Excel con dos hojas: pedido y no suplidos con formato mejorado"""
    try:
        with pd.ExcelWriter(path, engine='xlsxwriter') as writer:
            # Ordenar DataFrames
            df_pedido = df_pedido.sort_values(["Categoría", "Descripción"])
            
            # Exportar hoja de Pedido
            df_pedido.to_excel(writer, sheet_name='Pedido', index=False)
            
            # Obtener workbook para aplicar formato
            workbook = writer.book
            
            # Definir formatos
            header_format = workbook.add_format({
                'bold': True,
                'text_wrap': True,
                'valign': 'top',
                'fg_color': '#D7E4BC',
                'border': 1
            })
            
            money_format = workbook.add_format({'num_format': '#,##0'})
            decimal_format = workbook.add_format({'num_format': '#,##0.00'})
            nuevo_format = workbook.add_format({'fg_color': '#FFE6CC'})
            no_suplido_format = workbook.add_format({'fg_color': '#FFCCCC'})  # Rojo claro para no suplidos
            
            # Aplicar formato a la hoja de Pedido
            if not df_pedido.empty:
                worksheet_pedido = writer.sheets['Pedido']
                
                # Formato de encabezados
                for col_num, value in enumerate(df_pedido.columns.values):
                    worksheet_pedido.write(0, col_num, value, header_format)
                
                # Aplicar formato a datos
                for row in range(1, len(df_pedido) + 1):
                    # Formato para cantidades
                    for col_name, col_format in [
                        ('Cantidad', money_format),
                        ('Inventario Sucursal', money_format),
                        ('Inventario Bodega', money_format),
                        ('Promedio Venta Mensual', decimal_format),
                        ('Meses Inventario Antes', decimal_format),
                        ('Meses Inventario Después', decimal_format)
                    ]:
                        if col_name in df_pedido.columns:
                            col_idx = list(df_pedido.columns).index(col_name)
                            worksheet_pedido.write(row, col_idx, df_pedido.iloc[row-1, col_idx], col_format)
                    
                    # Resaltar productos nuevos
                    if 'Es Nuevo' in df_pedido.columns:
                        es_nuevo_col = list(df_pedido.columns).index('Es Nuevo')
                        if df_pedido.iloc[row-1, es_nuevo_col] == 'Sí':
                            for col in range(len(df_pedido.columns)):
                                cell_value = df_pedido.iloc[row-1, col]
                                worksheet_pedido.write(row, col, cell_value, nuevo_format)
                
                # Ajustar ancho de columnas y filtros
                for i, column in enumerate(df_pedido.columns):
                    max_length = max(
                        df_pedido[column].astype(str).map(len).max(),
                        len(str(column))
                    ) + 2
                    worksheet_pedido.set_column(i, i, min(max_length, 50))
                
                worksheet_pedido.autofilter(0, 0, len(df_pedido), len(df_pedido.columns) - 1)
            
            # Exportar hoja de No Suplidos si hay datos
            if not df_no_suplidos.empty:
                df_no_suplidos = df_no_suplidos.sort_values(["Categoría", "Descripción"])
                df_no_suplidos.to_excel(writer, sheet_name='No Suplidos', index=False)
                
                worksheet_no_suplidos = writer.sheets['No Suplidos']
                
                # Formato de encabezados para No Suplidos
                for col_num, value in enumerate(df_no_suplidos.columns.values):
                    worksheet_no_suplidos.write(0, col_num, value, header_format)
                
                # Aplicar formato rojo claro a todas las filas de no suplidos
                for row in range(1, len(df_no_suplidos) + 1):
                    for col in range(len(df_no_suplidos.columns)):
                        cell_value = df_no_suplidos.iloc[row-1, col]
                        worksheet_no_suplidos.write(row, col, cell_value, no_suplido_format)
                
                # Ajustar ancho de columnas y filtros para No Suplidos
                for i, column in enumerate(df_no_suplidos.columns):
                    max_length = max(
                        df_no_suplidos[column].astype(str).map(len).max(),
                        len(str(column))
                    ) + 2
                    worksheet_no_suplidos.set_column(i, i, min(max_length, 50))
                
                worksheet_no_suplidos.autofilter(0, 0, len(df_no_suplidos), len(df_no_suplidos.columns) - 1)
                
    except Exception as e:
        logger.error(f"Error exportando Excel con no suplidos {path}: {e}")
        # Fallback a export simple
        try:
            with pd.ExcelWriter(path, engine='xlsxwriter') as writer:
                df_pedido.to_excel(writer, sheet_name='Pedido', index=False)
                if not df_no_suplidos.empty:
                    df_no_suplidos.to_excel(writer, sheet_name='No Suplidos', index=False)
        except Exception as e2:
            logger.error(f"Error en fallback export con no suplidos {path}: {e2}")

def generar_master_consolidado(productos):
    consolidado = {}
    for producto in productos:
        key = (producto["Código"], producto["Referencia Interna"], producto["Descripción"], producto["Categoría"])
        if key in consolidado:
            consolidado[key]["Cantidad"] += producto["Cantidad"]
        else:
            consolidado[key] = producto.copy()
    return list(consolidado.values())

def escribir_log_mejorado(log_path, productos_no_suplidos, resumen_tiendas, productos_unidad_repos_invalida, 
                         detalle_pedidos, productos_excluidos, estadisticas):
    try:
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(f"LOG DE PEDIDOS SUGERIDOS - {datetime.now()}\n")
            f.write("=" * 80 + "\n\n")

            f.write(" ESTADÍSTICAS GENERALES\n")
            f.write("-" * 50 + "\n")
            f.write(f"Productos procesados: {estadisticas.get('productos_procesados', 0)}\n")
            f.write(f"Productos con pedidos: {estadisticas.get('productos_con_pedidos', 0)}\n")
            f.write(f"Productos excluidos: {len(productos_excluidos)}\n")
            f.write(f"Productos con unidad repos inválida: {len(productos_unidad_repos_invalida)}\n")
            f.write(f"Productos solo clínica excluidos: {estadisticas.get('productos_solo_clinica_excluidos', 0)}\n")

            f.write("\n" + "=" * 80 + "\n\n")

            if productos_excluidos:
                f.write(" PRODUCTOS EXCLUIDOS DEL PROCESAMIENTO\n")
                f.write("-" * 50 + "\n")
                halloween_count = 0
                navidad_count = 0
                solo_clinica_count = 0
                otros_count = 0
                
                for p in productos_excluidos:
                    f.write(f" {p['producto']} - Motivo: {p['motivo']}\n")
                    if "halloween" in p['motivo'].lower():
                        halloween_count += 1
                    elif "navidad" in p['motivo'].lower():
                        navidad_count += 1
                    elif "solo clínica" in p['motivo'].lower():
                        solo_clinica_count += 1
                    else:
                        otros_count += 1
                
                f.write(f"\n RESUMEN DE EXCLUSIONES:\n")
                f.write(f"    Productos de Halloween: {halloween_count}\n")
                f.write(f"    Productos de Navidad: {navidad_count}\n")
                f.write(f"    Productos solo clínica: {solo_clinica_count}\n")
                f.write(f"    Otros motivos: {otros_count}\n")
                f.write("\n" + "=" * 80 + "\n\n")

            f.write(" PRODUCTOS NO SUPLIDOS POR FALTA DE STOCK EN BODEGA\n")
            f.write("-" * 50 + "\n")
            for p in productos_no_suplidos:
                f.write(f" {p['producto']} ({p['categoria']}) en {p['tienda'].title()}: Solicitado {p['solicitado']}, Entregado {p['entregado']} ({p['motivo']})\n")

            f.write("\n" + "=" * 80 + "\n\n")

            f.write(" RESUMEN DE PRODUCTOS ENVIADOS POR TIENDA\n")
            f.write("-" * 50 + "\n")
            for tienda, resumen in resumen_tiendas.items():
                f.write(f"\n {tienda.upper()}\n")
                for tipo, cantidad in resumen.items():
                    f.write(f"   {tipo.title()}: {cantidad} unidades\n")

            f.write("\n" + "=" * 80 + "\n\n")

            f.write(" DETALLE DE MOTIVOS DE PEDIDO POR TIENDA Y PRODUCTO\n")
            f.write("-" * 50 + "\n")
            for tienda, productos in detalle_pedidos.items():
                f.write(f"\n {tienda.upper()}\n")
                for p in productos:
                    f.write(f" {p['producto']} ({p['categoria']}): Cantidad {p['cantidad']} - Motivo: {p['motivo']}\n")

            if productos_unidad_repos_invalida:
                f.write("\n" + "=" * 80 + "\n\n")
                f.write(" PRODUCTOS CON UNIDAD DE REPOSICIÓN INVÁLIDA\n")
                f.write("-" * 50 + "\n")
                for p in productos_unidad_repos_invalida:
                    f.write(f" {p['producto']} ({p['codigo']}) - {p['categoria']}\n")
    except Exception as e:
        logger.error(f"Error escribiendo log {log_path}: {e}")

# --- Función principal ---

def cargar_datos_reposicion():
    odoo = OdooConnection()
    logger.info("Buscando órdenes de reposición en estado borrador...")
    orders = odoo.execute(
        'estimated.replenishment.order',
        'search_read',
        [[('state', '=', 'draft')]],
        {'fields': ['id', 'shop_pos_ids']}
    )
    logger.info(f"Encontradas {len(orders)} órdenes en estado borrador")

    all_lines = []
    all_product_ids = set()

    for order in orders:
        order_id = order['id']
        try:
            lines = odoo.execute(
                'estimated.replenishment.order.line',
                'search_read',
                [[('order_id', '=', order_id)]],
                {
                    'fields': [
                        'product_id',
                        'qty_to_order',
                        'qty_to_order_recommend',
                        'qty_in_wh',
                        'shop_pos_id',
                        'total_avg',
                        'uom_po_id',
                        'qty_to_hand',
                        'qty_month0', 'qty_month1', 'qty_month2',
                        'qty_month3', 'qty_month4', 'qty_month5'
                    ]
                }
            )
            for line in lines:
                if line.get('product_id') and line.get('shop_pos_id'):
                    all_lines.append(line)
                    all_product_ids.add(line['product_id'][0])
        except Exception as e:
            logger.error(f"Error procesando orden {order_id}: {e}")
            continue

    return odoo, all_lines, all_product_ids

def procesar_pedidos_odoo_con_solo_clinica(output_dir="Pedidos_Sugeridos", config=None, progress_callback=None):
    try:
        if progress_callback:
            progress_callback("Iniciando proceso de pedidos sugeridos...")
        
        logger.info("INICIANDO PROCESO DE PEDIDOS SUGERIDOS")
        logger.info("PRODUCTOS DE HALLOWEEN Y NAVIDAD SERÁN EXCLUIDOS AUTOMÁTICAMENTE")
        logger.info("PRODUCTOS SOLO CLÍNICA SOLO IRÁN A TIENDAS CON CLÍNICA")
        
        os.makedirs(output_dir, exist_ok=True)

        if progress_callback:
            progress_callback("Cargando datos de reposición...")
        
        odoo, all_lines, all_product_ids = cargar_datos_reposicion()
        logger.info(f"Consultando información de {len(all_product_ids)} productos únicos...")
        
        if progress_callback:
            progress_callback(f"Consultando información de {len(all_product_ids)} productos...")
        
        product_dict = get_product_info_with_cache(odoo, all_product_ids)

        agrupado = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        masters = defaultdict(lambda: defaultdict(list))
        resumen_tiendas = defaultdict(lambda: defaultdict(int))
        productos_no_suplidos = []
        productos_unidad_repos_invalida = []
        detalle_pedidos = defaultdict(list)
        productos_excluidos = []

        if progress_callback:
            progress_callback("Aplicando reglas de negocio y filtros de exclusión...")
        
        logger.info("Aplicando reglas de negocio y FILTROS DE EXCLUSIÓN...")

        lineas_por_producto = defaultdict(list)
        for line in all_lines:
            product_id = line['product_id'][0]
            lineas_por_producto[product_id].append(line)

        productos_procesados = 0
        productos_con_pedidos = 0
        productos_halloween_excluidos = 0
        productos_navidad_excluidos = 0
        productos_solo_clinica_excluidos = 0

        total_productos = len(lineas_por_producto)
        
        for idx, (product_id, lineas) in enumerate(lineas_por_producto.items()):
            productos_procesados += 1
            
            if progress_callback and idx % 100 == 0:
                progress_callback(f"Procesando producto {idx + 1} de {total_productos}...")
            
            product_info = product_dict.get(product_id, {})
            
            if not product_info or not product_info.get("categ_id"):
                productos_excluidos.append({
                    "producto": f"ID: {product_id}",
                    "motivo": "Sin información de producto o categoría"
                })
                continue

            categoria_nombre = str(product_info["categ_id"][1]) if len(product_info["categ_id"]) > 1 else ""
            nombre = product_info.get("nombre_correcto", "")
            tipo = determinar_tipo_producto(categoria_nombre, nombre)

            es_estacional, motivo_estacional = es_producto_halloween_o_navidad(product_info)
            if es_estacional:
                productos_excluidos.append({
                    "producto": nombre,
                    "motivo": motivo_estacional
                })
                if "halloween" in motivo_estacional.lower():
                    productos_halloween_excluidos += 1
                elif "navidad" in motivo_estacional.lower():
                    productos_navidad_excluidos += 1
                continue

            es_solo_clinica, motivo_clinica = es_producto_solo_clinica(product_info)

            if tipo in CATEGORIAS_EXCLUIR:
                productos_excluidos.append({
                    "producto": nombre,
                    "motivo": f"Categoría excluida: {tipo}"
                })
                continue

            stock_bodega = float(lineas[0].get('qty_in_wh', 0) or 0)
            if stock_bodega <= 0:
                productos_excluidos.append({
                    "producto": nombre,
                    "motivo": "Sin stock en bodega"
                })
                continue

            # Ordenar líneas para priorizar "calle 50" primero, luego por ventas descendentes
            lineas.sort(key=lambda l: (0 if l['shop_pos_id'][1].strip().lower() == "calle 50" else 1, -sugerido_top2_6meses(l)))
            disponible = int(stock_bodega)
            producto_tuvo_pedidos = False

            for l in lineas:
                tienda = l['shop_pos_id'][1].strip().lower()
                stock_tienda = int(l.get('qty_to_hand') or 0)
                promedio_top2 = sugerido_top2_6meses(l)

                if es_solo_clinica and not tienda_tiene_clinica_config(tienda, config):
                    continue

                if debe_excluir_producto_grande(product_info, tienda, config):
                    continue

                tipo_tienda = obtener_tipo_tienda_dinamico(tienda, config)

                meses = obtener_meses_inventario_por_categoria_y_tienda(categoria_nombre, tipo_tienda, config, tienda_nombre=tienda)

                cantidad_final, motivo = aplicar_reglas_cantidad_corregida(
                    product_info=product_info,
                    promedio_top2=promedio_top2,
                    stock_tienda=stock_tienda,
                    tienda=tienda,
                    tipo=tipo,
                    subcategoria=categoria_nombre,
                    meses_inventario=meses,
                    disponible=disponible,
                    productos_unidad_repos_invalida=productos_unidad_repos_invalida,
                    config=config
                )

                if cantidad_final > disponible:
                    productos_no_suplidos.append({
                        "tienda": tienda,
                        "producto": nombre,
                        "categoria": categoria_nombre,
                        "solicitado": cantidad_final,
                        "entregado": disponible,
                        "motivo": "Stock insuficiente en bodega"
                    })
                    cantidad_final = disponible
                    motivo = "Ajustado por stock insuficiente en bodega"

                if cantidad_final <= 0:
                    continue

                disponible -= cantidad_final
                producto_tuvo_pedidos = True

                es_nuevo = False
                try:
                    create_date_str = product_info.get('create_date')
                    if create_date_str:
                        create_date = datetime.fromisoformat(create_date_str)
                        if datetime.now() - create_date <= timedelta(days=60):
                            es_nuevo = True
                except Exception:
                    pass

                # Calcular meses inventario antes y después
                meses_antes = round(stock_tienda / promedio_top2, 2) if promedio_top2 > 0 else 0
                meses_despues = round((stock_tienda + cantidad_final) / promedio_top2, 2) if promedio_top2 > 0 else 0

                # Total solicitado global se calculará después

                item = crear_item_producto(product_info, cantidad_final, categoria_nombre, stock_tienda, stock_bodega, promedio_top2, es_nuevo, meses_antes, meses_despues, 0)
                ruta = obtener_ruta(tienda, config)
                agrupado[ruta][tienda][tipo].append(item)
                
                if tipo in ["alimentos", "accesorios", "medicamentos"]:
                    masters[ruta][tipo].append(item)
                
                resumen_tiendas[tienda][tipo] += cantidad_final

                detalle_pedidos[tienda].append({
                    "producto": nombre,
                    "categoria": categoria_nombre,
                    "cantidad": cantidad_final,
                    "motivo": motivo
                })

                unidad_repos = obtener_unidad_reposicion(product_info)
                if disponible < unidad_repos:
                    break

            if producto_tuvo_pedidos:
                productos_con_pedidos += 1
            elif es_solo_clinica:
                productos_solo_clinica_excluidos += 1

        estadisticas = {
            "productos_procesados": productos_procesados,
            "productos_con_pedidos": productos_con_pedidos,
            "productos_halloween_excluidos": productos_halloween_excluidos,
            "productos_navidad_excluidos": productos_navidad_excluidos,
            "productos_solo_clinica_excluidos": productos_solo_clinica_excluidos
        }

        if progress_callback:
            progress_callback("Generando archivos de pedidos...")

        logger.info(f"RESUMEN DE PROCESAMIENTO:")
        logger.info(f"    Productos procesados: {productos_procesados}")
        logger.info(f"    Productos con pedidos: {productos_con_pedidos}")
        logger.info(f"    Productos de Halloween excluidos: {productos_halloween_excluidos}")
        logger.info(f"    Productos de Navidad excluidos: {productos_navidad_excluidos}")
        logger.info(f"    Productos solo clínica limitados: {productos_solo_clinica_excluidos}")
        logger.info(f"    Total productos excluidos: {len(productos_excluidos)}")

        secuencia_global = get_next_global_sequence()
        logger.info(f"Secuencia global para esta ejecución: {secuencia_global}")

        medicamentos_dir = os.path.join(output_dir, "medicamentos")
        os.makedirs(medicamentos_dir, exist_ok=True)

        tipo_map = {
            "alimentos": "alimentos",
            "accesorios": "accesorios",
            "medicamentos": "farmacia"
        }

        # Calcular total solicitado global por referencia interna
        total_solicitado_por_producto = defaultdict(int)
        for ruta, tiendas in agrupado.items():
            for tienda, tipos in tiendas.items():
                for tipo, productos in tipos.items():
                    for p in productos:
                        total_solicitado_por_producto[p["Referencia Interna"]] += p["Cantidad"]

        # Exportar archivos por ruta, tienda y tipo con hoja No Suplidos y columnas extras
        for ruta, tiendas in agrupado.items():
            ruta_dir = os.path.join(output_dir, f"{ruta}_PEDIDO_{secuencia_global}")
            os.makedirs(ruta_dir, exist_ok=True)

            for tienda, tipos in tiendas.items():
                nombre_tienda = tienda.title().replace(" ", "_")
                carpeta_tienda = os.path.join(ruta_dir, nombre_tienda)
                os.makedirs(carpeta_tienda, exist_ok=True)

                for tipo, productos in tipos.items():
                    if tipo in CATEGORIAS_EXCLUIR:
                        continue
                    if not productos:
                        continue

                    productos_consolidados = consolidar_productos(productos)

                    # Actualizar Total Solicitado y meses inventario antes y después (por si consolidación cambió)
                    for p in productos_consolidados:
                        p["Total Solicitado"] = total_solicitado_por_producto.get(p["Referencia Interna"], 0)
                        # meses inventario antes y después ya calculados antes

                    # Manejar caso donde no hay productos
                    if productos_consolidados:
                        df = pd.DataFrame(productos_consolidados)[COLUMNS_OUT]
                    else:
                        # Crear DataFrame vacío con las columnas requeridas
                        df = pd.DataFrame(columns=COLUMNS_OUT)

                    tipo_nombre = tipo_map.get(tipo, tipo)
                    nombre_archivo = f"{nombre_tienda}-{secuencia_global}-{tipo_nombre}.xlsx"

                    if tipo == "medicamentos":
                        exportar_excel_pedido(df, os.path.join(medicamentos_dir, nombre_archivo))
                        logger.info(f"    └─ {nombre_archivo} ({len(df)} productos) [Medicamentos en carpeta global]")
                    else:
                        # Filtrar productos no suplidos para esta tienda y tipo
                        no_suplidos_tienda_tipo = []
                        for pns in productos_no_suplidos:
                            if pns['tienda'].strip().lower() == tienda and determinar_tipo_producto(pns['categoria'], pns['producto']) == tipo:
                                no_suplidos_tienda_tipo.append({
                                    "Código": "",
                                    "Referencia Interna": "",
                                    "Descripción": pns['producto'],
                                    "Cantidad": pns['solicitado'] - pns['entregado'],
                                    "Categoría": pns['categoria'],
                                    "Inventario Sucursal": 0,
                                    "Inventario Bodega": 0,
                                    "Promedio Venta Mensual": 0,
                                    "Es Nuevo": "No",
                                    "Meses Inventario Antes": 0,
                                    "Meses Inventario Después": 0,
                                    "Total Solicitado": 0
                                })
                        df_no_suplidos = pd.DataFrame(no_suplidos_tienda_tipo) if no_suplidos_tienda_tipo else pd.DataFrame(columns=df.columns)

                        exportar_excel_pedido_con_no_suplidos(df, df_no_suplidos, os.path.join(carpeta_tienda, nombre_archivo))
                        logger.info(f"    └─ {nombre_archivo} ({len(df)} productos) con hoja No Suplidos")

        # Exportar masters por ruta y tipo
        for ruta, tipos in masters.items():
            ruta_dir = os.path.join(output_dir, f"{ruta}_PEDIDO_{secuencia_global}")
            os.makedirs(ruta_dir, exist_ok=True)
            
            for tipo_master in ["alimentos", "accesorios", "medicamentos"]:
                if tipo_master in tipos:
                    productos_master = [p for p in tipos[tipo_master] if p["Cantidad"] > 0]
                    if productos_master:
                        productos_consolidados = generar_master_consolidado(productos_master)
                        # Manejar caso donde no hay productos master
                        if productos_consolidados:
                            df_master = pd.DataFrame(productos_consolidados)[COLUMNS_OUT]
                        else:
                            # Crear DataFrame vacío con las columnas requeridas
                            df_master = pd.DataFrame(columns=COLUMNS_OUT)
                        master_filename = f"MASTER_{tipo_master.upper()}_{ruta}_{secuencia_global}.xlsx"
                        master_path = os.path.join(ruta_dir, master_filename)
                        exportar_excel_pedido(df_master, master_path)
                        logger.info(f"   {master_filename} ({len(df_master)} productos únicos)")

        # Exportar master global
        todos_los_productos = []
        for ruta, tiendas in agrupado.items():
            for tienda, tipos in tiendas.items():
                for tipo, productos in tipos.items():
                    if tipo not in CATEGORIAS_EXCLUIR:
                        todos_los_productos.extend(productos)

        master_global = generar_master_consolidado(todos_los_productos)
        # Manejar caso donde no hay productos para master global
        if master_global:
            df_master_global = pd.DataFrame(master_global)[COLUMNS_OUT]
        else:
            # Crear DataFrame vacío con las columnas requeridas
            df_master_global = pd.DataFrame(columns=COLUMNS_OUT)
        master_global_path = os.path.join(output_dir, f"MASTER_GLOBAL_{secuencia_global}.xlsx")
        exportar_excel_master_con_resumen(df_master_global, master_global_path, estadisticas)
        logger.info(f"MASTER_GLOBAL generado: {master_global_path} ({len(df_master_global)} productos únicos)")

        # Generar reporte de productos bajo stock en bodega incluyendo productos no suplidos
        productos_bajo_stock = {}
        for product_id, lineas in lineas_por_producto.items():
            stock_bodega = float(lineas[0].get('qty_in_wh', 0) or 0)
            if stock_bodega <= 0:
                continue
            stock_total_tiendas = sum(int(l.get('qty_to_hand') or 0) for l in lineas)
            total_solicitado = sum(int(l.get('qty_to_order') or 0) for l in lineas)
            if stock_bodega < stock_total_tiendas or any(
                p['producto'] == product_dict.get(product_id, {}).get('nombre_correcto', '') for p in productos_no_suplidos
            ):
                product_info = product_dict.get(product_id, {})
                nombre = product_info.get("nombre_correcto", "")
                categoria_nombre = str(product_info["categ_id"][1]) if len(product_info.get("categ_id", [])) > 1 else ""
                codigo = product_info.get("barcode", "")
                referencia = product_info.get("default_code", "")
                productos_bajo_stock[product_id] = {
                    "Código": codigo,
                    "Referencia Interna": referencia,
                    "Descripción": nombre,
                    "Categoría": categoria_nombre,
                    "Stock Bodega": stock_bodega,
                    "Stock Total Tiendas": stock_total_tiendas,
                    "Total Solicitado": total_solicitado
                }

        # Agregar productos no suplidos que no estén en productos_bajo_stock
        for pns in productos_no_suplidos:
            nombre = pns['producto']
            product_id = None
            for pid, pinfo in product_dict.items():
                if pinfo.get('nombre_correcto', '') == nombre:
                    product_id = pid
                    break
            if product_id and product_id not in productos_bajo_stock:
                product_info = product_dict.get(product_id, {})
                categoria_nombre = str(product_info["categ_id"][1]) if len(product_info.get("categ_id", [])) > 1 else ""
                codigo = product_info.get("barcode", "")
                referencia = product_info.get("default_code", "")
                stock_bodega = float(product_info.get('qty_in_wh', 0) or 0)
                total_solicitado = sum(p['solicitado'] for p in productos_no_suplidos if p['producto'] == nombre)
                productos_bajo_stock[product_id] = {
                    "Código": codigo,
                    "Referencia Interna": referencia,
                    "Descripción": nombre,
                    "Categoría": categoria_nombre,
                    "Stock Bodega": stock_bodega,
                    "Stock Total Tiendas": 0,
                    "Total Solicitado": total_solicitado
                }

        if productos_bajo_stock:
            df_bajo_stock = pd.DataFrame(productos_bajo_stock.values())
            bajo_stock_path = os.path.join(output_dir, f"productos_bajo_stock_{secuencia_global}.xlsx")
            exportar_excel_pedido(df_bajo_stock, bajo_stock_path)
            logger.info(f"Reporte de productos bajo stock generado: {bajo_stock_path}")

        log_path = os.path.join(output_dir, f"log_pedidos_{secuencia_global}.txt")
        escribir_log_mejorado(
            log_path,
            productos_no_suplidos,
            resumen_tiendas,
            productos_unidad_repos_invalida,
            detalle_pedidos,
            productos_excluidos,
            estadisticas
        )

        if progress_callback:
            progress_callback("Proceso completado exitosamente!")

        logger.info("=" * 80)
        logger.info("PROCESO COMPLETADO EXITOSAMENTE")
        logger.info(f"{productos_halloween_excluidos} productos de Halloween fueron EXCLUIDOS")
        logger.info(f"{productos_navidad_excluidos} productos de Navidad fueron EXCLUIDOS")
        logger.info("Productos solo clínica LIMITADOS a tiendas con clínica")
        logger.info(f"Log detallado generado en: {log_path}")
        logger.info("=" * 80)
        
        return {
            "success": True,
            "estadisticas": estadisticas,
            "secuencia": secuencia_global,
            "log_path": log_path,
            "master_global_path": master_global_path
        }

    except Exception as e:
        error_msg = f"Error crítico en proceso principal: {e}"
        logger.error(error_msg)
        if progress_callback:
            progress_callback(f"Error: {error_msg}")
        return {
            "success": False,
            "error": error_msg,
            "estadisticas": None
        }

def get_next_global_sequence():
    now = datetime.now()
    return now.strftime("%Y%m%d_%H%M%S")

def exportar_excel_master_con_resumen(df, path, estadisticas=None):
    """Exporta Excel con hoja de datos principal y resumen ejecutivo"""
    try:
        df = df.sort_values(["Categoría", "Descripción"])
        
        with pd.ExcelWriter(path, engine='xlsxwriter') as writer:
            # Exportar datos principales
            df.to_excel(writer, sheet_name='Master', index=False)
            
            # Obtener workbook para aplicar formato
            workbook = writer.book
            worksheet = writer.sheets['Master']
            
            # Aplicar el formato mejorado igual que en la función principal
            header_format = workbook.add_format({
                'bold': True,
                'text_wrap': True,
                'valign': 'top',
                'fg_color': '#D7E4BC',
                'border': 1
            })
            
            money_format = workbook.add_format({'num_format': '#,##0'})
            decimal_format = workbook.add_format({'num_format': '#,##0.00'})
            nuevo_format = workbook.add_format({'fg_color': '#FFE6CC'})
            
            # Aplicar formato a los encabezados
            for col_num, value in enumerate(df.columns.values):
                worksheet.write(0, col_num, value, header_format)
            
            # Aplicar formato a las celdas de datos
            for row in range(1, len(df) + 1):
                # Formato para cantidades
                for col_name, col_format in [
                    ('Cantidad', money_format),
                    ('Inventario Sucursal', money_format),
                    ('Inventario Bodega', money_format),
                    ('Promedio Venta Mensual', decimal_format),
                    ('Meses Inventario Antes', decimal_format),
                    ('Meses Inventario Después', decimal_format)
                ]:
                    if col_name in df.columns:
                        col_idx = list(df.columns).index(col_name)
                        worksheet.write(row, col_idx, df.iloc[row-1, col_idx], col_format)
                
                # Resaltar productos nuevos
                if 'Es Nuevo' in df.columns:
                    es_nuevo_col = list(df.columns).index('Es Nuevo')
                    if df.iloc[row-1, es_nuevo_col] == 'Sí':
                        for col in range(len(df.columns)):
                            cell_value = df.iloc[row-1, col]
                            worksheet.write(row, col, cell_value, nuevo_format)
            
            # Ajustar ancho de columnas
            for i, column in enumerate(df.columns):
                max_length = max(
                    df[column].astype(str).map(len).max(),
                    len(str(column))
                ) + 2
                worksheet.set_column(i, i, min(max_length, 50))
            
            # Agregar filtros automáticos
            worksheet.autofilter(0, 0, len(df), len(df.columns) - 1)
            
            # Crear hoja de resumen ejecutivo
            crear_resumen_ejecutivo(df, 'Master', writer, estadisticas)
            
    except Exception as e:
        logger.error(f"Error exportando Excel master con resumen {path}: {e}")
        # Fallback a export simple si falla el formato
        try:
            df.to_excel(path, index=False)
        except Exception as e2:
            logger.error(f"Error en fallback export master {path}: {e2}")

def crear_resumen_ejecutivo(df, worksheet_name, writer, estadisticas=None):
    """Crea una hoja de resumen ejecutivo con métricas clave"""
    try:
        workbook = writer.book
        
        # Crear hoja de resumen
        resumen_sheet = workbook.add_worksheet('Resumen Ejecutivo')
        
        # Definir formatos
        title_format = workbook.add_format({
            'bold': True,
            'font_size': 16,
            'fg_color': '#366092',
            'font_color': 'white',
            'align': 'center'
        })
        
        subtitle_format = workbook.add_format({
            'bold': True,
            'font_size': 12,
            'fg_color': '#D7E4BC'
        })
        
        metric_format = workbook.add_format({
            'font_size': 11,
            'num_format': '#,##0'
        })
        
        decimal_metric_format = workbook.add_format({
            'font_size': 11,
            'num_format': '#,##0.00'
        })
        
        # Título principal
        resumen_sheet.merge_range('A1:F1', 'RESUMEN EJECUTIVO DE PEDIDOS', title_format)
        resumen_sheet.write('A2', f'Generado: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
        
        row = 4
        
        # Métricas generales
        resumen_sheet.write(row, 0, 'MÉTRICAS GENERALES', subtitle_format)
        row += 2
        
        if not df.empty:
            total_productos = len(df)
            total_cantidad = df['Cantidad'].sum() if 'Cantidad' in df.columns else 0
            productos_nuevos = len(df[df['Es Nuevo'] == 'Sí']) if 'Es Nuevo' in df.columns else 0
            
            resumen_sheet.write(row, 0, 'Total de productos únicos:')
            resumen_sheet.write(row, 1, total_productos, metric_format)
            row += 1
            
            resumen_sheet.write(row, 0, 'Cantidad total a pedir:')
            resumen_sheet.write(row, 1, total_cantidad, metric_format)
            row += 1
            
            resumen_sheet.write(row, 0, 'Productos nuevos (últimos 60 días):')
            resumen_sheet.write(row, 1, productos_nuevos, metric_format)
            row += 1
            
            if 'Inventario Bodega' in df.columns:
                valor_inventario_bodega = df['Inventario Bodega'].sum()
                resumen_sheet.write(row, 0, 'Total inventario bodega:')
                resumen_sheet.write(row, 1, valor_inventario_bodega, metric_format)
                row += 1
            
            # Métricas por categoría
            row += 1
            resumen_sheet.write(row, 0, 'DISTRIBUCIÓN POR CATEGORÍA', subtitle_format)
            row += 2
            
            if 'Categoría' in df.columns:
                categoria_stats = df.groupby('Categoría').agg({
                    'Cantidad': 'sum',
                    'Descripción': 'count'
                }).round(2)
                
                resumen_sheet.write(row, 0, 'Categoría')
                resumen_sheet.write(row, 1, 'Productos')
                resumen_sheet.write(row, 2, 'Cantidad Total')
                row += 1
                
                for categoria, stats in categoria_stats.iterrows():
                    resumen_sheet.write(row, 0, categoria)
                    resumen_sheet.write(row, 1, stats['Descripción'], metric_format)
                    resumen_sheet.write(row, 2, stats['Cantidad'], metric_format)
                    row += 1
        
        # Estadísticas del proceso si están disponibles
        if estadisticas:
            row += 2
            resumen_sheet.write(row, 0, 'ESTADÍSTICAS DE PROCESAMIENTO', subtitle_format)
            row += 2
            
            for key, value in estadisticas.items():
                label = key.replace('_', ' ').title() + ':'
                resumen_sheet.write(row, 0, label)
                resumen_sheet.write(row, 1, value, metric_format)
                row += 1
        
        # Ajustar anchos de columna
        resumen_sheet.set_column('A:A', 35)
        resumen_sheet.set_column('B:F', 15)
        
    except Exception as e:
        logger.error(f"Error creando resumen ejecutivo: {e}")

def ejecutar_pedidos_flask(progress_callback=None):
    try:
        logger.info("SISTEMA DE PEDIDOS BLACK DOG - CON LÓGICA DE SOLO CLÍNICA")
        logger.info("Los productos de Halloween y Navidad serán excluidos automáticamente")
        logger.info("Los productos solo clínica solo irán a tiendas con clínica")
        
        logger.info("TIENDAS CON CLÍNICA:")
        config = cargar_configuracion("config_ajustes.json")
        tiendas_con_clinica = obtener_tiendas_con_clinica(config)
        for tienda in sorted(tiendas_con_clinica):
            logger.info(f"    {tienda.title()}")
        
        resultado = procesar_pedidos_odoo_con_solo_clinica(config=config, progress_callback=progress_callback)
        
        if resultado["success"]:
            estadisticas = resultado["estadisticas"]
            logger.info("PROCESO COMPLETADO EXITOSAMENTE!")
            logger.info("ESTADÍSTICAS FINALES:")
            logger.info(f"   - Productos procesados: {estadisticas['productos_procesados']}")
            logger.info(f"   - Productos con pedidos: {estadisticas['productos_con_pedidos']}")
            logger.info(f"   - Productos de Halloween excluidos: {estadisticas['productos_halloween_excluidos']}")
            logger.info(f"   - Productos de Navidad excluidos: {estadisticas['productos_navidad_excluidos']}")
            logger.info(f"   - Productos solo clínica limitados: {estadisticas['productos_solo_clinica_excluidos']}")
            logger.info("CONFIRMADO: Los productos de Halloween fueron EXCLUIDOS del proceso")
            logger.info("CONFIRMADO: Los productos solo clínica solo van a tiendas con clínica")
        else:
            logger.error("El proceso falló. Revisa los errores anteriores.")
        
        return resultado
        
    except Exception as e:
        error_msg = f"Error en ejecutar_pedidos_flask: {e}"
        logger.error(error_msg)
        if progress_callback:
            progress_callback(f"Error: {error_msg}")
        return {
            "success": False,
            "error": error_msg,
            "estadisticas": None
        }

if __name__ == "__main__":
    resultado = ejecutar_pedidos_flask()
    if not resultado["success"]:
        exit(1)