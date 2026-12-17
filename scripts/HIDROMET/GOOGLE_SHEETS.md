# Vincular `sheets_client.py` con Google Sheets

`sheets_client.py` escucha las lecturas MQTT de las estaciones HIDROMET y agrega una fila por
lectura en una hoja de Google de cada estación. Para escribir en Drive usa una **cuenta de
servicio** de Google: una cuenta técnica con su propio correo
(`algo@proyecto.iam.gserviceaccount.com`) y una clave JSON. El script entra con esa clave; no
usa tu cuenta personal.

Hay que hacerlo una sola vez. Toma unos 15 minutos.

Carpeta de Drive configurada:
<https://drive.google.com/drive/folders/1OBNV3VMH7Kz2CyWq36JJ0tiltW-Ah4dT>

---

## 1. Crear un proyecto en Google Cloud

1. Entra en <https://console.cloud.google.com/> con la cuenta de Google dueña de la carpeta.
2. Arriba, en el selector de proyectos, elige **Nuevo proyecto**.
3. Nombre: `hidromet-sheets` (o el que prefieras) → **Crear**.
4. Comprueba que el proyecto nuevo quede seleccionado arriba.

No hace falta facturación: las APIs de Sheets y Drive son gratuitas.

## 2. Habilitar las APIs

En **APIs y servicios → Biblioteca**, busca y pulsa **Habilitar** en las dos:

- **Google Sheets API**
- **Google Drive API** (para buscar las hojas dentro de la carpeta)

## 3. Crear la cuenta de servicio

1. Ve a **IAM y administración → Cuentas de servicio → Crear cuenta de servicio**.
2. Nombre: `hidromet-sheets` → **Crear y continuar**.
3. En **Roles**, no asignes ninguno → **Continuar** → **Listo**. Los permisos se dan
   compartiendo la carpeta (paso 5), no con roles del proyecto.
4. Copia el **correo** de la cuenta, por ejemplo
   `hidromet-sheets@hidromet-sheets.iam.gserviceaccount.com`. Lo necesitas en el paso 5.

## 4. Descargar la clave JSON

1. En la lista de cuentas de servicio, abre la que creaste → pestaña **Claves**.
2. **Agregar clave → Crear clave nueva → JSON → Crear**. Se descarga un archivo `.json`.
3. Cámbiale el nombre a `google_credentials.json` y cópialo en el servidor, en:

   ```
   RopPumpWeb/scripts/HIDROMET/google_credentials.json
   ```

   Si prefieres otra ubicación, indícala con la variable de entorno
   `HIDROMET_GOOGLE_CREDENTIALS=/ruta/a/la/clave.json`.
4. Protégela: `chmod 600 scripts/HIDROMET/google_credentials.json`

> **Cuidado:** esta clave da acceso a todo lo que compartas con la cuenta de servicio.
> No la subas al repositorio (ya está en `.gitignore`), no la envíes por correo o chat y
> guarda una copia segura. Si se filtra, bórrala en la pestaña **Claves** y crea otra.

Si Google responde que la creación de claves está bloqueada por una política de la
organización (`iam.disableServiceAccountKeyCreation`), un administrador de Google Workspace
debe permitirla para este proyecto.

## 5. Compartir la carpeta de Drive con la cuenta de servicio

1. Abre la carpeta en Drive → **Compartir**.
2. Pega el correo de la cuenta de servicio (paso 3) y elige **Editor**.
3. Desmarca **Notificar a las personas** (esa cuenta no lee correo) → **Compartir**.

## 6. Crear las hojas de las estaciones

Una cuenta de servicio **no puede crear archivos en "Mi unidad"** porque no tiene espacio de
almacenamiento propio. Drive responde `storageQuotaExceeded`. Por eso las hojas se crean a mano
en la carpeta, una por estación. Al estar dentro de la carpeta compartida, la cuenta de
servicio ya tiene acceso.

En la carpeta: **Nuevo → Hojas de cálculo de Google**, y ponle exactamente este nombre:

| Estación (`name` en `sheets_stations.json`) | Nombre de la hoja |
|---|---|
| Aspero ZAC         | `HIDROMET - Aspero ZAC` |
| Caral ZAC          | `HIDROMET - Caral ZAC` |
| Penico ZAC         | `HIDROMET - Penico ZAC` |
| Puente Caral ZAC   | `HIDROMET - Puente Caral ZAC` |
| San Pedro de Casta | `HIDROMET - San Pedro de Casta` |
| Vichama ZAC        | `HIDROMET - Vichama ZAC` |

Déjalas vacías. La primera vez, el script renombra la pestaña a `Lecturas`, escribe el
encabezado y fija la primera fila.

`python sheets_client.py --check` lista exactamente los nombres que faltan.

**Alternativa con un solo archivo:** crea una sola hoja (por ejemplo `HIDROMET - Lecturas`),
copia su ID de la URL y ponlo como `"spreadsheet_id"` general, junto a `"folder_id"`. El script
crea solo una pestaña por estación, con el nombre de la estación. Las pestañas sí las puede
crear la cuenta de servicio.

Si prefieres otro nombre, abre la hoja y copia su ID de la URL
(`https://docs.google.com/spreadsheets/d/<ID>/edit`) en `"spreadsheet_id"` de la estación.
También puedes usar una sola hoja para todas las estaciones: pon el mismo `spreadsheet_id` en
todas y un `"worksheet"` distinto en cada una (una pestaña por estación).

Si la carpeta está en una **unidad compartida** de Google Workspace, este paso no hace falta:
ahí el script sí puede crear las hojas.

