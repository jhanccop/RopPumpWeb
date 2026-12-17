"""
HIDROMET MQTT Client
====================
Recibe lecturas de las estaciones hidrometeorológicas y las guarda en
"hidromet_hydroreading". Responde a cada estación con su configuración.

Subscribed topic : jhpAI/HIDROMET/data
Published topic  : jhpAI/HIDROMET/settings/{MAC tal como lo envía el equipo, en mayúsculas}
                   ej. .../settings/40:22:D8:22:A4:78
                   (si difiere, también se publica en .../settings/4022D822A478 por compatibilidad)

Flujo del equipo (firmware weatherStationESP32): se suscribe a settings/{MAC}, publica la
lectura (y antes las pendientes de ciclos sin conexión) y espera hasta 5 s la configuración.
Por eso se responde ANTES de escribir en la BD.

Message types (JSON field "type"):
  hydroStationSetting → solo responde con la configuración (p. ej. al encender el equipo)
  hydroStationData    → responde con la configuración y guarda la lectura
  weatherStationData  → igual que hydroStationData (tipo que envía el firmware actual)

El MAC se compara sin distinguir mayúsculas ni separadores (":" "-").
MAC no registrado → no hay respuesta.

Inbound payload (type = "hydroStationSetting"):
  {"type":"hydroStationSetting","mac":"AA:BB:CC:DD:EE:FF"}

Inbound payload (type = "hydroStationData"):
  {"type":"hydroStationData","mac":"AA:BB:CC:DD:EE:FF",
   "conn":"LTE","timestamp":"2026-10-02T19:53:28",
   "T":21.3,"H":87.7,"WD":106.5,"WV":1.10,"PR":0.4,"RAD":260,
   "LV":2664.0,"PH":7.42,"TW":14.8,"vB":3.92}

  Campos:
    conn      → TypeConn          (WIFI | LTE)
    timestamp → LocalTimestamp    (UTC, ISO 8601 — el equipo sincroniza su reloj por NTP / red LTE)
    T         → Temperature       (°C, ambiente)
    H         → Humidity          (%)
    WD        → WindDirection     (°, 0–360)
    WV        → WindSpeed         (m/s)
    RA        → RainTips          (contador ACUMULADO de vaciadas del pluviómetro)
                → RainTipsInterval  (RA actual − RA de la lectura anterior; si el contador bajó → RA)
                → Precipitation     (mm = vaciadas del intervalo × RainMmPerTip, por defecto 0.324)
    PR        → Precipitation     (solo firmwares antiguos sin RA: mm directos)
    RAD       → SolarRadiation    (W/m²)
    LV        → RawDistance       (el sensor la envía en mm; se guarda en m = LV / 1000.
                                   Distancia del sensor —montado arriba— a la superficie del agua)
                → WaterLevel        (m, altura del flujo = LevelTare de la estación − RawDistance)
    PH        → WaterPH           (0–14)
    TW        → WaterTemperature  (°C)
    vB        → VoltageBattery    (V)
    DateCreate se asigna con la hora del servidor al recibir el mensaje.

  Las columnas son timestamptz: ambas fechas se insertan con zona horaria explícita
  para no depender de la zona de la sesión de PostgreSQL (Django lee en UTC).

Reply payload (configuración registrada en la BD para esa estación):
  {"status":true,"timesleep":15,
   "A_TH":true,"A_WS":false,"A_WD":false,"A_RD":false,"A_PR":true,"A_LV":true,"A_PH":true,"A_TW":true}

    status     → Status == "Active"
    timesleep  → TimeSleep en minutos
    A_*        → sensores habilitados (TH temp/humedad, WS velocidad de viento, WD dirección de
                 viento, RD radiación, PR precipitación, LV nivel, PH pH, TW temperatura de agua)

  ¡Tamaño limitado! El firmware lo deserializa en un StaticJsonDocument<256>: este payload
  ocupa ~217 B del pool en el ESP32. Con tare/umbrales/serverTime llegaba a ~344 B y el
  equipo descartaba la configuración entera (NoMemory). No añadir campos sin ampliar ese
  buffer en el firmware. La tara y los umbrales se aplican en el servidor; la hora la
  sincroniza el equipo por NTP / red LTE.
"""

