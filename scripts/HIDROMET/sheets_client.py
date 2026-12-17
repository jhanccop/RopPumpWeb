"""
HIDROMET MQTT → Google Sheets
=============================
Variante de client.py: recibe las lecturas de las estaciones hidrometeorológicas por MQTT y,
en lugar de guardarlas en PostgreSQL, agrega una fila por lectura en una hoja de cálculo de
Google por estación, dentro de la carpeta de Drive configurada.

  Solo escucha y guarda: NO responde mensajes de configuración (eso lo hace client.py).
  Puede ejecutarse a la vez que client.py.

Subscribed topic : jhpAI/HIDROMET/data

Archivos (en esta carpeta, scripts/HIDROMET/):
  sheets_stations.json      → carpeta de Drive y estaciones (MAC, nombre, tara, intervalo…).
                               Ver sheets_stations.example.json.
  google_credentials.json   → clave JSON de una cuenta de servicio de Google con las APIs de
                               Google Sheets y Google Drive habilitadas (o variable de entorno
                               HIDROMET_GOOGLE_CREDENTIALS con la ruta). NO subir al repositorio.

Hojas de cálculo:
  · Por defecto, una por estación llamada "HIDROMET - {nombre}" en la carpeta (folder_id); se
    busca por nombre y, si no existe, se crea. Las filas van en la pestaña "Lecturas".
  · Una cuenta de servicio NO puede crear archivos en una carpeta de "Mi unidad" (no tiene
    cuota de almacenamiento; Drive responde storageQuotaExceeded). En ese caso crea la hoja a
    mano en la carpeta, compártela (Editor) con el correo de la cuenta de servicio y, si quieres,
    pon su ID en "spreadsheet_id" de la estación. Si la carpeta está en una unidad compartida
    no hace falta.
  · Alternativa: "spreadsheet_id" general (junto a "folder_id") → una sola hoja de cálculo con
    una pestaña por estación (nombre de la estación). Las pestañas sí se crean solas.
  · Comparte la carpeta (Editor) con el correo de la cuenta de servicio (client_email del JSON).

Columnas (una fila por lectura; fechas en hora de Lima):
  Fecha servidor | Fecha dispositivo | Conexión | Temperatura °C | Humedad % | Dir. viento ° |
  Vel. viento m/s | Contador RA | Vaciadas intervalo | Precipitación mm | Radiación W/m² |
  Distancia m | Altura flujo m | pH agua | Temp. agua °C | Batería V

Cálculos (iguales a client.py):
  LV (mm) → Distancia (m) = LV / 1000;  Altura del flujo = tara − distancia.
  RA es un contador ACUMULADO: vaciadas del intervalo = RA − RA de la fila anterior de la
  estación (si el contador bajó, el equipo se reinició → RA); precipitación = vaciadas × mm por
  vaciada. Al arrancar, el último RA se lee de la hoja.

Instalación:  pip install gspread paho-mqtt
Ejecución:    python scripts/HIDROMET/sheets_client.py
Verificación: python scripts/HIDROMET/sheets_client.py --check   (solo prueba la conexión con Google)
Guía:         scripts/HIDROMET/GOOGLE_SHEETS.md
"""

import json
import os
import queue
import random
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import gspread
import paho.mqtt.client as mqtt

# ── MQTT ──────────────────────────────────────────────────────
BROKER_ADDRESS = "broker.hivemq.com"
BROKER_PORT    = 1883
CLIENT_ID      = f"hidromet-sheets-{random.randint(0, 9999)}"
USERNAME       = "jhanccop"
PASSWORD       = "jhanccop1"

TOPIC_SUB  = "jhpAI/HIDROMET/#"
TOPIC_DATA = "jhpAI/HIDROMET/data"
TOPIC_PUB  = "jhpAI/HIDROMET/settings"

LV_TO_M    = 0.001                 # el sensor de nivel envía LV en milímetros
DEVICE_TZ  = timezone.utc          # el firmware envía "timestamp" en UTC
LIMA       = ZoneInfo("America/Lima")
MM_PER_TIP = 0.324                 # pluviómetro estándar (Ø 130 mm, 4.3 ml por vaciada)

