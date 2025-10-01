from flask import Flask, render_template, request, redirect, url_for, session, send_file, jsonify, abort
import os
import json
import subprocess
import zipfile
import time
import re
from datetime import datetime, timedelta
import pandas as pd
import xmlrpc.client
import io
import traceback
from functools import wraps
import logging
from pathlib import Path
import signal
import sys
import threading
from werkzeug.middleware.proxy_fix import ProxyFix

# ===== CONFIGURACIÓN DE LOGGING ROBUSTA =====
logging.basicConfig(
    level=logging.INFO, 
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('app.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# ===== CONFIGURACIÓN DE FLASK PARA PRODUCCIÓN =====
app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'bladri123-super-secret-key-2024-production')
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=45)
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024  # 100MB
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('FLASK_ENV') == 'production'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

# ===== CONSTANTES Y DIRECTORIOS =====
CONFIG_FILE = 'config_ajustes.json'
CONFIG_DEFAULT = 'config_default.json'
HISTORIAL_FILE = 'historial_zips.json'
HISTORIAL_TXT_FILE = 'historial_txt.json'
ZIPS_DIR = 'ZIPS_GENERADOS'
PEDIDOS_DIR = 'pedidos_sugeridos'
TXT_DIR = 'txt_subidos'
LOGS_DIR = 'logs'

for directory in [ZIPS_DIR, PEDIDOS_DIR, TXT_DIR, LOGS_DIR]:
    try:
        os.makedirs(directory, exist_ok=True)
        os.chmod(directory, 0o755)
    except Exception as e:
        logger.error(f"Error creando directorio {directory}: {e}")

location_map = {
    "BELLA VISTA": 41, "BRISAS DEL GOLF": 66, "ALBROOK FIELDS": 58,
    "CALLE 50": 74, "VERSALLES": 987, "COCO DEL MAR": 1029,
    "COSTA VERDE": 576, "VILLA ZAITA": 652, "CONDADO DEL REY": 660,
    "SANTA MARÍA": 99, "BRISAS NORTE": 668, "OCEAN MALL": 28,
    "PLAZA EMPORIO": 8, "BODEGA": 18, "DAVID": 1079
}

picking_type_map = {
    "BELLA VISTA": 154, "BRISAS DEL GOLF": 158, "ALBROOK FIELDS": 154,
    "CALLE 50": 160, "VERSALLES": 1821, "COCO DEL MAR": 1957,
    "COSTA VERDE": 329, "VILLA ZAITA": 398, "CONDADO DEL REY": 399,
    "SANTA MARÍA": 164, "BRISAS NORTE": 400, "OCEAN MALL": 152,
    "PLAZA EMPORIO": 126, "DAVID": 2034
}

alias_map = {
    "PARK PLAZA MALL (BELLA VISTA)": "BELLA VISTA",
    "ALTAPLZ BRISAS DEL GOLF": "BRISAS DEL GOLF",
    "AF - ALBROOK FIELDS": "ALBROOK FIELDS",
    "ALBROOK": "ALBROOK FIELDS",
    "C50 - CALLE 50": "CALLE 50",
    "SANTA MARIA": "SANTA MARÍA",
    "PH OCEAN MALL": "OCEAN MALL"
}

USERS_FILE = 'users.json'