import json
import os
import queue
import random
import threading
from datetime import datetime, timedelta, timezone

import psycopg2
import paho.mqtt.client as mqtt

# ── MQTT ──────────────────────────────────────────────────────
BROKER_ADDRESS = "broker.hivemq.com"
BROKER_PORT    = 1883
CLIENT_ID      = f"hidromet-{random.randint(0, 9999)}"
USERNAME       = "jhanccop"
PASSWORD       = "jhanccop1"

LV_TO_M = 0.001            # el sensor de nivel envía LV en milímetros; en BD se guarda en metros
DEVICE_TZ = timezone.utc   # el firmware envía "timestamp" en UTC (reloj sincronizado por NTP / LTE)

TOPIC_SUB  = "jhpAI/HIDROMET/#"
TOPIC_DATA = "jhpAI/HIDROMET/data"
TOPIC_PUB  = "jhpAI/HIDROMET/settings"

# ── Paths / secrets ───────────────────────────────────────────
# scripts/HIDROMET/client.py → scripts/ → project root (RopPumpWeb/)
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

with open(os.path.join(_ROOT, "secret.json")) as _f:
    _SECRET = json.load(_f)


# ── DB helpers ────────────────────────────────────────────────
def _conn():
    return psycopg2.connect(
        host="localhost",
        user=_SECRET["USER"],
        password=_SECRET["PASSWORD"],
        database=_SECRET["DB_NAME"],
    )


def db_get(sql, params=None):
    con = _conn()
    try:
        with con.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    finally:
        con.close()


def db_exec(sql, params=None):
    con = _conn()
    try:
        with con.cursor() as cur:
            cur.execute(sql, params)
        con.commit()
    finally:
        con.close()


# ── Misc helpers ──────────────────────────────────────────────
def _float(val):
    """Return float or None for missing/NaN values."""
    if val is None or str(val).strip() in ("", "NULL", "nan"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _timesleep_int(val):
    """'5m' → 5, '1h' → 60 (minutos)."""
    if not val:
        return 15
    val = str(val).strip()
    if val.endswith("h"):
        return int(val[:-1]) * 60
    if val.endswith("m"):
        return int(val[:-1])
    return int(val)


def _parse_device_timestamp(raw):
    """Parse ISO 8601 timestamp (UTC) sent by the device; returns aware datetime or None."""
    if not raw:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=DEVICE_TZ)
        except ValueError:
            continue
    return None


# ── Validación / estimación de la hora del dispositivo ───────
# El reloj del equipo a veces trae fechas imposibles. Caso real: el firmware
# sincroniza el DS3231 con AT+CCLK? del SIM800 (syncTimeFromInternetLTE); si la red
# no envió la hora (NITZ), el reloj del modem está en su valor de fábrica
# 01/01/2004 y la función lo acepta como válido. La lectura del ciclo siguiente
# llega fechada "2004-01-01 ..." hasta que una sincronización buena lo corrige.
#
# Una marca se acepta si no está en el futuro (con margen) ni es más antigua que lo
# que puede guardar el buffer del equipo. Si no, se estima:
#   · si la estación envió algo hace poco (flujo normal o volcado de pendientes):
#     hora de dispositivo anterior + intervalo de lectura, sin pasar de la recepción;
#   · si no (primer mensaje tras un corte): la hora de recepción del servidor.
_FUTURE_TOL      = timedelta(minutes=15)
_MAX_BUFFER_AGE  = timedelta(days=14)


def _device_ts_ok(dev, server_dt):
    return dev is not None and server_dt - _MAX_BUFFER_AGE <= dev <= server_dt + _FUTURE_TOL