## 7. Instalar dependencias y configurar estaciones

En el servidor, con el entorno virtual del proyecto activo:

```bash
pip install gspread paho-mqtt
```

Genera `scripts/HIDROMET/sheets_stations.json` desde el CSV de estaciones exportado del admin
de Django (Estaciones Hidrometeorológicas → Exportar → CSV):

```bash
cd scripts/HIDROMET
python stations_from_csv.py HydroStation-2026-12-17.csv
```

Vuelve a ejecutarlo cuando agregues o cambies estaciones. Conserva `folder_id` y los
`spreadsheet_id`/`worksheet` ya configurados. También puedes editar el archivo a mano. La plantilla está en
`sheets_stations.example.json`.

```json
{
  "folder_id": "1OBNV3VMH7Kz2CyWq36JJ0tiltW-Ah4dT",
  "stations": [
    {
      "mac": "3C:71:BF:F1:48:90",
      "name": "RIO CARAL",
      "timesleep": "30m",
      "tare": 6.141,
      "rain_mm_per_tip": 0.324
    }
  ]
}
```

| Campo | Para qué sirve |
|---|---|
| `mac` | MAC que envía el equipo (sin importar mayúsculas ni separadores). Los MAC que no estén aquí se ignoran. |
| `name` | Nombre de la estación; define el nombre de la hoja `HIDROMET - <name>`. |
| `timesleep` | Intervalo de lectura (`5m`, `15m`, `30m`, `1h`); se usa para estimar la hora si el equipo manda una fecha imposible. |
| `tare` | Distancia del sensor al fondo del cauce (m). Altura del flujo = tara − LV/1000. `null` si no mide nivel. |
| `rain_mm_per_tip` | mm por vaciada del pluviómetro (0.324 por defecto). |
| `spreadsheet_id` | Opcional: ID de la hoja, si no se busca por nombre. |
| `worksheet` | Opcional: nombre de la pestaña (`Lecturas` por defecto). |

## 8. Verificar la vinculación

```bash
python scripts/HIDROMET/sheets_client.py --check
```

Solo prueba la conexión con Google: no se conecta a MQTT ni escribe lecturas. Si todo está
bien, verás algo así:

```
[sheets] cuenta de servicio: hidromet-sheets@hidromet-sheets.iam.gserviceaccount.com
[sheets] RIO CARAL → https://docs.google.com/spreadsheets/d/... (pestaña 'Lecturas', último RA=None)
[sheets] Vichama ZAC → https://docs.google.com/spreadsheets/d/... (pestaña 'Lecturas', último RA=None)
[sheets] AsperoZAC → https://docs.google.com/spreadsheets/d/... (pestaña 'Lecturas', último RA=None)
[sheets] vinculación OK
```

Abre una de las hojas: debe tener la pestaña `Lecturas` con el encabezado en la fila 1.

## 9. Ejecutarlo de forma permanente

Prueba primero en primer plano:

```bash
python scripts/HIDROMET/sheets_client.py
```

Cuando llegue la siguiente lectura de una estación aparecerá `[hm-data] fila agregada ...` y una
fila nueva en su hoja.

Para que siga corriendo y se reinicie solo, crea un servicio de systemd. Ajusta las rutas y el
usuario:

```ini
# /etc/systemd/system/hidromet-sheets.service
[Unit]
Description=HIDROMET MQTT -> Google Sheets
After=network-online.target
Wants=network-online.target

[Service]
User=www-data
WorkingDirectory=/ruta/a/RopPumpWeb
ExecStart=/ruta/al/venv/bin/python scripts/HIDROMET/sheets_client.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hidromet-sheets
journalctl -u hidromet-sheets -f      # ver la salida
```

El usuario del servicio debe poder leer `google_credentials.json`.

`sheets_client.py` solo escucha. La configuración de los equipos la sigue respondiendo
`client.py`, así que ambos pueden correr a la vez.

---

## Problemas frecuentes

| Mensaje | Causa y solución |
|---|---|
| `no existe la clave de la cuenta de servicio` | Falta `google_credentials.json` en `scripts/HIDROMET/` (paso 4) o la ruta de `HIDROMET_GOOGLE_CREDENTIALS` está mal. |
| `Google Sheets API has not been used in project ... or it is disabled` (403) | Falta habilitar la API indicada (paso 2). Espera 1–2 minutos después de habilitarla. |
| `storageQuotaExceeded` / `No se pudo crear 'HIDROMET - ...'` | La hoja no existe y la cuenta de servicio no puede crearla. Créala a mano con el nombre exacto (paso 6). |
| `PERMISSION_DENIED` / `The caller does not have permission` (403) | La carpeta o la hoja no está compartida como **Editor** con el correo de la cuenta de servicio (paso 5). |
| `SpreadsheetNotFound` / 404 | `spreadsheet_id` incorrecto, o la hoja no está compartida con la cuenta de servicio. |
| `la fila 1 de ... no coincide con el encabezado esperado` | La pestaña ya tenía otros datos. Usa una pestaña vacía o cambia `worksheet`. |
| `API 429: reintento en ...` | Se superó la cuota de escritura (60 por minuto), normalmente cuando un equipo reenvía muchas lecturas pendientes. El script reintenta solo. |
| `unknown MAC: ...` | Esa estación no está en `sheets_stations.json`. |
| `invalid_grant` / `Invalid JWT Signature` | La clave fue borrada en Google Cloud o el reloj del servidor está desfasado. Crea una clave nueva o sincroniza la hora (NTP). |
