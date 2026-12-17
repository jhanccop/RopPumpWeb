"""
Genera sheets_stations.json a partir del CSV de estaciones exportado del admin de Django
(Estaciones Hidrometeorológicas → Exportar → CSV).

Uso:  python stations_from_csv.py HydroStation-2026-12-17.csv

Conserva de sheets_stations.json (si existe): folder_id, el spreadsheet_id general y, por MAC,
spreadsheet_id / worksheet de cada estación. Se omiten las filas sin MAC.
"""

import csv
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(_HERE, "sheets_stations.json")
DEFAULT_FOLDER = "1OBNV3VMH7Kz2CyWq36JJ0tiltW-Ah4dT"


def _norm_mac(mac):
    return "".join(ch for ch in str(mac or "").upper() if ch.isalnum())


def _num(v):
    v = (v or "").strip()
    return float(v) if v else None


def main(path):
    old = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    old_st = {_norm_mac(s.get("mac")): s for s in old.get("stations", [])}

    stations = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            mac = (row.get("MacAddress") or "").strip()
            if not mac:
                print(f"  omitida (sin MAC): {row.get('StationName')}")
                continue
            st = {
                "mac": mac.upper(),
                "name": row["StationName"].strip(),
                "timesleep": (row.get("TimeSleep") or "15m").strip(),
                "tare": _num(row.get("LevelTare")),
                "rain_mm_per_tip": _num(row.get("RainMmPerTip")) or 0.324,
            }
            prev = old_st.get(_norm_mac(mac), {})
            for k in ("spreadsheet_id", "worksheet"):
                if prev.get(k):
                    st[k] = prev[k]
            stations.append(st)

    cfg = {"folder_id": old.get("folder_id", DEFAULT_FOLDER)}
    if old.get("spreadsheet_id"):
        cfg["spreadsheet_id"] = old["spreadsheet_id"]
    cfg["stations"] = sorted(stations, key=lambda s: s["name"].lower())
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"{OUT}: {len(stations)} estaciones")
    for s in cfg["stations"]:
        print(f"  {s['mac']}  {s['name']:<22} tara={s['tare']}  intervalo={s['timesleep']}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