def _estimate_device_ts(station_id, server_dt, interval_min):
    rows = db_get(
        """SELECT "LocalTimestamp", "DateCreate" FROM "hidromet_hydroreading"
           WHERE "Station_id" = %s ORDER BY "id" DESC LIMIT 1""",
        (station_id,),
    )
    if rows and rows[0][0] is not None and rows[0][1] is not None:
        prev_dev, prev_srv = rows[0]
        interval = timedelta(minutes=interval_min)
        if server_dt - prev_srv <= 2 * interval:
            return min(prev_dev + interval, server_dt)
    return server_dt


# ── Handlers ──────────────────────────────────────────────────
_STATION_FIELDS = (
    "id", "Status", "TimeSleep",
    "HasTempHumidity", "HasWindSpeed", "HasWindDirection", "HasSolarRadiation", "HasPrecipitation",
    "HasWaterLevel", "HasWaterPH", "HasWaterTemp",
    "LevelTare", "LevelWarning", "LevelCritical",
    "RainMmPerTip",
    "RainResetPending", "RainResetId",
)


def _norm_mac(mac):
    """'aa:bb-cc dd:ee:ff' → 'AABBCCDDEEFF'."""
    return "".join(ch for ch in str(mac or "").upper() if ch.isalnum())


def _get_station(mac):
    """Configuración registrada de la estación con ese MAC (dict), o None."""
    cols = ",".join(f'"{f}"' for f in _STATION_FIELDS)
    rows = db_get(
        f"""SELECT {cols} FROM "hidromet_hydrostation"
            WHERE UPPER(REGEXP_REPLACE(COALESCE("MacAddress", ''), '[^A-Za-z0-9]', '', 'g')) = %s""",
        (_norm_mac(mac),),
    )
    if not rows:
        return None
    if len(rows) > 1:
        print(f"[hm] WARNING: {len(rows)} estaciones con MAC {mac}; se usa id={rows[0][0]}")
    return dict(zip(_STATION_FIELDS, rows[0]))


def _settings_payload(st):
    payload = {
        "status":        st["Status"] == "Active",
        "timesleep":     _timesleep_int(st["TimeSleep"]),
        "A_TH":          bool(st["HasTempHumidity"]),
        "A_WS":          bool(st["HasWindSpeed"]),
        "A_WD":          bool(st["HasWindDirection"]),
        "A_RD":          bool(st["HasSolarRadiation"]),
        "A_PR":          bool(st["HasPrecipitation"]),
        "A_LV":          bool(st["HasWaterLevel"]),
        "A_PH":          bool(st["HasWaterPH"]),
        "A_TW":          bool(st["HasWaterTemp"]),
        # Sin más campos: ver el límite de 256 B del firmware en el docstring.
    }
    # Reinicio del contador de vaciadas pendiente (se envía una sola vez)
    if st.get("RainResetPending") and st.get("RainResetId"):
        payload["resetRain"] = st["RainResetId"]
    return payload


def _reply_topics(mac):
    """El firmware se suscribe a settings/{MAC con ":" en mayúsculas} y compara el último
    segmento del topic con su MAC; se publica también con el MAC normalizado (sin ":")
    para equipos que se suscriban así."""
    topics = [f"{TOPIC_PUB}/{str(mac).strip().upper()}"]
    normalized = f"{TOPIC_PUB}/{_norm_mac(mac)}"
    if normalized not in topics:
        topics.append(normalized)
    return topics


def _reply(client, mac, st):
    """Publica la configuración registrada en settings/{MAC}."""
    payload = json.dumps(_settings_payload(st), separators=(",", ":"))
    if len(payload.encode()) > 256:
        print(f"[hm-reply] WARNING: configuración de {len(payload.encode())} B supera el límite de 256 B del firmware")
    for topic in _reply_topics(mac):
        info = client.publish(topic, payload, qos=1)
        print(f"[hm-reply] → {topic}  rc={info.rc}  {payload}")

    # Reinicio del contador de vaciadas: acción pendiente de un solo uso. Ya enviado con esta
    # respuesta → se desactiva (solo si sigue pendiente con el mismo identificador).
    if st.get("RainResetPending") and st.get("RainResetId"):
        db_exec(
            '''UPDATE "hidromet_hydrostation"
               SET "RainResetPending" = false, "RainResetSentAt" = %s
               WHERE id = %s AND "RainResetPending" AND "RainResetId" = %s''',
            (datetime.now(timezone.utc), st["id"], st["RainResetId"]),
        )
        print(f"[hm-reply] reinicio de contador enviado: resetRain={st['RainResetId']} (station={st['id']})")
    return payload