def load_users():
    """Cargar usuarios desde archivo JSON"""
    try:
        if os.path.exists(USERS_FILE):
            with open(USERS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        else:
            # Usuarios por defecto
            default_users = {
                "admin": {"password": os.environ.get('ADMIN_PASS', "admin"), "role": "admin"},
                "seria_bd": {"password": os.environ.get('SERIA_PASS', "A1b2C3d4"), "role": "user"},
                "ricardo_bd": {"password": os.environ.get('RICARDO_PASS', "E5f6G7h8"), "role": "user"},
                "angie_bd": {"password": os.environ.get('ANGIE_PASS', "I9j0K1l2"), "role": "user"},
                "daniel_bd": {"password": os.environ.get('DANIEL_PASS', "M3n4O5p6"), "role": "user"},
                "hernan_bd": {"password": os.environ.get('HERNAN_PASS', "Q7r8S9t0"), "role": "user"},
                "luis_bd": {"password": os.environ.get('LUIS_PASS', "U1v2W3x4"), "role": "user"},
                "tristan_bd": {"password": os.environ.get('TRISTAN_PASS', "Y5z6A7b8"), "role": "admin"},
                "yesi_bd": {"password": os.environ.get('YESI_PASS', "C9d0E1f2"), "role": "user"},
                "roman_bd": {"password": os.environ.get('ROMAN_PASS', "G3h4I5j6"), "role": "user"}
            }
            save_users(default_users)
            return default_users
    except Exception as e:
        logger.error(f"Error cargando usuarios: {e}")
        return {}

def save_users(users_data):
    """Guardar usuarios en archivo JSON"""
    try:
        with open(USERS_FILE, 'w', encoding='utf-8') as f:
            json.dump(users_data, f, indent=2, ensure_ascii=False)
        return True
    except Exception as e:
        logger.error(f"Error guardando usuarios: {e}")
        return False

def get_user_password(username):
    """Obtener contraseña de usuario"""
    users_data = load_users()
    user_info = users_data.get(username)
    if user_info:
        return user_info.get('password') if isinstance(user_info, dict) else user_info
    return None

def is_admin(username):
    """Verificar si el usuario es administrador"""
    users_data = load_users()
    user_info = users_data.get(username)
    if isinstance(user_info, dict):
        return user_info.get('role') == 'admin'
    return username in ['admin', 'tristan_bd']  # Fallback para compatibilidad

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user' not in session:
            logger.warning(f"Acceso no autorizado desde {request.remote_addr} a {request.endpoint}")
            if request.is_json:
                return jsonify({"error": "No autorizado"}), 401
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def log_user_action(action, details=""):
    user = session.get('user', 'anonymous')
    ip = request.headers.get('X-Forwarded-For', request.remote_addr)
    logger.info(f"Usuario: {user} | Acción: {action} | Detalles: {details} | IP: {ip} | UA: {request.headers.get('User-Agent', 'Unknown')[:100]}")

def get_all_stores_from_routes(config):
    """Obtiene todas las tiendas configuradas en las rutas"""
    stores = set()
    rutas = config.get('configuracion_tiendas', {}).get('rutas', {})
    for route_stores in rutas.values():
        stores.update(route_stores)
    return stores

def get_odoo_connection():
    """Conexión robusta a Odoo con manejo de errores"""
    try:
        url = os.environ.get('ODOO_URL', "https://blackdogpanama.odoo.com")
        db = os.environ.get('ODOO_DB', "dev-psdc-blackdogpanama-prod-3782039")
        username = os.environ.get('ODOO_USER', "mercadeo@blackdogpanama.com")
        password = os.environ.get('ODOO_PASS', "Emanuel1010.")
        
        common = xmlrpc.client.ServerProxy(f'{url}/xmlrpc/2/common')
        uid = common.authenticate(db, username, password, {})
        
        if not uid:
            raise Exception("Autenticación fallida en Odoo")
            
        models = xmlrpc.client.ServerProxy(f'{url}/xmlrpc/2/object')
        logger.info(f"Conexión exitosa a Odoo - UID: {uid}")
        return db, uid, password, models
        
    except Exception as e:
        logger.error(f"Error conectando a Odoo: {e}")
        raise

def detect_file_format_and_columns(content_str):
    """Detecta formato de archivo y columnas disponibles"""
    try:
        # Probar diferentes separadores
        separadores = [';', ',', '\t', '|']
        mejor_separador = ';'
        max_columnas = 0
        
        for sep in separadores:
            try:
                df_test = pd.read_csv(io.StringIO(content_str), sep=sep, nrows=5)
                if len(df_test.columns) > max_columnas:
                    max_columnas = len(df_test.columns)
                    mejor_separador = sep
            except:
                continue
        
        # Leer con el mejor separador
        df = pd.read_csv(io.StringIO(content_str), sep=mejor_separador, dtype=str)
        df.columns = df.columns.str.replace('\ufeff', '', regex=False).str.strip().str.upper()
        
        columnas_detectadas = list(df.columns)
        
        # Detectar formato conocido
        formato_detectado = None
        columnas_formato1 = {
            'COD_BARRA': ['COD_BARRA', 'CODBARRA', 'CODIGO_BARRA', 'CODIGOBARRAS', 'BARCODE'],
            'CANTIDAD': ['CANTIDAD', 'CANT', 'QTY', 'QUANTITY'],
            'TIENDA': ['NBR_CLIENTE', 'TIENDA', 'SUCURSAL', 'BODEGA']
        }
        
        def encontrar_columna(posibles_nombres, columnas_df):
            for col in posibles_nombres:
                if col in columnas_df:
                    return col
            return None
        
        formato1_cols = {k: encontrar_columna(v, columnas_detectadas) for k, v in columnas_formato1.items()}
        
        if all(formato1_cols.values()):
            formato_detectado = 'FORMATO1_AUTO'
        else:
            formato_detectado = 'FORMATO_DESCONOCIDO'
        
        return {
            'formato': formato_detectado,
            'separador': mejor_separador,
            'columnas_detectadas': columnas_detectadas,
            'total_filas': len(df),
            'muestra_datos': df.head(3).to_dict('records') if len(df) > 0 else [],
            'mapeo_automatico': formato1_cols if formato_detectado == 'FORMATO1_AUTO' else {}
        }
        
    except Exception as e:
        logger.error(f"Error detectando formato: {e}")
        return {
            'formato': 'ERROR',
            'error': str(e),
            'columnas_detectadas': [],
            'total_filas': 0,
            'muestra_datos': []
        }

def validate_and_process_file(uploaded_file, db, uid, password, models, column_mapping=None):
    """Validación robusta de archivos CSV con manejo de errores y mapeo de columnas"""
    validation_results = {
        'is_valid': False,
        'format_detected': None,
        'total_items': 0,
        'errors': [],
        'data_by_location': {},
        'need_mapping': False,
        'columns_detected': []
    }
    
    try:
        content_bytes = uploaded_file.read()
        uploaded_file.seek(0)
        
        if not content_bytes:
            validation_results['errors'].append({'message': 'Archivo vacío'})
            return validation_results
            
        # Detectar encoding
        try:
            content = content_bytes.decode('utf-8')
        except UnicodeDecodeError:
            try:
                content = content_bytes.decode('latin-1')
            except UnicodeDecodeError:
                content = content_bytes.decode('cp1252', errors='ignore')
        
        # Detectar formato y columnas
        format_info = detect_file_format_and_columns(content)
        
        if format_info['formato'] == 'ERROR':
            validation_results['errors'].append({'message': format_info['error']})
            return validation_results
        
        validation_results['format_detected'] = format_info['formato']
        validation_results['columns_detected'] = format_info['columnas_detectadas']
        
        # Si es formato desconocido y no hay mapeo, solicitar mapeo
        if format_info['formato'] == 'FORMATO_DESCONOCIDO' and not column_mapping:
            validation_results['need_mapping'] = True
            validation_results['columns_detected'] = format_info['columnas_detectadas']
            validation_results['sample_data'] = format_info['muestra_datos']
            return validation_results
        
        # Procesar CSV
        df = pd.read_csv(io.StringIO(content), sep=format_info['separador'], dtype=str)
        df.columns = df.columns.str.replace('\ufeff', '', regex=False).str.strip().str.upper()
        
        validation_results['total_items'] = len(df)
        
        # Aplicar mapeo de columnas
        if column_mapping:
            # Mapeo manual proporcionado - crear mapeo invertido
            try:
                # El mapeo viene como {target_column: source_column}
                # Pero necesitamos {source_column: target_column} para rename
                inverted_mapping = {v: k for k, v in column_mapping.items()}
                df = df.rename(columns=inverted_mapping)
                validation_results['format_detected'] = 'FORMATO_MAPEADO'
            except Exception as e:
                validation_results['errors'].append({'message': f'Error aplicando mapeo: {str(e)}'})
                return validation_results
        elif format_info['formato'] == 'FORMATO1_AUTO':
            # Mapeo automático
            df = df.rename(columns={v: k for k, v in format_info['mapeo_automatico'].items()})
            validation_results['format_detected'] = 'FORMATO1_AUTO'
        
        # Validar que tenemos las columnas necesarias
        columnas_requeridas = ['COD_BARRA', 'CANTIDAD', 'TIENDA']
        for col in columnas_requeridas:
            if col not in df.columns:
                validation_results['errors'].append({
                    'message': f'Columna requerida no encontrada: {col}'
                })
                return validation_results
        
        # Procesar por ubicación
        for location, items in df.groupby('TIENDA'):
            location = str(location).strip().upper()
            destino = alias_map.get(location, location)
            
            location_data = {
                'valid_items': [],
                'invalid_items': [],
                'total_items': len(items),
                'location_valid': destino in location_map,
                'original_name': location
            }
            
            if not location_data['location_valid']:
                location_data['error'] = f"Ubicación no válida: {location}"
                validation_results['errors'].append({'message': location_data['error']})
            else:
                for idx, row in items.iterrows():
                    item_validation = {
                        'row_index': idx + 2,
                        'is_valid': True,
                        'errors': []
                    }
                    
                    try:
                        codigo = str(row['COD_BARRA']).strip().replace(" ", "").replace("-", "")
                        cantidad = float(row['CANTIDAD'])
                        
                        if cantidad <= 0:
                            raise ValueError(f"❌ Fila {idx + 2}: La cantidad debe ser mayor que 0 (actual: {cantidad})")
                        
                        productos = models.execute_kw(db, uid, password,
                            'product.product', 'search_read',
                            [[['barcode', '=', codigo]]],
                            {'fields': ['id', 'name', 'uom_id'], 'limit': 1})
                        
                        logger.info(f"🔧 DEBUGGING: Código {codigo} -> {len(productos)} productos encontrados")
                        
                        if not productos:
                            referencia = str(row.get('REFERENCIA_INTERNA', '')).strip()
                            if referencia:
                                productos = models.execute_kw(db, uid, password,
                                    'product.product', 'search_read',
                                    [[['default_code', '=', referencia]]],
                                    {'fields': ['id', 'name', 'uom_id'], 'limit': 1})
                        
                        if not productos:
                            item_validation['is_valid'] = False
                            item_validation['barcode'] = codigo
                            item_validation['quantity'] = cantidad
                            item_validation['line_number'] = idx + 2
                            error_msg = f"❌ Fila {idx + 2}: Código de barras '{codigo}' no encontrado en el sistema"
                            if referencia:
                                error_msg += f" (También se buscó por referencia interna '{referencia}')"
                            
                            # Información adicional para edición
                            item_validation['original_barcode'] = codigo
                            item_validation['suggested_action'] = "editar_codigo"
                            item_validation['row_data'] = {
                                'row_index': idx + 2,
                                'codigo_original': codigo,
                                'cantidad': cantidad,
                                'referencia': referencia,
                                'tienda': location,
                                'producto_busqueda': ''  # Para almacenar producto sugerido
                            }
                            item_validation['errors'].append({
                                'message': error_msg,
                                'type': 'code_not_found'
                            })
                            location_data['invalid_items'].append(item_validation)
                            
                            # Buscar productos similares para sugerencias
                            try:
                                # Buscar por código parcial
                                productos_similares = models.execute_kw(db, uid, password,
                                    'product.product', 'search_read',
                                    [[['barcode', 'ilike', codigo[:6]]]],
                                    {'fields': ['id', 'name', 'barcode'], 'limit': 3})
                                
                                if productos_similares:
                                    item_validation['suggested_products'] = productos_similares
                            except:
                                pass
                        else:
                            item_validation['product_data'] = productos[0]
                            item_validation['quantity'] = cantidad
                            location_data['valid_items'].append(item_validation)
                            
                    except Exception as e:
                        item_validation['is_valid'] = False
                        error_msg = f"❌ Fila {idx + 2}: Error procesando registro - {str(e)}"
                        
                        # Información adicional para debugging
                        try:
                            item_validation['row_data'] = {
                                'codigo_original': str(row.get('COD_BARRA', '')).strip(),
                                'cantidad_original': str(row.get('CANTIDAD', '')),
                                'referencia': str(row.get('REFERENCIA_INTERNA', '')).strip(),
                                'tienda': location
                            }
                        except:
                            item_validation['row_data'] = {'error': 'No se pudo extraer datos de la fila'}
                        
                        item_validation['errors'].append(error_msg)
                        location_data['invalid_items'].append(item_validation)
            
            validation_results['data_by_location'][destino] = location_data
        
        # Si llegamos aquí sin errores, significa que se procesó correctamente
        validation_results['is_valid'] = any(
            data['valid_items'] for data in validation_results['data_by_location'].values()
        )
            
    except Exception as e:
        logger.error(f"Error validando archivo: {e}")
        validation_results['errors'].append({'message': f'Error procesando archivo: {str(e)}'})
    
    return validation_results

def create_transfers(validation_results, db, uid, password, models, current_user="usuario_desconocido"):
    transfer_results = {
        'success': False,
        'transfers_created': [],
        'errors': []
    }
    
    try:
        for destino, location_data in validation_results.get('data_by_location', {}).items():
            if not location_data.get('valid_items'):
                continue
            
            picking_id = models.execute_kw(db, uid, password, 'stock.picking', 'create', [{
                'picking_type_id': picking_type_map[destino],
                'location_id': location_map["BODEGA"],
                'location_dest_id': location_map[destino],
                'origin': f"Auto-importación {location_data['original_name']} - Usuario: {current_user} - {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            }])
            
            transfer_info = {
                'picking_id': picking_id,
                'location': destino,
                'original_name': location_data['original_name'],
                'items_processed': 0,
                'items_failed': 0
            }
            
            for item in location_data['valid_items']:
                try:
                    models.execute_kw(db, uid, password, 'stock.move', 'create', [{
                        'name': item['product_data']['name'],
                        'product_id': item['product_data']['id'],
                        'product_uom_qty': item['quantity'],
                        'product_uom': item['product_data']['uom_id'][0],
                        'picking_id': picking_id,
                        'location_id': location_map["BODEGA"],
                        'location_dest_id': location_map[destino],
                    }])
                    transfer_info['items_processed'] += 1
                except Exception as e:
                    transfer_info['items_failed'] += 1
                    transfer_results['errors'].append({
                        'picking_id': picking_id,
                        'product_id': item['product_data']['id'],
                        'error': str(e)
                    })
            
            transfer_results['transfers_created'].append(transfer_info)
        
        transfer_results['success'] = len(transfer_results['transfers_created']) > 0
        
    except Exception as e:
        logger.error(f"Error creando transferencias: {e}")
        transfer_results['errors'].append({'message': str(e)})
    
    return transfer_results

def ensure_config_exists():
    try:
        if not os.path.exists(CONFIG_FILE):
            default_config = {
                "meses_inventario": {"general": 1.0, "categorias": {}},
                "minimos_alimentos": {"regular": 1, "chica": 1},
                "minimos_accesorios": {
                    "regular": {"default": 3, "correa": 2, "collar": 2, "juguete": 1},
                    "chica": {"default": 2, "correa": 1, "collar": 1, "juguete": 1}
                },
                "minimos_medicamentos": {"regular": 1, "chica": 1},
                "minimos_para_pedir": {}
            }
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(default_config, f, indent=2, ensure_ascii=False)
            logger.info("Configuración por defecto creada")
    except Exception as e:
        logger.error(f"Error creando configuración: {e}")

@app.before_request
def before_request():
    if request.endpoint and request.endpoint != 'static':
        ip = request.headers.get('X-Forwarded-For', request.remote_addr)
        logger.info(f"Request: {request.method} {request.path} from {ip}")

@app.after_request
def after_request(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    return response

@app.route('/')
def home():
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        try:
            data = request.get_json() if request.is_json else request.form
            username = data.get('username', '').strip()
            password = data.get('password', '').strip()
            
            user_password = get_user_password(username)
            if user_password and user_password == password:
                session['user'] = username
                session.permanent = True
                log_user_action("LOGIN_SUCCESS", f"Usuario: {username}")
                
                if request.is_json:
                    return jsonify({"status": "ok", "user": username})
                return redirect(url_for('index'))
            else:
                log_user_action("LOGIN_FAILED", f"Usuario: {username}")
                error_msg = "Credenciales incorrectas"
                
                if request.is_json:
                    return jsonify({"status": "error", "message": error_msg}), 401
                return render_template('login.html', error=error_msg)
                
        except Exception as e:
            logger.error(f"Error en login: {e}")
            error_msg = "Error interno del servidor"
            
            if request.is_json:
                return jsonify({"status": "error", "message": error_msg}), 500
            return render_template('login.html', error=error_msg)
    
    return render_template('login.html')

@app.route('/logout', methods=['POST', 'GET'])
def logout():
    user = session.get('user', 'unknown')
    session.clear()
    log_user_action("LOGOUT", f"Usuario: {user}")
    
    if request.is_json:
        return jsonify({"status": "ok", "message": "Logout exitoso"})
    return redirect(url_for('login'))

@app.route('/index')
@login_required
def index():
    try:
        ensure_config_exists()
        
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        current_user = session.get('user')
        user_is_admin = is_admin(current_user)
            
        log_user_action("ACCESS_INDEX")
        return render_template('index.html', ajustes=config, current_user=current_user, user_is_admin=user_is_admin)
        
    except Exception as e:
        logger.error(f"Error en index: {e}")
        return render_template('index.html', ajustes={}, current_user=session.get('user'), user_is_admin=False)

@app.route('/ajustes')
@login_required
def ajustes():
    try:
        ensure_config_exists()
        
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        current_user = session.get('user')
        user_is_admin = is_admin(current_user)
            
        log_user_action("ACCESS_AJUSTES")
        return render_template('ajustes_mejorado.html', ajustes=config, current_user=current_user, user_is_admin=user_is_admin)
        
    except Exception as e:
        logger.error(f"Error en ajustes: {e}")
        return render_template('ajustes_mejorado.html', ajustes={}, current_user=session.get('user'), user_is_admin=False)

@app.route('/guardar_ajustes', methods=['POST'])
@login_required
def guardar_ajustes():
    try:
        data = request.get_json() if request.is_json else request.form
        
        config = {
            "meses_inventario": {"general": 1.0, "categorias": {}},
            "minimos_alimentos": {},
            "minimos_accesorios": {},
            "minimos_medicamentos": {},
            "minimos_para_pedir": {},
            "configuracion_tiendas": {
                "rutas": {
                    "R1": ["brisas del golf", "brisas norte", "villa zaita", "condado del rey"],
                    "R2": ["albrook fields", "bella vista", "plaza emporio", "ocean mall", "santa maria"],
                    "R3": ["calle 50", "coco del mar", "versalles", "costa verde"]
                },
                "tiendas": {},
                "clinica_settings": {
                    "factor_clinica": 1.5,
                    "stock_adicional_clinica": 5
                }
            },
            "opciones_productos_grandes": {"excluir_de_tiendas_chicas": True},
            "reglas_stock_cero": {
                "aplicar_minimo_sin_ventas": True,
                "considerar_ventas_minimas": True,
                "umbral_ventas_minimas": 1
            }
        }
        
        for key, val in data.items():
            if not str(val).strip():
                continue
                
            try:
                if key == 'meses_inventario_general':
                    config['meses_inventario']['general'] = float(val)
                elif key.startswith('meses_inventario_categorias['):
                    nombre = key[len('meses_inventario_categorias['):-1]
                    config['meses_inventario']['categorias'][nombre] = float(val)
                elif key.startswith('minimos_alimentos_'):
                    config['minimos_alimentos'][key.replace('minimos_alimentos_', '')] = int(val)
                elif key.startswith('minimos_medicamentos_'):
                    config['minimos_medicamentos'][key.replace('minimos_medicamentos_', '')] = int(val)
                elif key.startswith('minimos_accesorios_'):
                    tipo, nombre = key.replace('minimos_accesorios_', '').split('_', 1)
                    config['minimos_accesorios'].setdefault(tipo, {})[nombre.replace('_', ' ')] = int(val)
                elif key.startswith('minimos_para_pedir_'):
                    tipo, nombre = key.replace('minimos_para_pedir_', '').split('_', 1)
                    config['minimos_para_pedir'].setdefault(tipo, {})[nombre.replace('_', ' ')] = int(val)
                
                # CONFIGURACIÓN DINÁMICA DE TIENDAS
                elif key.endswith('_tamano'):
                    # Extraer nombre de tienda del campo (formato: {tienda_name}_tamano)
                    tienda_field_name = key[:-7]  # Remover '_tamano'
                    tienda_nombre = tienda_field_name.replace('_', ' ')
                    
                    # Verificar si esta tienda existe en la configuración
                    tiendas_existentes = get_all_stores_from_routes(config)
                    if tienda_nombre in tiendas_existentes:
                        config['configuracion_tiendas']['tiendas'].setdefault(tienda_nombre, {})['tamano'] = str(val)
                        
                elif key.endswith('_clinica'):
                    # Extraer nombre de tienda del campo (formato: {tienda_name}_clinica)
                    tienda_field_name = key[:-8]  # Remover '_clinica'
                    tienda_nombre = tienda_field_name.replace('_', ' ')
                    
                    # Verificar si esta tienda existe en la configuración
                    tiendas_existentes = get_all_stores_from_routes(config)
                    if tienda_nombre in tiendas_existentes:
                        config['configuracion_tiendas']['tiendas'].setdefault(tienda_nombre, {})['clinica'] = (val == 'true' or val == True or val == 'on')
                        
                # CONFIGURACIÓN GLOBAL DE CLÍNICAS
                elif key == 'factor_clinica':
                    config['configuracion_tiendas']['clinica_settings']['factor_clinica'] = float(val)
                elif key == 'stock_adicional_clinica':
                    config['configuracion_tiendas']['clinica_settings']['stock_adicional_clinica'] = int(val)
            except Exception as e:
                logger.error(f"Error procesando {key}={val}: {e}")
        
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        
        log_user_action("SAVE_CONFIG", "Configuración guardada")
        
        if request.is_json:
            return jsonify({"status": "ok", "message": "Guardado"})
        return 'Guardado', 200
        
    except Exception as e:
        logger.error(f"Error guardando configuración: {e}")
        
        if request.is_json:
            return jsonify({"status": "error", "message": str(e)}), 400
        return str(e), 400

@app.route('/resetear_ajustes', methods=['POST'])
@login_required
def resetear_ajustes():
    try:
        if os.path.exists(CONFIG_DEFAULT):
            with open(CONFIG_DEFAULT, 'r', encoding='utf-8') as fsrc:
                with open(CONFIG_FILE, 'w', encoding='utf-8') as fdst:
                    fdst.write(fsrc.read())
        else:
            default_config = {
                "meses_inventario": {"general": 1.0, "categorias": {}},
                "minimos_alimentos": {},
                "minimos_accesorios": {},
                "minimos_medicamentos": {},
                "minimos_para_pedir": {}
            }
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(default_config, f, indent=2, ensure_ascii=False)
        
        log_user_action("RESET_CONFIG", "Configuración reseteada")
        
        if request.is_json:
            return jsonify({"status": "ok", "message": "Reseteado"})
        return 'Reset ok', 200
        
    except Exception as e:
        logger.error(f"Error reseteando configuración: {e}")
        
        if request.is_json:
            return jsonify({"status": "error", "message": str(e)}), 400
        return str(e), 400

@app.route('/rutas_gestion')
@login_required
def rutas_gestion():
    """Página de gestión de rutas con drag-and-drop"""
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        current_user = session.get('user')
        user_is_admin = is_admin(current_user)
        
        log_user_action("ACCESS_RUTAS_GESTION")
        return render_template('ajustes_drag_drop.html', 
                             ajustes=config, 
                             current_user=current_user, 
                             user_is_admin=user_is_admin)
        
    except Exception as e:
        logger.error(f"Error en rutas_gestion: {e}")
        return render_template('ajustes_drag_drop.html', 
                             ajustes={}, 
                             current_user=session.get('user'), 
                             user_is_admin=False)

@app.route('/obtener_rutas', methods=['GET'])
@login_required
def obtener_rutas():
    """Endpoint para obtener la configuración actual de rutas y tiendas"""
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        response_data = {
            "rutas": config.get('configuracion_tiendas', {}).get('rutas', {}),
            "tiendas": config.get('configuracion_tiendas', {}).get('tiendas', {}),
            "clinica_settings": config.get('configuracion_tiendas', {}).get('clinica_settings', {})
        }
        
        log_user_action("GET_RUTAS_CONFIG")
        return jsonify({"status": "ok", "data": response_data})
        
    except Exception as e:
        logger.error(f"Error obteniendo rutas: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/guardar_rutas', methods=['POST'])
@login_required
def guardar_rutas():
    """Endpoint para guardar la nueva configuración de rutas y tiendas"""
    try:
        data = request.get_json()
        
        if not data:
            return jsonify({"status": "error", "message": "No se recibieron datos"}), 400
        
        # Cargar configuración actual
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        # Validar que se recibieron las rutas
        if 'rutas' not in data:
            return jsonify({"status": "error", "message": "Faltan datos de rutas"}), 400
        
        # Validar que no hay rutas vacías (excepto si se están reorganizando)
        all_stores = set()
        for route_id, stores in data['rutas'].items():
            if not isinstance(stores, list):
                return jsonify({"status": "error", "message": f"Ruta {route_id} debe ser una lista"}), 400
            all_stores.update(stores)
        
        # Validar que todas las tiendas configuradas están asignadas a alguna ruta
        configured_stores = set(config.get('configuracion_tiendas', {}).get('tiendas', {}).keys())
        missing_stores = configured_stores - all_stores
        if missing_stores:
            logger.warning(f"Tiendas sin asignar a rutas: {missing_stores}")
        
        # Actualizar configuración
        if 'configuracion_tiendas' not in config:
            config['configuracion_tiendas'] = {}
        
        config['configuracion_tiendas']['rutas'] = data['rutas']
        
        # Actualizar configuración de tiendas si se proporciona
        if 'tiendas' in data:
            config['configuracion_tiendas']['tiendas'].update(data['tiendas'])
        
        # Guardar configuración
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        
        log_user_action("SAVE_RUTAS_CONFIG", f"Rutas: {list(data['rutas'].keys())}")
        
        return jsonify({
            "status": "ok", 
            "message": "Configuración de rutas guardada correctamente",
            "missing_stores": list(missing_stores) if missing_stores else []
        })
        
    except Exception as e:
        logger.error(f"Error guardando rutas: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/crear_ruta', methods=['POST'])
@login_required
def crear_ruta():
    """Endpoint para crear una nueva ruta"""
    try:
        data = request.get_json()
        
        if not data or 'nombre' not in data:
            return jsonify({"status": "error", "message": "Falta el nombre de la ruta"}), 400
        
        nombre_ruta = data['nombre'].strip()
        
        if not nombre_ruta:
            return jsonify({"status": "error", "message": "El nombre de la ruta no puede estar vacío"}), 400
        
        # Cargar configuración actual
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        # Verificar que la ruta no existe
        rutas_actuales = config.get('configuracion_tiendas', {}).get('rutas', {})
        if nombre_ruta in rutas_actuales:
            return jsonify({"status": "error", "message": f"Ya existe una ruta con el nombre '{nombre_ruta}'"}), 400
        
        # Crear nueva ruta vacía
        if 'configuracion_tiendas' not in config:
            config['configuracion_tiendas'] = {}
        if 'rutas' not in config['configuracion_tiendas']:
            config['configuracion_tiendas']['rutas'] = {}
        
        config['configuracion_tiendas']['rutas'][nombre_ruta] = []
        
        # Guardar configuración
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        
        log_user_action("CREATE_RUTA", f"Nueva ruta: {nombre_ruta}")
        
        return jsonify({
            "status": "ok", 
            "message": f"Ruta '{nombre_ruta}' creada correctamente",
            "ruta": nombre_ruta
        })
        
    except Exception as e:
        logger.error(f"Error creando ruta: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/eliminar_ruta', methods=['POST'])
@login_required
def eliminar_ruta():
    """Endpoint para eliminar una ruta"""
    try:
        data = request.get_json()
        
        if not data or 'nombre' not in data:
            return jsonify({"status": "error", "message": "Falta el nombre de la ruta"}), 400
        
        nombre_ruta = data['nombre'].strip()
        ruta_destino = data.get('ruta_destino', 'R1')  # Ruta por defecto para mover tiendas
        
        # Cargar configuración actual
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        rutas_actuales = config.get('configuracion_tiendas', {}).get('rutas', {})
        
        if nombre_ruta not in rutas_actuales:
            return jsonify({"status": "error", "message": f"No existe la ruta '{nombre_ruta}'"}), 400
        
        if len(rutas_actuales) <= 2:
            return jsonify({"status": "error", "message": "Debe haber al menos 2 rutas configuradas"}), 400
        
        # Mover tiendas de la ruta a eliminar a la ruta destino
        tiendas_a_mover = rutas_actuales[nombre_ruta]
        if tiendas_a_mover and ruta_destino in rutas_actuales:
            config['configuracion_tiendas']['rutas'][ruta_destino].extend(tiendas_a_mover)
        
        # Eliminar la ruta
        del config['configuracion_tiendas']['rutas'][nombre_ruta]
        
        # Guardar configuración
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        
        log_user_action("DELETE_RUTA", f"Ruta eliminada: {nombre_ruta}, tiendas movidas a: {ruta_destino}")
        
        return jsonify({
            "status": "ok", 
            "message": f"Ruta '{nombre_ruta}' eliminada correctamente",
            "tiendas_movidas": len(tiendas_a_mover),
            "ruta_destino": ruta_destino
        })
        
    except Exception as e:
        logger.error(f"Error eliminando ruta: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/validar_rutas', methods=['GET'])
@login_required  
def validar_rutas():
    """Endpoint para validar la consistencia de la configuración de rutas"""
    try:
        with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        rutas = config.get('configuracion_tiendas', {}).get('rutas', {})
        tiendas_config = config.get('configuracion_tiendas', {}).get('tiendas', {})
        
        # Obtener todas las tiendas asignadas a rutas
        tiendas_en_rutas = set()
        for stores in rutas.values():
            tiendas_en_rutas.update(stores)
        
        # Obtener tiendas configuradas
        tiendas_configuradas = set(tiendas_config.keys())
        
        # Encontrar inconsistencias
        tiendas_sin_ruta = tiendas_configuradas - tiendas_en_rutas
        tiendas_sin_config = tiendas_en_rutas - tiendas_configuradas
        
        # Verificar duplicados en rutas
        duplicados = []
        all_stores_list = []
        for route_id, stores in rutas.items():
            for store in stores:
                if store in all_stores_list:
                    duplicados.append(store)
                all_stores_list.append(store)
        
        validation_result = {
            "status": "ok",
            "is_valid": len(tiendas_sin_ruta) == 0 and len(tiendas_sin_config) == 0 and len(duplicados) == 0,
            "tiendas_sin_ruta": list(tiendas_sin_ruta),
            "tiendas_sin_config": list(tiendas_sin_config),
            "duplicados": list(set(duplicados)),
            "total_rutas": len(rutas),
            "total_tiendas": len(tiendas_en_rutas)
        }
        
        log_user_action("VALIDATE_RUTAS", f"Válido: {validation_result['is_valid']}")
        
        return jsonify(validation_result)
        
    except Exception as e:
        logger.error(f"Error validando rutas: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/verificar_datos_reposicion', methods=['GET'])
@login_required
def verificar_datos_reposicion():
    """Endpoint para verificar la antigüedad de los datos de reposición"""
    try:
        # Importar aquí para evitar importación circular
        from generar import verificar_antiguedad_datos_reposicion, OdooConnection
        
        # Conectar a Odoo
        odoo = OdooConnection()
        
        # Verificar antigüedad de datos
        resultado = verificar_antiguedad_datos_reposicion(odoo)
        
        log_user_action("CHECK_REPOSITION_DATA_AGE", f"Antiguos: {resultado['es_antiguo']}")
        
        return jsonify(resultado)
        
    except Exception as e:
        logger.error(f"Error verificando datos de reposición: {e}")
        return jsonify({
            'es_antiguo': True,
            'mensaje': f'Error verificando datos: {str(e)}',
            'fecha_creacion': None,
            'dias_antiguedad': None
        }), 500

@app.route('/generar', methods=['POST'])
@login_required
def generar():
    try:
        user = session['user']
        
        # Verificar si se forzó la generación (bypass de alerta)
        force_generate = request.json.get('force_generate', False) if request.is_json else False
        
        # Si no se forzó, verificar antigüedad de datos
        if not force_generate:
            try:
                from generar import verificar_antiguedad_datos_reposicion, OdooConnection
                odoo = OdooConnection()
                resultado_verificacion = verificar_antiguedad_datos_reposicion(odoo)
                
                if resultado_verificacion['es_antiguo']:
                    # Retornar información de alerta para que el frontend maneje
                    return jsonify({
                        'status': 'warning',
                        'tipo': 'datos_antiguos',
                        'mensaje': resultado_verificacion['mensaje'],
                        'instrucciones': resultado_verificacion.get('instrucciones', ''),
                        'dias_antiguedad': resultado_verificacion['dias_antiguedad'],
                        'fecha_creacion': resultado_verificacion['fecha_creacion']
                    }), 200
                    
            except Exception as e:
                logger.warning(f"Error verificando antigüedad de datos, continuando: {e}")
        
        log_user_action("START_GENERATE_ORDERS", f"Forzado: {force_generate}")
        start_time = datetime.now()
        logger.info(f"Hora de inicio (servidor): {start_time.isoformat()}")
        
        try:
            resultado = subprocess.run(
                [sys.executable, 'generar.py'],
                capture_output=True,
                text=True,
                timeout=300,
                cwd=os.getcwd(),
                encoding='utf-8',
                errors='replace'
            )
        except subprocess.TimeoutExpired:
            log_user_action("GENERATE_ORDERS_ERROR", "Timeout ejecutando generar.py")
            return abort(500, description="Timeout al ejecutar generar.py (>5 minutos)")
        except Exception as e:
            log_user_action("GENERATE_ORDERS_ERROR", f"Error subprocess: {str(e)}")
            return abort(500, description=f"Error ejecutando generar.py: {str(e)}")
        
        if resultado.returncode != 0:
            error_msg = resultado.stderr or "Error desconocido en generar.py"
            log_user_action("GENERATE_ORDERS_ERROR", error_msg)
            return abort(500, description=error_msg)
        
        time.sleep(3)
        
        archivos = []
        sufijos = []
        patron = re.compile(r'_(\d{8}_\d{6})')
        
        logger.info(f"Buscando archivos en: {PEDIDOS_DIR}")
        logger.info(f"Directorio de trabajo actual: {os.getcwd()}")
        logger.info(f"Ruta absoluta de PEDIDOS_DIR: {os.path.abspath(PEDIDOS_DIR)}")
        
        if not os.path.exists(PEDIDOS_DIR):
            return abort(500, description=f"Directorio {PEDIDOS_DIR} no existe")
        
        for root, dirs, files in os.walk(PEDIDOS_DIR):
            for file in files:
                filepath = os.path.join(root, file)
                if not os.path.isfile(filepath):
                    continue
                    
                match = patron.search(file)
                if match:
                    sufijos.append(match.group(1))
                    logger.info(f"Archivo con fecha encontrado: {file} | Sufijo: {match.group(1)}")
                
                archivos.append((filepath, file))
        
        if not sufijos:
            log_user_action("GENERATE_ORDERS_ERROR", "No se encontraron archivos con sufijo de fecha")
            return abort(500, description="No se encontraron archivos con sufijo de fecha en el nombre")
        
        sufijo_mas_reciente = max(sufijos)
        logger.info(f"Sufijo de fecha más reciente detectado: {sufijo_mas_reciente}")
        
        archivos_a_zip = []
        for filepath, filename in archivos:
            if sufijo_mas_reciente in filename:
                arcname = os.path.relpath(filepath, PEDIDOS_DIR)
                archivos_a_zip.append((filepath, arcname))
                logger.info(f"Incluyendo en ZIP: {filename}")
        
        if not archivos_a_zip:
            log_user_action("GENERATE_ORDERS_ERROR", "No se encontraron archivos para el ZIP con el sufijo más reciente")
            return abort(500, description="No se encontraron archivos para el ZIP con el sufijo más reciente")
        
        zip_name = f"pedido_{sufijo_mas_reciente}.zip"
        zip_path = os.path.join(ZIPS_DIR, zip_name)
        
        try:
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zipf:
                for filepath, arcname in archivos_a_zip:
                    zipf.write(filepath, arcname)
        except Exception as e:
            logger.error(f"Error creando ZIP: {e}")
            return abort(500, description=f"Error creando ZIP: {str(e)}")
        
        zip_size = os.path.getsize(zip_path)
        if zip_size < 100:
            os.remove(zip_path)
            return abort(500, description="ZIP generado vacío")
        
        try:
            with zipfile.ZipFile(zip_path, 'r') as zipf:
                bad_file = zipf.testzip()
                if bad_file:
                    os.remove(zip_path)
                    return abort(500, description=f"ZIP corrupto: {bad_file}")
        except Exception as e:
            logger.error(f"Error validando ZIP: {e}")
            os.remove(zip_path)
            return abort(500, description=f"Error validando ZIP: {str(e)}")
        
        try:
            historial = []
            if os.path.exists(HISTORIAL_FILE):
                with open(HISTORIAL_FILE, 'r', encoding='utf-8') as f:
                    historial = json.load(f)
            
            historial.insert(0, {
                "usuario": user,
                "nombre": zip_name,
                "fecha": start_time.strftime('%Y-%m-%d %H:%M:%S'),
                "tamaño_kb": round(zip_size / 1024, 2),
                "archivos_incluidos": len(archivos_a_zip),
                "sufijo_fecha": sufijo_mas_reciente
            })
            
            historial = historial[:10]
            
            with open(HISTORIAL_FILE, 'w', encoding='utf-8') as f:
                json.dump(historial, f, indent=2, ensure_ascii=False)
                
        except Exception as e:
            logger.error(f"Error actualizando historial: {e}")
        
        log_user_action("GENERATE_ORDERS_SUCCESS", f"ZIP: {zip_name}, Archivos: {len(archivos_a_zip)}, Sufijo: {sufijo_mas_reciente}")
        
        return send_file(
            zip_path,
            as_attachment=True,
            download_name=zip_name,
            mimetype='application/zip'
        )
        
    except Exception as e:
        logger.error(f"Error en generar: {e}")
        traceback.print_exc()
        log_user_action("GENERATE_ORDERS_ERROR", str(e))
        return abort(500, description=str(e))

@app.route('/historial')
@login_required
def historial():
    try:
        if not os.path.exists(HISTORIAL_FILE):
            return jsonify([])
        
        with open(HISTORIAL_FILE, 'r', encoding='utf-8') as f:
            historial = json.load(f)
        
        for item in historial:
            if isinstance(item, dict) and 'nombre' in item:
                item['url_descarga'] = url_for('descargar_zip', nombre=item['nombre'])
        
        log_user_action("ACCESS_HISTORIAL")
        return jsonify(historial)
        
    except Exception as e:
        logger.error(f"Error obteniendo historial: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/descargar_zip/<nombre>')
@login_required
def descargar_zip(nombre):
    try:
        if not nombre.endswith('.zip') or '/' in nombre or '\\' in nombre or '..' in nombre:
            log_user_action("DOWNLOAD_ERROR", f"Nombre inválido: {nombre}")
            return abort(400, description="Nombre de archivo inválido")
        
        path = os.path.join(ZIPS_DIR, nombre)
        
        if not os.path.isfile(path):
            log_user_action("DOWNLOAD_ERROR", f"Archivo no encontrado: {nombre}")
            return abort(404, description="Archivo no encontrado")
        
        log_user_action("DOWNLOAD_ZIP", f"Archivo: {nombre}")
        
        return send_file(
            path,
            as_attachment=True,
            download_name=nombre,
            mimetype='application/zip'
        )
        
    except Exception as e:
        logger.error(f"Error descargando {nombre}: {e}")
        return abort(500, description=f"Error al descargar: {str(e)}")

@app.route('/usuarios')
@login_required
def usuarios():
    """Página de gestión de usuarios - solo para administradores"""
    try:
        current_user = session.get('user')
        if not is_admin(current_user):
            logger.warning(f"Acceso denegado a /usuarios para usuario {current_user}")
            return redirect(url_for('index'))
        
        users_data = load_users()
        log_user_action("ACCESS_USUARIOS")
        return render_template('usuarios.html', users=users_data, current_user=current_user)
        
    except Exception as e:
        logger.error(f"Error en usuarios: {e}")
        return redirect(url_for('index'))

@app.route('/api/usuarios', methods=['GET'])
@login_required
def api_get_usuarios():
    """API para obtener lista de usuarios"""
    try:
        current_user = session.get('user')
        if not is_admin(current_user):
            return jsonify({"error": "No autorizado"}), 403
        
        users_data = load_users()
        # No enviar contraseñas al frontend
        safe_users = {}
        for username, user_info in users_data.items():
            if isinstance(user_info, dict):
                safe_users[username] = {
                    'role': user_info.get('role', 'user'),
                    'created': user_info.get('created', 'N/A')
                }
            else:
                safe_users[username] = {'role': 'user', 'created': 'N/A'}
        
        return jsonify({"users": safe_users})
        
    except Exception as e:
        logger.error(f"Error en api_get_usuarios: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/usuarios', methods=['POST'])
@login_required
def api_add_usuario():
    """API para agregar nuevo usuario"""
    try:
        current_user = session.get('user')
        if not is_admin(current_user):
            return jsonify({"error": "No autorizado"}), 403
        
        data = request.get_json()
        username = data.get('username', '').strip()
        password = data.get('password', '').strip()
        role = data.get('role', 'user').strip()
        
        if not username or not password:
            return jsonify({"error": "Usuario y contraseña son requeridos"}), 400
        
        if len(password) < 4:
            return jsonify({"error": "La contraseña debe tener al menos 4 caracteres"}), 400
        
        if role not in ['user', 'admin']:
            role = 'user'
        
        users_data = load_users()
        
        if username in users_data:
            return jsonify({"error": "El usuario ya existe"}), 400
        
        users_data[username] = {
            'password': password,
            'role': role,
            'created': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'created_by': current_user
        }
        
        if save_users(users_data):
            log_user_action("ADD_USER", f"Usuario creado: {username} con rol {role}")
            return jsonify({"message": "Usuario creado correctamente"})
        else:
            return jsonify({"error": "Error guardando usuario"}), 500
        
    except Exception as e:
        logger.error(f"Error en api_add_usuario: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/usuarios/<username>', methods=['DELETE'])
@login_required
def api_delete_usuario(username):
    """API para eliminar usuario"""
    try:
        current_user = session.get('user')
        if not is_admin(current_user):
            return jsonify({"error": "No autorizado"}), 403
        
        if username == current_user:
            return jsonify({"error": "No puedes eliminar tu propio usuario"}), 400
        
        if username in ['admin', 'tristan_bd']:
            return jsonify({"error": "No se puede eliminar este usuario del sistema"}), 400
        
        users_data = load_users()
        
        if username not in users_data:
            return jsonify({"error": "Usuario no encontrado"}), 404
        
        del users_data[username]
        
        if save_users(users_data):
            log_user_action("DELETE_USER", f"Usuario eliminado: {username}")
            return jsonify({"message": "Usuario eliminado correctamente"})
        else:
            return jsonify({"error": "Error eliminando usuario"}), 500
        
    except Exception as e:
        logger.error(f"Error en api_delete_usuario: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/usuarios/<username>/role', methods=['PUT'])
@login_required
def api_update_user_role(username):
    """API para cambiar rol de usuario"""
    try:
        current_user = session.get('user')
        if not is_admin(current_user):
            return jsonify({"error": "No autorizado"}), 403
        
        data = request.get_json()
        new_role = data.get('role', '').strip()
        
        if new_role not in ['user', 'admin']:
            return jsonify({"error": "Rol inválido"}), 400
        
        if username == current_user and new_role != 'admin':
            return jsonify({"error": "No puedes cambiar tu propio rol de administrador"}), 400
        
        users_data = load_users()
        
        if username not in users_data:
            return jsonify({"error": "Usuario no encontrado"}), 404
        
        # Actualizar rol
        if isinstance(users_data[username], dict):
            users_data[username]['role'] = new_role
        else:
            # Convertir formato antiguo
            users_data[username] = {
                'password': users_data[username],
                'role': new_role,
                'created': 'N/A'
            }
        
        if save_users(users_data):
            log_user_action("UPDATE_USER_ROLE", f"Usuario {username} rol cambiado a {new_role}")
            return jsonify({"message": "Rol actualizado correctamente"})
        else:
            return jsonify({"error": "Error actualizando rol"}), 500
        
    except Exception as e:
        logger.error(f"Error en api_update_user_role: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/search_products', methods=['POST'])
@login_required
def api_search_products():
    """API para buscar productos por código de barras o nombre"""
    try:
        data = request.get_json()
        search_term = data.get('search_term', '').strip()
        
        if not search_term:
            return jsonify({"products": []})
        
        # Conectar a Odoo
        db, uid, password, models = get_odoo_connection()
        
        # Buscar por código de barras
        productos = models.execute_kw(db, uid, password,
            'product.product', 'search_read',
            [[['barcode', 'ilike', search_term]]],
            {'fields': ['id', 'name', 'barcode'], 'limit': 10})
        
        # Si no hay resultados, buscar por nombre
        if not productos:
            productos = models.execute_kw(db, uid, password,
                'product.product', 'search_read',
                [[['name', 'ilike', search_term]]],
                {'fields': ['id', 'name', 'barcode'], 'limit': 10})
        
        return jsonify({"products": productos})
        
    except Exception as e:
        logger.error(f"Error buscando productos: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/fix_barcodes', methods=['POST'])
@login_required
def api_fix_barcodes():
    """API para procesar archivo con códigos de barras corregidos"""
    try:
        current_user = session.get('user', 'usuario_desconocido')
        data = request.get_json()
        corrections = data.get('corrections', {})
        original_file = data.get('original_file', '')
        
        if not corrections or not original_file:
            return jsonify({"error": "Datos insuficientes"}), 400
        
        # Buscar archivo original en el directorio
        file_path = os.path.join(TXT_DIR, original_file)
        if not os.path.exists(file_path):
            return jsonify({"error": "Archivo original no encontrado"}), 404
        
        # Leer y procesar archivo con correcciones
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # Aplicar correcciones
        lines = content.split('\n')
        corrected_lines = []
        
        for i, line in enumerate(lines):
            if line.strip():
                row_key = f"row_{i+2}"  # Las filas empiezan en 2 (considerando header)
                if row_key in corrections:
                    # Reemplazar código de barras en la línea
                    parts = line.split(';')  # Asumiendo separador ;
                    if len(parts) > 0:
                        parts[0] = corrections[row_key]['new_barcode']
                        line = ';'.join(parts)
                corrected_lines.append(line)
            else:
                corrected_lines.append(line)
        
        # Crear archivo temporal con correcciones
        corrected_content = '\n'.join(corrected_lines)
        temp_file = io.StringIO(corrected_content)
        
        # Procesar archivo corregido
        db, uid, password, models = get_odoo_connection()
        
        # Crear objeto file-like para la validación
        class TempFile:
            def __init__(self, content):
                self.content = content.encode('utf-8')
                self.filename = f"corregido_{original_file}"
            
            def read(self):
                return self.content
            
            def seek(self, pos):
                pass
        
        temp_file_obj = TempFile(corrected_content)
        validation_results = validate_and_process_file(temp_file_obj, db, uid, password, models)
        
        if validation_results['is_valid']:
            # Crear transferencias
            transfer_results = create_transfers(validation_results, db, uid, password, models, current_user)
            
            # Actualizar historial
            ahora = datetime.now()
            historial = []
            if os.path.exists(HISTORIAL_TXT_FILE):
                with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f:
                    historial = json.load(f)
            
            historial.insert(0, {
                "nombre": f"corregido_{original_file}",
                "usuario": session.get('user', 'desconocido'),
                "fecha": ahora.strftime('%Y-%m-%d %H:%M:%S'),
                "tamano_kb": round(len(corrected_content.encode('utf-8')) / 1024, 2),
                "lineas": len(corrected_lines),
                "error": False,
                "status": "Procesado con correcciones",
                "error_details": "",
                "transfers_created": len(transfer_results.get('transfers_created', [])),
                "corrections_applied": len(corrections)
            })
            
            historial = historial[:20]
            with open(HISTORIAL_TXT_FILE, 'w', encoding='utf-8') as f:
                json.dump(historial, f, indent=2, ensure_ascii=False)
            
            log_user_action("FIX_BARCODES_SUCCESS", f"Archivo: {original_file}, Correcciones: {len(corrections)}")
            
            return jsonify({
                "success": True,
                "message": f"Archivo procesado correctamente con {len(corrections)} correcciones",
                "transfers_created": len(transfer_results.get('transfers_created', []))
            })
        else:
            return jsonify({
                "success": False,
                "message": "El archivo corregido aún tiene errores",
                "errors": validation_results.get('errors', [])
            })
        
    except Exception as e:
        logger.error(f"Error corrigiendo códigos de barras: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/txt', methods=['GET', 'POST'])
@login_required  
def txt():
    try:
        historial = []
        if os.path.exists(HISTORIAL_TXT_FILE):
            with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f:
                historial = json.load(f)
        
        current_user = session.get('user')
        user_is_admin = is_admin(current_user)
        
        log_user_action("ACCESS_TXT")
        return render_template('panel_pedidos.html', historial_txt=historial, current_user=current_user, user_is_admin=user_is_admin)
        
    except Exception as e:
        logger.error(f"Error en txt: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/subir_txt', methods=['POST'])
@login_required
def subir_txt():
    """Ruta mejorada que maneja mapeo de columnas"""
    response_data = {
        'success': False,
        'message': '',
        'logs': [],
        'need_mapping': False,
        'columns_detected': [],
        'sample_data': []
    }
    
    try:
        current_user = session.get('user', 'usuario_desconocido')
        log_user_action("START_UPLOAD_TXT")
        
        # Conectar a Odoo
        try:
            db, uid, password, models = get_odoo_connection()
            response_data['logs'].append("✅ Conectado a Odoo correctamente.")
        except Exception as e:
            response_data['logs'].append(f"❌ Error de conexión a Odoo: {str(e)}")
            log_user_action("UPLOAD_TXT_ERROR", f"Conexión Odoo: {str(e)}")
            return jsonify(response_data), 500
        
        # Obtener archivos y mapeo
        files = request.files.getlist('archivos_txt')
        column_mapping_str = request.form.get('column_map', '')
        
        if not files or not any(f.filename for f in files):
            response_data['logs'].append("❌ No se recibieron archivos.")
            return jsonify(response_data), 400
        
        # Parsear mapeo de columnas si existe
        column_mapping = None
        if column_mapping_str:
            try:
                column_mapping = json.loads(column_mapping_str)
                response_data['logs'].append("✅ Mapeo de columnas aplicado.")
                logger.info(f"Mapeo de columnas recibido: {column_mapping}")
            except json.JSONDecodeError as e:
                response_data['logs'].append("⚠️ Error parseando mapeo de columnas, continuando sin mapeo.")
                logger.error(f"Error parseando mapeo: {e} - Contenido: {column_mapping_str}")
        else:
            logger.info("No se recibió mapeo de columnas")
        
        # Procesar cada archivo
        transfers_created = 0
        files_processed = 0
        
        for file in files:
            if not file.filename:
                continue
            
            response_data['logs'].append(f"📄 Procesando archivo: {file.filename}")
            files_processed += 1
            
            try:
                # Leer contenido
                content_bytes = file.read()
                file.seek(0)
                
                # Guardar archivo para historial
                ruta_guardado = os.path.join(TXT_DIR, file.filename)
                with open(ruta_guardado, 'wb') as f_hist:
                    f_hist.write(content_bytes)
                
                # Validar archivo con mapeo si existe
                logger.info(f"Validando archivo {file.filename} con mapeo: {'SI' if column_mapping else 'NO'}")
                validation_results = validate_and_process_file(file, db, uid, password, models, column_mapping)
                logger.info(f"Resultado de validación: is_valid={validation_results.get('is_valid')}, need_mapping={validation_results.get('need_mapping')}")
                
                # Si necesita mapeo manual, devolver información para el modal
                if validation_results.get('need_mapping'):
                    response_data['need_mapping'] = True
                    response_data['columns_detected'] = validation_results['columns_detected']
                    response_data['sample_data'] = validation_results.get('sample_data', [])
                    response_data['logs'].append("⚠️ Formato desconocido. Se requiere mapeo manual.")
                    
                    # Guardar en historial como error temporal
                    ahora = datetime.now()
                    historial = []
                    if os.path.exists(HISTORIAL_TXT_FILE):
                        with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f_hist:
                            historial = json.load(f_hist)
                    
                    historial.insert(0, {
                        "nombre": file.filename,
                        "usuario": session.get('user', 'desconocido'),
                        "fecha": ahora.strftime('%Y-%m-%d %H:%M:%S'),
                        "tamano_kb": round(len(content_bytes) / 1024, 2),
                        "lineas": content_bytes.decode('utf-8', errors='ignore').count('\n') + 1,
                        "error": True,
                        "status": "Pendiente mapeo"
                    })
                    
                    historial = historial[:20]
                    with open(HISTORIAL_TXT_FILE, 'w', encoding='utf-8') as f_hist:
                        json.dump(historial, f_hist, indent=2, ensure_ascii=False)
                    
                    return jsonify(response_data), 200
                
                # Procesar resultados de validación
                hubo_error = not validation_results.get('is_valid', False) or validation_results.get('errors')
                
                # Contar líneas
                try:
                    lineas = content_bytes.decode('utf-8', errors='ignore').count('\n') + 1
                except:
                    lineas = 0
                
                # Actualizar historial
                ahora = datetime.now()
                historial = []
                if os.path.exists(HISTORIAL_TXT_FILE):
                    with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f_hist:
                        historial = json.load(f_hist)
                
                status = "Procesado con éxito"
                error_details = ""
                if hubo_error:
                    status = "Error en validación"
                    # Recopilar detalles específicos de errores
                    error_messages = []
                    for error in validation_results.get('errors', []):
                        error_messages.append(error.get('message', 'Error desconocido'))
                    
                    # Agregar errores por ubicación
                    for destino, location_data in validation_results.get('data_by_location', {}).items():
                        if location_data.get('invalid_items'):
                            for invalid_item in location_data['invalid_items']:
                                for error in invalid_item.get('errors', []):
                                    if isinstance(error, dict):
                                        error_messages.append(error.get('message', 'Error desconocido'))
                                    else:
                                        error_messages.append(str(error))
                    
                    error_details = "; ".join(error_messages[:3])  # Primeros 3 errores
                    if len(error_messages) > 3:
                        error_details += f"; y {len(error_messages) - 3} errores más"
                
                historial.insert(0, {
                    "nombre": file.filename,
                    "usuario": session.get('user', 'desconocido'),
                    "fecha": ahora.strftime('%Y-%m-%d %H:%M:%S'),
                    "tamano_kb": round(len(content_bytes) / 1024, 2),
                    "lineas": lineas,
                    "error": hubo_error,
                    "status": status,
                    "error_details": error_details if hubo_error else "",
                    "transfers_created": len(transfer_results.get('transfers_created', [])) if 'transfer_results' in locals() else 0
                })
                
                historial = historial[:20]
                
                with open(HISTORIAL_TXT_FILE, 'w', encoding='utf-8') as f_hist:
                    json.dump(historial, f_hist, indent=2, ensure_ascii=False)
                
                # Mostrar resultados de validación
                if validation_results.get('format_detected'):
                    response_data['logs'].append(f"✅ Formato detectado: {validation_results['format_detected']}")
                    response_data['logs'].append(f"📊 Total registros: {validation_results.get('total_items', 0)}")
                
                if validation_results.get('errors'):
                    for error in validation_results['errors'][:5]:  # Mostrar solo los primeros 5 errores
                        response_data['logs'].append(f"❌ Error: {error['message']}")
                
                # Mostrar resumen por ubicación
                for destino, location_data in validation_results.get('data_by_location', {}).items():
                    response_data['logs'].append(f"📍 Ubicación: {location_data['original_name']}")
                    response_data['logs'].append(f"   Total: {location_data['total_items']}")
                    response_data['logs'].append(f"   Válidos: {len(location_data['valid_items'])}")
                    response_data['logs'].append(f"   Errores: {len(location_data['invalid_items'])}")
                
                # Crear transferencias si es válido
                if validation_results['is_valid']:
                    response_data['logs'].append("⏳ Creando transferencias en Odoo...")
                    logger.info(f"Archivo {file.filename}: Iniciando creación de transferencias")
                    
                    transfer_results = create_transfers(validation_results, db, uid, password, models, current_user)
                    logger.info(f"Archivo {file.filename}: Resultado transferencias = {transfer_results.get('success')}")
                    
                    if transfer_results['success']:
                        transfers_created += len(transfer_results['transfers_created'])
                        for transfer in transfer_results['transfers_created']:
                            response_data['logs'].append(f"✅ Transferencia {transfer['picking_id']} creada para {transfer['location']}")
                            response_data['logs'].append(f"   Productos procesados: {transfer['items_processed']}")
                            if transfer['items_failed'] > 0:
                                response_data['logs'].append(f"   Productos con error: {transfer['items_failed']}")
                    else:
                        response_data['logs'].append("❌ Error al crear transferencias:")
                        for error in transfer_results['errors'][:3]:  # Mostrar solo los primeros 3 errores
                            response_data['logs'].append(f"   {error.get('message', 'Error desconocido')}")
                else:
                    # Verificar si hay códigos inválidos que se pueden corregir
                    invalid_items_for_correction = []
                    for destino, location_data in validation_results.get('data_by_location', {}).items():
                        logger.info(f"🔧 DEBUGGING: Procesando ubicación {destino} con {len(location_data.get('invalid_items', []))} invalid_items")
                        for invalid_item in location_data.get('invalid_items', []):
                            error_types = [error.get('type') for error in invalid_item.get('errors', [])]
                            logger.info(f"🔧 DEBUGGING: Invalid item línea {invalid_item.get('line_number')}, código {invalid_item.get('barcode')}, tipos de error: {error_types}")
                            if 'code_not_found' in error_types:
                                invalid_items_for_correction.append({
                                    'line_number': invalid_item.get('line_number'),
                                    'barcode': invalid_item.get('barcode'),
                                    'quantity': invalid_item.get('quantity'),
                                    'location': destino,
                                    'location_original': location_data['original_name']
                                })
                    
                    if invalid_items_for_correction:
                        response_data['invalid_items'] = invalid_items_for_correction
                        response_data['need_correction'] = True
                        response_data['original_filename'] = file.filename
                        response_data['logs'].append(f"⚠️ Se encontraron {len(invalid_items_for_correction)} códigos de barras no válidos que pueden ser corregidos.")
                        response_data['message'] = "Códigos de barras inválidos detectados. ¿Deseas corregirlos?"
                        logger.info(f"🔧 DEBUGGING: Se estableció need_correction=True con {len(invalid_items_for_correction)} items inválidos")
                        logger.info(f"🔧 DEBUGGING: invalid_items = {invalid_items_for_correction}")
                    else:
                        response_data['logs'].append("❌ No se pueden crear transferencias debido a errores en la validación.")
                
            except Exception as e:
                logger.error(f"Error procesando {file.filename}: {e}")
                response_data['logs'].append(f"❌ Error inesperado procesando {file.filename}: {str(e)}")
        
        # Respuesta final
        response_data['success'] = transfers_created > 0
        if transfers_created > 0:
            response_data['message'] = f"✅ Procesamiento completado. {transfers_created} transferencias creadas de {files_processed} archivos."
        else:
            response_data['message'] = f"⚠️ Archivos procesados pero sin transferencias creadas. Revisa los logs para más detalles."
        
        log_user_action("UPLOAD_TXT_COMPLETE", f"Archivos: {files_processed}, Transferencias: {transfers_created}")
        
        # DEBUGGING: Log de respuesta final
        logger.info(f"🔧 DEBUGGING: Respuesta final - need_correction: {response_data.get('need_correction', False)}")
        logger.info(f"🔧 DEBUGGING: Respuesta final - invalid_items existe: {'invalid_items' in response_data}")
        if 'invalid_items' in response_data:
            logger.info(f"🔧 DEBUGGING: Respuesta final - cantidad invalid_items: {len(response_data['invalid_items'])}")
        
        return jsonify(response_data)
        
    except Exception as e:
        logger.error(f"Error general en subir_txt: {e}")
        response_data['logs'].append(f"❌ Error general: {str(e)}")
        return jsonify(response_data), 500

@app.route('/historial_txt')
@login_required
def historial_txt():
    """Obtiene el historial de archivos TXT subidos"""
    try:
        if not os.path.exists(HISTORIAL_TXT_FILE):
            return jsonify([])
        
        with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f:
            historial = json.load(f)
        
        log_user_action("ACCESS_HISTORIAL_TXT")
        return jsonify(historial)
        
    except Exception as e:
        logger.error(f"Error obteniendo historial TXT: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/historial_txt_json')
@login_required
def historial_txt_json():
    """Obtiene el historial de archivos TXT en formato JSON para el frontend dinámico"""
    try:
        if not os.path.exists(HISTORIAL_TXT_FILE):
            return jsonify([])
        
        with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f:
            historial = json.load(f)
        
        # Agregar URLs de descarga a cada elemento del historial
        for item in historial:
            if isinstance(item, dict) and 'nombre' in item:
                item['url_descarga'] = url_for('descargar_txt', nombre=item['nombre'])
                # Mejorar el formato de fecha para mejor visualización
                if 'fecha' in item:
                    try:
                        fecha_dt = datetime.strptime(item['fecha'], '%Y-%m-%d %H:%M:%S')
                        item['fecha_formateada'] = fecha_dt.strftime('%d/%m/%Y %H:%M')
                    except:
                        item['fecha_formateada'] = item['fecha']
                # Agregar información adicional para el frontend
                item['puede_descargar'] = os.path.exists(os.path.join(TXT_DIR, item['nombre']))
                item['icono_status'] = "✅" if not item.get('error', False) else "❌"
        
        log_user_action("ACCESS_HISTORIAL_TXT_JSON")
        return jsonify(historial)
        
    except Exception as e:
        logger.error(f"Error obteniendo historial TXT JSON: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/descargar_txt/<nombre>')
@login_required
def descargar_txt(nombre):
    """Descarga archivos TXT del historial"""
    try:
        # Validaciones de seguridad
        if not nombre or '/' in nombre or '\\' in nombre or '..' in nombre:
            log_user_action("DOWNLOAD_TXT_ERROR", f"Nombre inválido: {nombre}")
            return abort(400, description="Nombre de archivo inválido")
        
        # Verificar extensión permitida
        extensiones_permitidas = ['.txt', '.csv', '.tsv']
        if not any(nombre.lower().endswith(ext) for ext in extensiones_permitidas):
            log_user_action("DOWNLOAD_TXT_ERROR", f"Extensión no permitida: {nombre}")
            return abort(400, description="Tipo de archivo no permitido")
        
        # Ruta del archivo
        path = os.path.join(TXT_DIR, nombre)
        
        if not os.path.isfile(path):
            log_user_action("DOWNLOAD_TXT_ERROR", f"Archivo no encontrado: {nombre}")
            return abort(404, description="Archivo no encontrado")
        
        # Verificar que el archivo esté en el historial del usuario
        try:
            if os.path.exists(HISTORIAL_TXT_FILE):
                with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f:
                    historial = json.load(f)
                    archivos_permitidos = [item.get('nombre') for item in historial if isinstance(item, dict)]
                    if nombre not in archivos_permitidos:
                        log_user_action("DOWNLOAD_TXT_ERROR", f"Archivo no autorizado: {nombre}")
                        return abort(403, description="No tienes permisos para descargar este archivo")
        except Exception as e:
            logger.warning(f"Error verificando permisos para {nombre}: {e}")
        
        log_user_action("DOWNLOAD_TXT", f"Archivo: {nombre}")
        
        # Determinar el tipo MIME
        mime_type = 'text/plain'
        if nombre.lower().endswith('.csv'):
            mime_type = 'text/csv'
        elif nombre.lower().endswith('.tsv'):
            mime_type = 'text/tab-separated-values'
        
        return send_file(
            path,
            as_attachment=True,
            download_name=nombre,
            mimetype=mime_type
        )
        
    except Exception as e:
        logger.error(f"Error descargando {nombre}: {e}")
        return abort(500, description=f"Error al descargar: {str(e)}")

@app.route('/corregir_codigos', methods=['POST'])
@login_required
def corregir_codigos():
    """Permite corregir códigos de barras que no coincidieron en la validación"""
    response_data = {
        'success': False,
        'message': '',
        'logs': [],
        'corrections_processed': 0,
        'transfers_created': []
    }
    
    try:
        log_user_action("START_BARCODE_CORRECTION")
        
        # Obtener datos de corrección
        data = request.get_json()
        if not data or 'corrections' not in data:
            response_data['logs'].append("❌ No se recibieron datos de corrección.")
            return jsonify(response_data), 400
        
        corrections = data['corrections']
        archivo_original = data.get('original_file', '')
        
        if not corrections:
            response_data['logs'].append("❌ No se recibieron correcciones para procesar.")
            return jsonify(response_data), 400
        
        response_data['logs'].append(f"📝 Procesando {len(corrections)} corrección(es) de códigos de barras...")
        
        # Conectar a Odoo
        try:
            db, uid, password, models = get_odoo_connection()
            response_data['logs'].append("✅ Conectado a Odoo correctamente.")
        except Exception as e:
            response_data['logs'].append(f"❌ Error de conexión a Odoo: {str(e)}")
            return jsonify(response_data), 500
        
        # Procesar cada corrección
        corrections_by_location = {}
        
        for correction in corrections:
            try:
                codigo_original = correction.get('codigo_original', '')
                codigo_corregido = correction.get('codigo_corregido', '').strip()
                cantidad = float(correction.get('cantidad', 0))
                tienda = correction.get('tienda', '').strip().upper()
                fila = correction.get('fila', 0)
                
                if not codigo_corregido or cantidad <= 0:
                    response_data['logs'].append(f"⚠️ Fila {fila}: Código corregido o cantidad inválida")
                    continue
                
                # Validar el nuevo código en Odoo
                productos = models.execute_kw(db, uid, password,
                    'product.product', 'search_read',
                    [[['barcode', '=', codigo_corregido]]],
                    {'fields': ['id', 'name', 'uom_id'], 'limit': 1})
                
                if not productos:
                    response_data['logs'].append(f"❌ Fila {fila}: Código corregido '{codigo_corregido}' tampoco existe en el sistema")
                    continue
                
                # Agrupar por ubicación
                destino = alias_map.get(tienda, tienda)
                if destino not in location_map:
                    response_data['logs'].append(f"❌ Fila {fila}: Ubicación no válida: {tienda}")
                    continue
                
                if destino not in corrections_by_location:
                    corrections_by_location[destino] = {
                        'items': [],
                        'original_name': tienda
                    }
                
                corrections_by_location[destino]['items'].append({
                    'product_data': productos[0],
                    'quantity': cantidad,
                    'original_barcode': codigo_original,
                    'corrected_barcode': codigo_corregido,
                    'row_index': fila
                })
                
                response_data['logs'].append(f"✅ Fila {fila}: Código '{codigo_corregido}' validado - {productos[0]['name']}")
                response_data['corrections_processed'] += 1
                
            except Exception as e:
                fila = correction.get('fila', 'N/A')
                response_data['logs'].append(f"❌ Error procesando corrección fila {fila}: {str(e)}")
                continue
        
        # Crear transferencias para los códigos corregidos
        transfers_created = 0
        for destino, location_data in corrections_by_location.items():
            try:
                response_data['logs'].append(f"📦 Creando transferencia para {location_data['original_name']}...")
                
                picking_id = models.execute_kw(db, uid, password, 'stock.picking', 'create', [{
                    'picking_type_id': picking_type_map[destino],
                    'location_id': location_map["BODEGA"],
                    'location_dest_id': location_map[destino],
                    'origin': f"Corrección códigos {archivo_original} - {location_data['original_name']} - {datetime.now().strftime('%Y-%m-%d %H:%M')}",
                }])
                
                items_added = 0
                for item in location_data['items']:
                    try:
                        models.execute_kw(db, uid, password, 'stock.move', 'create', [{
                            'name': f"{item['product_data']['name']} (Código corregido: {item['original_barcode']} → {item['corrected_barcode']})",
                            'product_id': item['product_data']['id'],
                            'product_uom_qty': item['quantity'],
                            'product_uom': item['product_data']['uom_id'][0],
                            'picking_id': picking_id,
                            'location_id': location_map["BODEGA"],
                            'location_dest_id': location_map[destino],
                        }])
                        items_added += 1
                    except Exception as e:
                        response_data['logs'].append(f"❌ Error agregando producto fila {item['row_index']}: {str(e)}")
                
                if items_added > 0:
                    transfers_created += 1
                    response_data['transfers_created'].append({
                        'picking_id': picking_id,
                        'location': destino,
                        'original_name': location_data['original_name'],
                        'items_added': items_added
                    })
                    response_data['logs'].append(f"✅ Transferencia {picking_id} creada con {items_added} productos")
                else:
                    response_data['logs'].append(f"⚠️ No se agregaron productos a la transferencia {picking_id}")
                
            except Exception as e:
                response_data['logs'].append(f"❌ Error creando transferencia para {destino}: {str(e)}")
        
        # Actualizar historial con las correcciones
        try:
            ahora = datetime.now()
            historial = []
            if os.path.exists(HISTORIAL_TXT_FILE):
                with open(HISTORIAL_TXT_FILE, 'r', encoding='utf-8') as f_hist:
                    historial = json.load(f_hist)
            
            historial.insert(0, {
                "nombre": f"Corrección_{archivo_original}_{ahora.strftime('%Y%m%d_%H%M%S')}.log",
                "usuario": session.get('user', 'desconocido'),
                "fecha": ahora.strftime('%Y-%m-%d %H:%M:%S'),
                "tamano_kb": 0.1,
                "lineas": response_data['corrections_processed'],
                "error": False,
                "status": f"Corrección exitosa: {response_data['corrections_processed']} códigos, {transfers_created} transferencias"
            })
            
            historial = historial[:20]
            with open(HISTORIAL_TXT_FILE, 'w', encoding='utf-8') as f_hist:
                json.dump(historial, f_hist, indent=2, ensure_ascii=False)
                
        except Exception as e:
            logger.error(f"Error actualizando historial de correcciones: {e}")
        
        # Respuesta final
        response_data['success'] = transfers_created > 0
        if transfers_created > 0:
            response_data['message'] = f"✅ Corrección completada. {response_data['corrections_processed']} códigos procesados, {transfers_created} transferencias creadas."
        else:
            response_data['message'] = f"⚠️ Se procesaron {response_data['corrections_processed']} correcciones pero no se crearon transferencias. Revisa los logs."
        
        log_user_action("BARCODE_CORRECTION_COMPLETE", f"Correcciones: {response_data['corrections_processed']}, Transferencias: {transfers_created}")
        return jsonify(response_data)
        
    except Exception as e:
        logger.error(f"Error general en corrección de códigos: {e}")
        response_data['logs'].append(f"❌ Error general: {str(e)}")
        return jsonify(response_data), 500

@app.route('/status')
def status():
    return jsonify({
        "status": "ok",
        "message": "Panel Interactivo de Pedidos – Black Dog",
        "timestamp": datetime.now().isoformat(),
        "authenticated": 'user' in session,
        "user": session.get('user'),
        "version": "3.1.0-production-supercargado-mapping",
        "python_version": sys.version,
        "directories": {
            "zips": os.path.exists(ZIPS_DIR),
            "pedidos": os.path.exists(PEDIDOS_DIR),
            "txt": os.path.exists(TXT_DIR),
            "logs": os.path.exists(LOGS_DIR)
        }
    })

@app.route('/health')
def health():
    try:
        dirs_ok = all(os.path.exists(d) for d in [ZIPS_DIR, PEDIDOS_DIR, TXT_DIR, LOGS_DIR])
        config_ok = os.path.exists(CONFIG_FILE) or os.path.exists(CONFIG_DEFAULT)
        generar_ok = os.path.exists('generar.py')
        
        return jsonify({
            "status": "healthy" if dirs_ok and config_ok else "degraded",
            "directories": dirs_ok,
            "config": config_ok,
            "generar_script": generar_ok,
            "timestamp": datetime.now().isoformat(),
            "uptime": time.time() - start_time.timestamp() if 'start_time' in globals() else 0
        })
        
    except Exception as e:
        return jsonify({
            "status": "unhealthy",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }), 500

@app.errorhandler(404)
def not_found(error):
    logger.warning(f"404 - Página no encontrada: {request.path} desde {request.remote_addr}")
    
    if request.is_json:
        return jsonify({"error": "Endpoint no encontrado"}), 404
    return render_template('login.html'), 404

@app.errorhandler(500)
def internal_error(error):
    logger.error(f"500 - Error interno: {error}")
    
    if request.is_json:
        return jsonify({"error": "Error interno del servidor"}), 500
    return render_template('login.html'), 500

@app.errorhandler(413)
def request_entity_too_large(error):
    logger.warning(f"413 - Archivo demasiado grande desde {request.remote_addr}")
    
    if request.is_json:
        return jsonify({"error": "Archivo demasiado grande (máximo 100MB)"}), 413
    return "Archivo demasiado grande", 413

@app.errorhandler(Exception)
def handle_exception(e):
    logger.error(f"Excepción no manejada: {e}")
    traceback.print_exc()
    
    if request.is_json:
        return jsonify({"error": "Error interno del servidor"}), 500
    return render_template('login.html'), 500

def signal_handler(sig, frame):
    logger.info('Recibida señal de shutdown, cerrando aplicación...')
    sys.exit(0)

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

if __name__ == '__main__':
    start_time = datetime.now()
    print("🚀 Panel Interactivo de Pedidos – Black Dog")
    print("🔥 VERSIÓN SUPERCARGADA CON MAPEO DE COLUMNAS PARA PRODUCCIÓN")
    print(f"📁 Directorio de trabajo: {os.getcwd()}")
    print(f"📊 Directorios: {[ZIPS_DIR, PEDIDOS_DIR, TXT_DIR, LOGS_DIR]}")
    print(f"🐍 Python: {sys.version}")
    print("=" * 80)
    
    if not os.path.exists('generar.py'):
        print("⚠️  ADVERTENCIA: generar.py no encontrado")
    
    ensure_config_exists()
    logger.info("Servidor Flask production iniciado")
    
    app.run(host='0.0.0.0', port=5000, debug=False, use_reloader=False)
else:
    start_time = datetime.now()
    ensure_config_exists()
    logger.info("Aplicación Flask cargada para Gunicorn - VERSIÓN SUPERCARGADA CON MAPEO")