# ── Archivos ──────────────────────────────────────────────────
_HERE        = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH  = os.path.join(_HERE, "sheets_stations.json")
CREDS_PATH   = os.environ.get("HIDROMET_GOOGLE_CREDENTIALS",
                              os.path.join(_HERE, "google_credentials.json"))

HEADER = [
    "Fecha servidor (Lima)", "Fecha dispositivo (Lima)", "Conexión",
    "Temperatura (°C)", "Humedad (%)", "Dir. viento (°)", "Vel. viento (m/s)",
    "Contador RA", "Vaciadas intervalo", "Precipitación (mm)", "Radiación (W/m²)",
    "Distancia (m)", "Altura flujo (m)", "pH agua", "Temp. agua (°C)", "Batería (V)",
]
COL_RA = HEADER.index("Contador RA") + 1          # columna 1-based para leer el último RA


# ── Configuración ─────────────────────────────────────────────
def _norm_mac(mac):
    """'aa:bb-cc dd:ee:ff' → 'AABBCCDDEEFF'."""
    return "".join(ch for ch in str(mac or "").upper() if ch.isalnum())


with open(CONFIG_PATH, encoding="utf-8") as _f:
    CONFIG = json.load(_f)

FOLDER_ID = CONFIG["folder_id"]
STATIONS  = {_norm_mac(s["mac"]): s for s in CONFIG["stations"]}


def _get_station(mac):
    return STATIONS.get(_norm_mac(mac))


# ── Google Sheets ─────────────────────────────────────────────
_gc = None
_sheets = {}        # mac normalizado → Worksheet
_last_ra = {}       # mac normalizado → último contador RA guardado (None si no hay)


def _client():
    global _gc
    if _gc is None:
        _gc = gspread.service_account(filename=CREDS_PATH)
    return _gc


def _open_spreadsheet(st):
    gc = _client()
    sid = st.get("spreadsheet_id") or CONFIG.get("spreadsheet_id")
    if sid:
        return gc.open_by_key(sid)
    title = st.get("spreadsheet_title") or f"HIDROMET - {st['name']}"
    found = gc.list_spreadsheet_files(title=title, folder_id=FOLDER_ID)
    if found:
        return gc.open_by_key(found[0]["id"])
    try:
        sh = gc.create(title, folder_id=FOLDER_ID)
        print(f"[sheets] creada hoja '{title}' → {sh.url}")
        return sh
    except gspread.exceptions.APIError as e:
        if "storage quota" in str(e).lower() or "storagequotaexceeded" in str(e).lower():
            raise RuntimeError(
                f"falta la hoja '{title}'. La cuenta de servicio no puede crearla en 'Mi unidad': "
                f"créala a mano en la carpeta con ese nombre exacto (o pon su ID en 'spreadsheet_id')."
            ) from None
        raise


def _row1_empty(ws):
    return not any(str(v).strip() for v in ws.row_values(1))


def _worksheet(st):
    key = _norm_mac(st["mac"])
    if key in _sheets:
        return _sheets[key]
    sh = _open_spreadsheet(st)
    # Hoja común a todas las estaciones (spreadsheet_id general) → una pestaña por estación
    shared = not st.get("spreadsheet_id") and CONFIG.get("spreadsheet_id")
    name = st.get("worksheet") or (st["name"] if shared else "Lecturas")
    try:
        ws = sh.worksheet(name)
    except gspread.exceptions.WorksheetNotFound:
        tabs = sh.worksheets()
        # Hoja recién creada: se reutiliza su única pestaña vacía ("Hoja 1")
        if len(tabs) == 1 and _row1_empty(tabs[0]):
            tabs[0].update_title(name)
            ws = tabs[0]
        else:
            ws = sh.add_worksheet(title=name, rows=1000, cols=len(HEADER))
    if ws.row_values(1) != HEADER:
        if _row1_empty(ws):
            ws.update([HEADER], "A1")
            ws.freeze(rows=1)
        else:
            print(f"[sheets] WARNING: la fila 1 de '{sh.title}/{name}' no coincide con el encabezado esperado")
    # Último contador RA de la hoja (para calcular las vaciadas del intervalo)
    ra = None
    for v in reversed(ws.col_values(COL_RA)[1:]):
        try:
            ra = int(float(str(v).replace(",", ".")))
            break
        except ValueError:
            continue
    _last_ra[key] = ra
    _sheets[key] = ws
    print(f"[sheets] {st['name']} → {sh.url}  (pestaña '{name}', último RA={ra})")
    return ws