def _handle_settings(client, data):
    mac = data.get("mac", "")
    st = _get_station(mac)
    if st is None:
        print(f"[hm-settings] unknown MAC: {mac}")
        return
    _reply(client, mac, st)


def _handle_data(client, data):
    mac = data.get("mac", "")
    st = _get_station(mac)
    if st is None:
        print(f"[hm-data] unknown MAC: {mac}")
        return

    # 1. Responder primero para no bloquear al equipo
    _reply(client, mac, st)
    station_id, tare = st["id"], st["LevelTare"]

    lv_mm        = _float(data.get("LV"))
    raw_distance = round(lv_mm * LV_TO_M, 4) if lv_mm is not None else None   # mm → m
    water_level  = (round(tare - raw_distance, 4)
                    if tare is not None and raw_distance is not None else None)

    server_dt = datetime.now(timezone.utc)
    raw_ts    = data.get("timestamp")
    local_ts  = _parse_device_timestamp(raw_ts)
    if not _device_ts_ok(local_ts, server_dt):
        local_ts = _estimate_device_ts(station_id, server_dt, _timesleep_int(st["TimeSleep"]))
        print(f"[hm-data] WARNING: timestamp no válido {raw_ts!r} (station={station_id}); "
              f"estimado → {local_ts:%Y-%m-%d %H:%M:%S} UTC")

    # Pluviómetro: RA es un CONTADOR acumulado de vaciadas. Vaciadas del intervalo =
    # RA actual − RA de la lectura anterior (por hora del dispositivo); si el contador bajó,
    # el equipo se reinició y se toma RA. Precipitación = vaciadas del intervalo × mm/vaciada.
    # (PR, en mm, se acepta solo de firmwares antiguos que no envían RA.)
    mm_per_tip = st["RainMmPerTip"] or 0.324
    rain_tips = _float(data.get("RA"))
    rain_tips = int(round(rain_tips)) if rain_tips is not None else None
    rain_interval, precipitation = None, None
    if rain_tips is not None:
        prev = _rain_neighbor(station_id, local_ts, before=True)
        rain_interval = _rain_interval(rain_tips, prev[1] if prev else None)
        precipitation = round(rain_interval * mm_per_tip, 3) if rain_interval is not None else None
    else:
        precipitation = _float(data.get("PR"))

    db_exec(
        """INSERT INTO "hidromet_hydroreading"
           ("Station_id","DateCreate","LocalTimestamp","TypeConn",
            "Temperature","Humidity","WindDirection","WindSpeed",
            "RainTips","RainTipsInterval","Precipitation","SolarRadiation",
            "RawDistance","WaterLevel","WaterPH","WaterTemperature","VoltageBattery")
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            station_id, server_dt, local_ts, data.get("conn"),
            _float(data.get("T")),
            _float(data.get("H")),
            _float(data.get("WD")),
            _float(data.get("WV")),
            rain_tips,
            rain_interval,
            precipitation,
            _float(data.get("RAD")),
            raw_distance,
            water_level,
            _float(data.get("PH")),
            _float(data.get("TW")),
            _float(data.get("vB")),
        ),
    )
    print(
        f"[hm-data] saved  station={station_id}  device={local_ts}"
        f"  RA={rain_tips} (intervalo {rain_interval} vaciadas → {precipitation} mm)"
        f"  LV={lv_mm} mm → {raw_distance} m  tara={tare}  flujo={water_level}  PH={data.get('PH')}  TW={data.get('TW')}  T={data.get('T')}"
    )


    # Si esta lectura llegó tarde (reenvío), la siguiente ya guardada se calculó contra otra
    # anterior: se recalcula contra esta para no contar dos veces las mismas vaciadas.
    if rain_tips is not None:
        nxt = _rain_neighbor(station_id, local_ts, before=False)
        if nxt:
            n_interval = _rain_interval(nxt[1], rain_tips)
            db_exec(
                'UPDATE "hidromet_hydroreading" SET "RainTipsInterval"=%s, "Precipitation"=%s WHERE id=%s',
                (n_interval, round(n_interval * mm_per_tip, 3), nxt[0]),
            )
            print(f"[hm-data] recalculada lectura siguiente id={nxt[0]}: {n_interval} vaciadas")



def _rain_interval(counter, previous):
    """RA actual − RA anterior; si el contador bajó (reinicio del equipo) → RA actual."""
    if counter is None or previous is None:
        return None
    return counter - previous if counter >= previous else counter


def _rain_neighbor(station_id, ts, before=True):
    """(id, RA) de la lectura anterior/siguiente de la estación con contador, por hora del dispositivo."""
    op, order = ("<", "DESC") if before else (">", "ASC")
    rows = db_get(
        f'''SELECT id, "RainTips" FROM "hidromet_hydroreading"
            WHERE "Station_id" = %s AND "RainTips" IS NOT NULL
              AND COALESCE("LocalTimestamp", "DateCreate") {op} %s
            ORDER BY COALESCE("LocalTimestamp", "DateCreate") {order}, id {order}
            LIMIT 1''',
        (station_id, ts),
    )
    return rows[0] if rows else None


# ── Message queue — decouples network thread from processing ──
_queue = queue.Queue()


def _worker(client):
    """Background thread: dequeues and processes messages one at a time."""
    while True:
        topic, payload = _queue.get()
        try:
            _process(client, topic, payload)
        except Exception as e:
            print(f"[error] worker: {e}")
        finally:
            _queue.task_done()


def _process(client, topic, payload):
    # Ignore our own outbound settings messages
    if topic.startswith(TOPIC_PUB):
        return
    if topic != TOPIC_DATA:
        print(f"[warn] unhandled topic: {topic!r}")
        return

    data = json.loads(payload.decode("utf-8"))
    msg_type = data.get("type", "")
    print(f"[{datetime.now():%H:%M:%S}] type={msg_type!r}")
    handler = {
        "hydroStationSetting": _handle_settings,
        "hydroStationData":    _handle_data,
        "weatherStationData":  _handle_data,   # tipo que envía el firmware weatherStationESP32
    }.get(msg_type)
    if handler:
        handler(client, data)
    else:
        print(f"[warn] unhandled type: {msg_type!r}")


# ── MQTT callbacks ────────────────────────────────────────────
def on_connect(client, _userdata, _flags, rc, _properties=None):
    print(f"[MQTT] connected rc={rc}")
    client.subscribe(TOPIC_SUB)
    print(f"[MQTT] subscribed → {TOPIC_SUB}")


def on_message(_client, _userdata, message):
    """Enqueue immediately — never blocks the MQTT network thread."""
    _queue.put((message.topic, message.payload))


# ── Entry point ───────────────────────────────────────────────
if __name__ == "__main__":
    # paho-mqtt ≥2.0 requires callback_api_version; 1.x does not have it
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(
            client_id=CLIENT_ID,
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        )
    else:
        client = mqtt.Client(client_id=CLIENT_ID)
    client.username_pw_set(USERNAME, PASSWORD)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(BROKER_ADDRESS, BROKER_PORT, keepalive=60)

    threading.Thread(target=_worker, args=(client,), daemon=True).start()

    print(f"[HIDROMET client] connecting to {BROKER_ADDRESS}:{BROKER_PORT} ...")
    print(f"[HIDROMET client] nivel: LV llega en mm → se guarda en m (× {LV_TO_M})")
    client.loop_forever()