def _append(ws, row, retries=5):
    """Agrega una fila; reintenta si se supera la cuota de la API (429) o hay error temporal."""
    for attempt in range(retries):
        try:
            ws.append_row(row, value_input_option="USER_ENTERED", table_range="A1")
            return
        except gspread.exceptions.APIError as e:
            code = getattr(e, "code", None) or getattr(getattr(e, "response", None), "status_code", None)
            if code in (429, 500, 502, 503) and attempt < retries - 1:
                wait = 2 ** attempt * 5
                print(f"[sheets] API {code}: reintento en {wait}s")
                time.sleep(wait)
                continue
            raise


# ── Helpers ───────────────────────────────────────────────────
def _float(val):
    if val is None or str(val).strip() in ("", "NULL", "nan"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _timesleep_int(val):
    """'5m' → 5, '1h' → 60, 15 → 15 (minutos)."""
    if not val:
        return 15
    val = str(val).strip()
    if val.endswith("h"):
        return int(val[:-1]) * 60
    if val.endswith("m"):
        return int(val[:-1])
    return int(val)


def _parse_device_timestamp(raw):
    if not raw:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=DEVICE_TZ)
        except ValueError:
            continue
    return None


# Hora del dispositivo imposible (p. ej. 2004-01-01 del modem sin NITZ) → se estima, como client.py
_FUTURE_TOL     = timedelta(minutes=15)
_MAX_BUFFER_AGE = timedelta(days=14)
_last_ts = {}       # mac normalizado → (hora dispositivo, hora servidor) de la última lectura


def _device_ts(key, raw, server_dt, interval_min):
    dev = _parse_device_timestamp(raw)
    if dev is not None and server_dt - _MAX_BUFFER_AGE <= dev <= server_dt + _FUTURE_TOL:
        return dev, False
    prev = _last_ts.get(key)
    interval = timedelta(minutes=interval_min)
    if prev and server_dt - prev[1] <= 2 * interval:
        return min(prev[0] + interval, server_dt), True
    return server_dt, True


def _lima(dt):
    return dt.astimezone(LIMA).strftime("%Y-%m-%d %H:%M:%S")


def _cell(v):
    return "" if v is None else v


def _rain_interval(counter, previous):
    """RA actual − RA anterior; si el contador bajó (reinicio del equipo) → RA actual."""
    if counter is None or previous is None:
        return None
    return counter - previous if counter >= previous else counter


# ── Handlers ──────────────────────────────────────────────────
def _handle_data(data):
    mac = data.get("mac", "")
    st = _get_station(mac)
    if st is None:
        print(f"[hm-data] unknown MAC: {mac}")
        return

    key = _norm_mac(mac)
    ws = _worksheet(st)

    server_dt = datetime.now(timezone.utc)
    local_ts, estimated = _device_ts(key, data.get("timestamp"), server_dt,
                                     _timesleep_int(st.get("timesleep", "15m")))
    if estimated:
        print(f"[hm-data] WARNING: timestamp no válido {data.get('timestamp')!r} ({st['name']}); "
              f"estimado → {_lima(local_ts)} Lima")
    _last_ts[key] = (local_ts, server_dt)

    tare = st.get("tare")
    lv_mm = _float(data.get("LV"))
    raw_distance = round(lv_mm * LV_TO_M, 4) if lv_mm is not None else None
    water_level = round(tare - raw_distance, 4) if tare is not None and raw_distance is not None else None

    mm_per_tip = st.get("rain_mm_per_tip") or MM_PER_TIP
    ra = _float(data.get("RA"))
    ra = int(round(ra)) if ra is not None else None
    if ra is not None:
        interval = _rain_interval(ra, _last_ra.get(key))
        precipitation = round(interval * mm_per_tip, 3) if interval is not None else None
    else:
        interval, precipitation = None, _float(data.get("PR"))   # firmwares antiguos sin RA

    row = [
        _lima(server_dt), _lima(local_ts), _cell(data.get("conn")),
        _cell(_float(data.get("T"))), _cell(_float(data.get("H"))),
        _cell(_float(data.get("WD"))), _cell(_float(data.get("WV"))),
        _cell(ra), _cell(interval), _cell(precipitation),
        _cell(_float(data.get("RAD"))),
        _cell(raw_distance), _cell(water_level),
        _cell(_float(data.get("PH"))), _cell(_float(data.get("TW"))),
        _cell(_float(data.get("vB"))),
    ]
    _append(ws, row)
    if ra is not None:
        _last_ra[key] = ra
    print(f"[hm-data] fila agregada  {st['name']}  device={_lima(local_ts)}"
          f"  RA={ra} (intervalo {interval} → {precipitation} mm)"
          f"  LV={lv_mm} mm → {raw_distance} m  tara={tare}  flujo={water_level}")


# ── Cola de mensajes: desacopla el hilo de red de MQTT de la escritura en Sheets ──
_queue = queue.Queue()


def _worker():
    while True:
        topic, payload = _queue.get()
        try:
            _process(topic, payload)
        except Exception as e:
            print(f"[error] {topic}: {e}")
        finally:
            _queue.task_done()


def _process(topic, payload):
    if topic.startswith(TOPIC_PUB):
        return                                   # respuestas de configuración (client.py)
    if topic != TOPIC_DATA:
        print(f"[warn] unhandled topic: {topic!r}")
        return
    data = json.loads(payload.decode("utf-8"))
    msg_type = data.get("type", "")
    print(f"[{datetime.now():%H:%M:%S}] type={msg_type!r}")
    if msg_type in ("hydroStationData", "weatherStationData"):
        _handle_data(data)
    elif msg_type != "hydroStationSetting":       # pedidos de configuración: se ignoran
        print(f"[warn] unhandled type: {msg_type!r}")


# ── MQTT callbacks ────────────────────────────────────────────
def on_connect(client, _userdata, _flags, rc, _properties=None):
    print(f"[MQTT] connected rc={rc}")
    client.subscribe(TOPIC_SUB)
    print(f"[MQTT] subscribed → {TOPIC_SUB}")


def on_message(_client, _userdata, message):
    _queue.put((message.topic, message.payload))


# ── Entry point ───────────────────────────────────────────────
def check_google():
    """Verifica credenciales y hojas de todas las estaciones. Devuelve True si todo está bien."""
    if not os.path.exists(CREDS_PATH):
        print(f"[sheets] ERROR: no existe la clave de la cuenta de servicio: {CREDS_PATH}")
        return False
    try:
        print(f"[sheets] cuenta de servicio: {_client().http_client.auth.service_account_email}")
    except Exception as e:
        print(f"[sheets] ERROR al leer la clave {CREDS_PATH}: {e}")
        return False
    ok = True
    for st in CONFIG["stations"]:
        try:
            _worksheet(st)
        except Exception as e:
            ok = False
            print(f"[sheets] ERROR {st['name']}: {e}")
    return ok


if __name__ == "__main__":
    # --check: solo verifica la vinculación con Google (sin conectarse a MQTT)
    _ok = check_google()
    if "--check" in sys.argv:
        print("[sheets] vinculación OK" if _ok else "[sheets] hay errores: revisa los mensajes anteriores")
        sys.exit(0 if _ok else 1)

    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(client_id=CLIENT_ID, callback_api_version=mqtt.CallbackAPIVersion.VERSION2)
    else:
        client = mqtt.Client(client_id=CLIENT_ID)
    client.username_pw_set(USERNAME, PASSWORD)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(BROKER_ADDRESS, BROKER_PORT, keepalive=60)

    threading.Thread(target=_worker, daemon=True).start()

    print(f"[HIDROMET sheets] {len(STATIONS)} estaciones · solo escucha (sin respuesta de configuración)")
    print(f"[HIDROMET sheets] connecting to {BROKER_ADDRESS}:{BROKER_PORT} ...")
    client.loop_forever()
