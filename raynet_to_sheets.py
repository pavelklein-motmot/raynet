"""
RAYNET CRM → Google Sheets – živá statistika
=============================================
Spuštění:
    python3 raynet_to_sheets.py

Při prvním spuštění vytvoří nový spreadsheet.
Při dalších spuštěních přepíše data (URL zůstává stejná).
"""

import os
import json
import requests
import gspread
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

# ── Konfigurace ──────────────────────────────────────────────────────────────

load_dotenv()
RAYNET_USER = os.getenv("RAYNET_USER")
RAYNET_API_KEY = os.getenv("RAYNET_API_KEY")
RAYNET_INSTANCE = os.getenv("RAYNET_INSTANCE")
BASE_URL = "https://app.raynet.cz/api/v2"

GOOGLE_CREDS_FILE = os.getenv("GOOGLE_CREDENTIALS", "google_credentials.json")
GOOGLE_TOKEN_FILE = Path("google_token.json")

SPREADSHEET_ID_FILE = Path(".spreadsheet_id")
YEARS = [2023, 2024, 2025, 2026]

# ── Mapování custom fields ──────────────────────────────────────────────────

FIELD_MAP = {
    "Datum_posl_87082": "datum_posl_obj",
    "Datum_posl_0e240": "datum_posl_obj_eshop",
    "Castka_pod_3ce29": "castka_posl_obj",
    "Mena_2841b":       "mena",
    "Posledni_o_fd913": "posledni_obj_url",
    "uhrazeno_0675d":   "uhrazeno",
    "Faktura_d377c":    "faktura_url",
    "26__5dc9a":        "obrat_2026",
    "26_ks_bbb1b":      "pocet_obj_2026",
    "Suma_obj_b6fe7":   "obrat_2025",
    "Pocet_obj_3a32b":  "pocet_obj_2025",
    "Suma_obj_223f3":   "obrat_2024",
    "Pocet_obj_289f6":  "pocet_obj_2024",
    "Suma_obj_fbca4":   "obrat_2023",
    "Pocet_obj_89fa9":  "pocet_obj_2023",
    "Sleva_ae3f6":      "sleva_pct",
    "Splatnost__72245": "splatnost_dni",
    "NP_ano_e3006":     "np_ano",
    "ano_dd4b2":        "logo_na_bal",
    "Pocet_tisk_572e7": "pocet_tisk_faktur",
}

# ── RAYNET: stažení dat ─────────────────────────────────────────────────────

def fetch_all_companies() -> list[dict]:
    session = requests.Session()
    session.auth = (RAYNET_USER, RAYNET_API_KEY)
    session.headers.update({"X-Instance-Name": RAYNET_INSTANCE})

    companies = []
    offset = 0
    limit = 1000
    while True:
        print(f"  RAYNET: offset={offset} ...")
        resp = session.get(f"{BASE_URL}/company/", params={"offset": offset, "limit": limit})
        resp.raise_for_status()
        data = resp.json()
        batch = data.get("data", [])
        if not batch:
            break
        companies.extend(batch)
        if offset + limit >= data.get("totalCount", 0):
            break
        offset += limit
    print(f"  -> {len(companies)} firem\n")
    return companies


def build_dataframe(companies: list[dict]) -> pd.DataFrame:
    rows = []
    for c in companies:
        row = {
            "id": c.get("id"),
            "name": c.get("name"),
            "rating": c.get("rating"),
            "state": c.get("state"),
            "owner": (c.get("owner") or {}).get("fullName"),
            "category": (c.get("category") or {}).get("value"),
        }
        cf = c.get("customFields") or {}
        for raw_key, nice_key in FIELD_MAP.items():
            row[nice_key] = cf.get(raw_key)
        rows.append(row)

    df = pd.DataFrame(rows)
    for y in YEARS:
        df[f"obrat_{y}"] = pd.to_numeric(df[f"obrat_{y}"], errors="coerce").fillna(0)
        df[f"pocet_obj_{y}"] = pd.to_numeric(df[f"pocet_obj_{y}"], errors="coerce").fillna(0)
    df["castka_posl_obj"] = pd.to_numeric(df["castka_posl_obj"], errors="coerce")
    df["sleva_pct"] = pd.to_numeric(df["sleva_pct"], errors="coerce")
    df["splatnost_dni"] = pd.to_numeric(df["splatnost_dni"], errors="coerce")
    df["datum_posl_obj"] = pd.to_datetime(df["datum_posl_obj"], errors="coerce")
    df["datum_posl_obj_eshop"] = pd.to_datetime(df["datum_posl_obj_eshop"], errors="coerce")

    df["obrat_celkem"] = sum(df[f"obrat_{y}"] for y in YEARS)
    df["obj_celkem"] = sum(df[f"pocet_obj_{y}"] for y in YEARS)
    df["avg_obj_hodnota"] = (df["obrat_celkem"] / df["obj_celkem"]).replace([np.inf, -np.inf], np.nan)
    df["aktivni"] = df["obrat_celkem"] > 0

    return df

# ── Google Sheets: připojení ─────────────────────────────────────────────────

def get_gspread_client():
    """OAuth přihlášení – při prvním spuštění otevře prohlížeč."""
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    creds = None
    if GOOGLE_TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(GOOGLE_TOKEN_FILE), scopes)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            from google.auth.transport.requests import Request
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(GOOGLE_CREDS_FILE, scopes)
            creds = flow.run_local_server(port=0)
        # Uložit token pro příště
        with open(GOOGLE_TOKEN_FILE, "w") as f:
            f.write(creds.to_json())
        print("  Google autentizace uložena (příště se ptát nebude).")

    return gspread.authorize(creds)


def get_or_create_spreadsheet(gc):
    """Vrátí existující nebo vytvoří nový spreadsheet."""
    if SPREADSHEET_ID_FILE.exists():
        sid = SPREADSHEET_ID_FILE.read_text().strip()
        try:
            sh = gc.open_by_key(sid)
            print(f"  Spreadsheet nalezen: {sh.url}")
            return sh
        except gspread.exceptions.SpreadsheetNotFound:
            pass

    sh = gc.create("MOTMOT – RAYNET Statistika")
    SPREADSHEET_ID_FILE.write_text(sh.id)
    print(f"  Nový spreadsheet: {sh.url}")
    return sh


def ensure_sheet(spreadsheet, title, rows=1000, cols=26):
    """Vrátí list podle názvu, vytvoří ho pokud neexistuje."""
    try:
        ws = spreadsheet.worksheet(title)
    except gspread.exceptions.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=title, rows=rows, cols=cols)
    return ws


def write_sheet(ws, header: list, data: list[list]):
    """Přepíše celý list: smaže + zapíše header + data."""
    ws.clear()
    all_rows = [header] + data
    ws.update(range_name="A1", values=all_rows, value_input_option="USER_ENTERED")


def safe_val(v):
    """Převede hodnotu na JSON-kompatibilní typ pro Google Sheets."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return ""
    if isinstance(v, (pd.Timestamp, datetime)):
        if pd.isna(v):
            return ""
        return v.strftime("%Y-%m-%d")
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return round(float(v), 2)
    if isinstance(v, bool):
        return v
    return v

# ── Tvorba listů ────────────────────────────────────────────────────────────

def sheet_dashboard(sh, df: pd.DataFrame):
    """List 1: Dashboard – souhrnné metriky."""
    ws = ensure_sheet(sh, "Dashboard")
    act = df[df["aktivni"]]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    rows = [
        ["MOTMOT – RAYNET Dashboard", "", "", f"Aktualizace: {now}"],
        [],
        ["SOUHRN"],
        ["Celkem firem v CRM", len(df)],
        ["Aktivních firem (2023–2026)", len(act)],
        [],
        ["ROK", "Obrat (Kč)", "Aktivní firmy", "Objednávky", "Avg objednávka"],
    ]
    for y in YEARS:
        obrat = df[f"obrat_{y}"].sum()
        firmy = (df[f"obrat_{y}"] > 0).sum()
        obj = df[f"pocet_obj_{y}"].sum()
        avg = round(obrat / obj, 0) if obj > 0 else 0
        rows.append([y, round(obrat, 2), int(firmy), int(obj), avg])

    # Meziroční růst
    rows += [[], ["MEZIROČNÍ RŮST", "Celkový obrat %", "Medián firem %", "Firem roste", "Firem klesá"]]
    for y1, y2 in zip(YEARS[:-1], YEARS[1:]):
        total_prev = df[f"obrat_{y1}"].sum()
        total_curr = df[f"obrat_{y2}"].sum()
        pct_total = round((total_curr / total_prev - 1) * 100, 1) if total_prev > 0 else 0

        prev_s = act[f"obrat_{y1}"]
        curr_s = act[f"obrat_{y2}"]
        growth = ((curr_s - prev_s) / prev_s.replace(0, np.nan) * 100).dropna()
        median_g = round(growth.median(), 1)
        up = int((growth > 0).sum())
        down = int((growth < 0).sum())
        rows.append([f"{y1} → {y2}", pct_total, median_g, up, down])

    # Retence
    rows += [[], ["RETENCE / CHURN", "Udržení", "Churn", "Noví"]]
    for y1, y2 in zip(YEARS[:-1], YEARS[1:]):
        s1 = set(df[df[f"obrat_{y1}"] > 0]["id"])
        s2 = set(df[df[f"obrat_{y2}"] > 0]["id"])
        rows.append([f"{y1} → {y2}", len(s1 & s2), len(s1 - s2), len(s2 - s1)])

    # Distribuce obratu
    rows += [[], ["DISTRIBUCE OBRATU 2025 (aktivní firmy)"]]
    s25 = act["obrat_2025"][act["obrat_2025"] > 0]
    if not s25.empty:
        rows += [
            ["Průměr", round(s25.mean(), 0)],
            ["Medián", round(s25.median(), 0)],
            ["Min", round(s25.min(), 0)],
            ["Max", round(s25.max(), 0)],
            ["Top 10% tvoří % obratu",
             round(s25.nlargest(max(1, int(len(s25)*0.1))).sum() / s25.sum() * 100, 1)],
        ]

    ws.clear()
    ws.update(range_name="A1", values=rows, value_input_option="USER_ENTERED")

    # Formátování - tučný nadpis
    ws.format("A1", {"textFormat": {"bold": True, "fontSize": 14}})
    ws.format("A3", {"textFormat": {"bold": True, "fontSize": 12}})
    ws.format("A7:E7", {"textFormat": {"bold": True}})


def sheet_firmy(sh, df: pd.DataFrame):
    """List 2: Všechny aktivní firmy s obraty."""
    ws = ensure_sheet(sh, "Firmy – obraty", rows=max(1000, len(df) + 10), cols=20)

    act = df[df["aktivni"]].sort_values("obrat_2025", ascending=False).copy()

    header = [
        "Firma", "Rating", "Vlastník",
        "Obrat 2023", "Obj 2023",
        "Obrat 2024", "Obj 2024",
        "Obrat 2025", "Obj 2025",
        "Obrat 2026", "Obj 2026",
        "Obrat celkem", "Obj celkem", "Avg hodnota obj",
        "Datum posl. obj.", "Částka posl. obj.",
        "Sleva %", "Splatnost dní", "Uhrazeno",
    ]
    data = []
    for _, r in act.iterrows():
        data.append([
            safe_val(r["name"]), safe_val(r["rating"]), safe_val(r["owner"]),
            safe_val(r["obrat_2023"]), safe_val(r["pocet_obj_2023"]),
            safe_val(r["obrat_2024"]), safe_val(r["pocet_obj_2024"]),
            safe_val(r["obrat_2025"]), safe_val(r["pocet_obj_2025"]),
            safe_val(r["obrat_2026"]), safe_val(r["pocet_obj_2026"]),
            safe_val(r["obrat_celkem"]), safe_val(r["obj_celkem"]),
            safe_val(r["avg_obj_hodnota"]),
            safe_val(r["datum_posl_obj"]), safe_val(r["castka_posl_obj"]),
            safe_val(r["sleva_pct"]), safe_val(r["splatnost_dni"]),
            safe_val(r["uhrazeno"]),
        ])

    write_sheet(ws, header, data)
    ws.format("A1:S1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)

    # Formát Kč: D (Obrat 2023), F, H, J (obraty), L (celkem), N (avg), P (částka posl.)
    row_count = len(data) + 1
    czk_fmt = {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.00 \"Kč\""}}
    for col in ["D", "F", "H", "J", "L", "N", "P"]:
        ws.format(f"{col}2:{col}{row_count}", czk_fmt)


def sheet_rating(sh, df: pd.DataFrame):
    """List 3: Segmentace podle ratingu."""
    ws = ensure_sheet(sh, "Podle ratingu")
    act = df[df["aktivni"]]

    header = ["Rating", "Firem", "Obrat 2023", "Obrat 2024", "Obrat 2025", "Obrat 2026",
              "Avg obrat 2025", "Avg sleva %"]
    data = []
    for rating, g in act.groupby("rating"):
        data.append([
            rating, len(g),
            round(g["obrat_2023"].sum(), 0),
            round(g["obrat_2024"].sum(), 0),
            round(g["obrat_2025"].sum(), 0),
            round(g["obrat_2026"].sum(), 0),
            round(g["obrat_2025"].mean(), 0),
            round(g["sleva_pct"].mean(), 1) if g["sleva_pct"].notna().any() else "",
        ])
    data.sort(key=lambda x: x[4], reverse=True)

    write_sheet(ws, header, data)
    ws.format("A1:H1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)


def sheet_obchodnici(sh, df: pd.DataFrame):
    """List 4: Segmentace podle obchodníka."""
    ws = ensure_sheet(sh, "Podle obchodníka")
    act = df[df["aktivni"]]

    header = ["Obchodník", "Firem", "Obrat 2023", "Obrat 2024", "Obrat 2025", "Obrat 2026",
              "Avg obrat 2025", "Top firma"]
    data = []
    for owner, g in act.groupby("owner"):
        top = g.nlargest(1, "obrat_2025")
        data.append([
            owner, len(g),
            round(g["obrat_2023"].sum(), 0),
            round(g["obrat_2024"].sum(), 0),
            round(g["obrat_2025"].sum(), 0),
            round(g["obrat_2026"].sum(), 0),
            round(g["obrat_2025"].mean(), 0),
            top.iloc[0]["name"] if len(top) > 0 else "",
        ])
    data.sort(key=lambda x: x[4], reverse=True)

    write_sheet(ws, header, data)
    ws.format("A1:H1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)


def sheet_churn(sh, df: pd.DataFrame):
    """List 5: Churn analýza – kdo přestal objednávat."""
    ws = ensure_sheet(sh, "Churn 2025→2026", rows=1000, cols=10)

    had_2025 = df[df["obrat_2025"] > 0]
    churned = had_2025[had_2025["obrat_2026"] == 0].sort_values("obrat_2025", ascending=False)

    header = ["Firma", "Rating", "Vlastník", "Obrat 2023", "Obrat 2024", "Obrat 2025",
              "Datum posl. obj.", "Sleva %"]
    data = []
    for _, r in churned.iterrows():
        data.append([
            safe_val(r["name"]), safe_val(r["rating"]), safe_val(r["owner"]),
            safe_val(r["obrat_2023"]), safe_val(r["obrat_2024"]), safe_val(r["obrat_2025"]),
            safe_val(r["datum_posl_obj"]), safe_val(r["sleva_pct"]),
        ])

    write_sheet(ws, header, data)
    ws.format("A1:H1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)


def sheet_top_growth(sh, df: pd.DataFrame):
    """List 6: Firmy s největším růstem a poklesem."""
    ws = ensure_sheet(sh, "Růst a pokles")
    act = df[df["aktivni"]].copy()

    prev = act["obrat_2024"]
    curr = act["obrat_2025"]
    act["rust_pct"] = ((curr - prev) / prev.replace(0, np.nan) * 100)
    act["rust_abs"] = curr - prev

    valid = act[act["rust_pct"].notna() & (act["obrat_2024"] > 1000)]

    header = ["Firma", "Rating", "Vlastník", "Obrat 2024", "Obrat 2025",
              "Změna Kč", "Změna %"]

    # Top rostoucí
    rows = [["TOP 15 ROSTOUCÍ (2024→2025)"], header]
    for _, r in valid.nlargest(15, "rust_abs").iterrows():
        rows.append([
            safe_val(r["name"]), safe_val(r["rating"]), safe_val(r["owner"]),
            safe_val(r["obrat_2024"]), safe_val(r["obrat_2025"]),
            round(float(r["rust_abs"]), 0), round(float(r["rust_pct"]), 1),
        ])

    rows += [[], ["TOP 15 KLESAJÍCÍ (2024→2025)"], header]
    for _, r in valid.nsmallest(15, "rust_abs").iterrows():
        rows.append([
            safe_val(r["name"]), safe_val(r["rating"]), safe_val(r["owner"]),
            safe_val(r["obrat_2024"]), safe_val(r["obrat_2025"]),
            round(float(r["rust_abs"]), 0), round(float(r["rust_pct"]), 1),
        ])

    ws.clear()
    ws.update(range_name="A1", values=rows, value_input_option="USER_ENTERED")
    ws.format("A1", {"textFormat": {"bold": True, "fontSize": 12}})
    ws.format("A2:G2", {"textFormat": {"bold": True}})


def sheet_neaktivni(sh, df: pd.DataFrame):
    """List 7: Firmy, které neobjednaly > 180 dní."""
    ws = ensure_sheet(sh, "Neaktivní (>180 dní)", rows=1000, cols=10)

    act = df[df["aktivni"]].copy()
    act["dnu_od_obj"] = (pd.Timestamp.now() - act["datum_posl_obj"]).dt.days
    neakt = act[act["dnu_od_obj"] > 180].sort_values("obrat_celkem", ascending=False)

    header = ["Firma", "Rating", "Vlastník", "Dní od obj.", "Datum posl. obj.",
              "Obrat 2024", "Obrat 2025", "Obrat celkem", "Sleva %"]
    data = []
    for _, r in neakt.iterrows():
        data.append([
            safe_val(r["name"]), safe_val(r["rating"]), safe_val(r["owner"]),
            safe_val(r["dnu_od_obj"]), safe_val(r["datum_posl_obj"]),
            safe_val(r["obrat_2024"]), safe_val(r["obrat_2025"]),
            safe_val(r["obrat_celkem"]), safe_val(r["sleva_pct"]),
        ])

    write_sheet(ws, header, data)
    ws.format("A1:I1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)


def sheet_objednavkovy_radar(sh, df: pd.DataFrame):
    """
    List 8: Objednávkový radar – živý přehled aktivity zákazníků.
    Sloupec "Dní od obj." se počítá formulí =TODAY()-datum, takže je VŽDY aktuální.

    Segmenty:
      OK (< 25 dní)          – objednal nedávno, vše v pořádku
      BRZY OBJEDNAT (25–35)  – blíží se měsíc, ideální čas oslovit
      ZTRÁCÍME (35–60)       – přesáhl měsíční cyklus, nutné kontaktovat
      SPÍCÍ (60–120)         – dlouho neobjednal, hrozí odchod
      ZTRACENÝ (120+)        – pravděpodobně odešel
    """
    ws = ensure_sheet(sh, "Objednávkový radar", rows=max(1000, len(df) + 10), cols=15)

    act = df[df["aktivni"]].copy()
    act = act[act["datum_posl_obj"].notna()].copy()
    act = act.sort_values("datum_posl_obj", ascending=True)  # nejstarší nahoře = nejurgetnější

    header = [
        "Firma", "Vlastník", "Rating",
        "Datum posl. obj.", "Dní od obj.", "Status",
        "Částka posl. obj.", "Obrat 2025", "Obrat 2026",
        "Obj celkem (ks)", "Avg hodnota obj.", "Sleva %",
        "Trend",
    ]

    data = []
    for i, (_, r) in enumerate(act.iterrows()):
        row_num = i + 2  # řádek v sheetu (1=header)
        datum_cell = f"D{row_num}"
        dni_formula = f'=IF({datum_cell}="";"";TODAY()-DATEVALUE({datum_cell}))'

        # Status formule – automaticky se přepočítá každý den
        status_formula = (
            f'=IF(E{row_num}="";"";'
            f'IF(E{row_num}<25;"OK";'
            f'IF(E{row_num}<35;"BRZY OBJEDNAT";'
            f'IF(E{row_num}<60;"ZTRÁCÍME";'
            f'IF(E{row_num}<120;"SPÍCÍ";"ZTRACENÝ")))))'
        )

        # Trend: porovnání obratu 2026 vs 2025 (poměrně k uplynulé části roku)
        o25 = r["obrat_2025"] if not pd.isna(r["obrat_2025"]) else 0
        o26 = r["obrat_2026"] if not pd.isna(r["obrat_2026"]) else 0
        if o25 > 0:
            # Kolik % roku 2026 uplynulo (cca)
            day_of_year = datetime.now().timetuple().tm_yday
            projected_26 = o26 / max(day_of_year / 365, 0.01)
            if projected_26 > o25 * 1.1:
                trend = "rostoucí"
            elif projected_26 < o25 * 0.7:
                trend = "klesající"
            else:
                trend = "stabilní"
        elif o26 > 0:
            trend = "nový v 2026"
        else:
            trend = "neobjednal 2026"

        data.append([
            safe_val(r["name"]),
            safe_val(r["owner"]),
            safe_val(r["rating"]),
            safe_val(r["datum_posl_obj"]),
            dni_formula,
            status_formula,
            safe_val(r["castka_posl_obj"]),
            safe_val(r["obrat_2025"]),
            safe_val(r["obrat_2026"]),
            safe_val(r["obj_celkem"]),
            safe_val(r["avg_obj_hodnota"]),
            safe_val(r["sleva_pct"]),
            trend,
        ])

    write_sheet(ws, header, data)
    ws.format("A1:M1", {"textFormat": {"bold": True}})
    ws.freeze(rows=1)

    row_count = len(data) + 1

    # Formát: sloupec E (Dní od obj.) jako celé číslo
    ws.format(f"E2:E{row_count}", {"numberFormat": {"type": "NUMBER", "pattern": "0"}})

    # Podmíněné formátování – barevné statusy
    rules = [
        # OK = zelená
        {
            "range": {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": row_count,
                      "startColumnIndex": 5, "endColumnIndex": 6},
            "booleanRule": {
                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": "OK"}]},
                "format": {"backgroundColor": {"red": 0.72, "green": 0.88, "blue": 0.72}}
            }
        },
        # BRZY OBJEDNAT = žlutá
        {
            "range": {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": row_count,
                      "startColumnIndex": 5, "endColumnIndex": 6},
            "booleanRule": {
                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": "BRZY OBJEDNAT"}]},
                "format": {"backgroundColor": {"red": 1.0, "green": 0.95, "blue": 0.6}}
            }
        },
        # ZTRÁCÍME = oranžová
        {
            "range": {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": row_count,
                      "startColumnIndex": 5, "endColumnIndex": 6},
            "booleanRule": {
                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": "ZTRÁCÍME"}]},
                "format": {"backgroundColor": {"red": 1.0, "green": 0.8, "blue": 0.4}}
            }
        },
        # SPÍCÍ = červená světlá
        {
            "range": {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": row_count,
                      "startColumnIndex": 5, "endColumnIndex": 6},
            "booleanRule": {
                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": "SPÍCÍ"}]},
                "format": {"backgroundColor": {"red": 0.96, "green": 0.6, "blue": 0.6}}
            }
        },
        # ZTRACENÝ = červená tmavá
        {
            "range": {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": row_count,
                      "startColumnIndex": 5, "endColumnIndex": 6},
            "booleanRule": {
                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": "ZTRACENÝ"}]},
                "format": {"backgroundColor": {"red": 0.86, "green": 0.35, "blue": 0.35},
                           "textFormat": {"foregroundColor": {"red": 1, "green": 1, "blue": 1}}}
            }
        },
    ]

    # Formát Kč pro sloupce: G (Částka posl. obj.), H (Obrat 2025), I (Obrat 2026), K (Avg hodnota)
    czk_format = {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.00 \"Kč\""}}
    czk_ranges = "G2:G{r},H2:H{r},I2:I{r},K2:K{r}".format(r=row_count)
    for rng in czk_ranges.split(","):
        ws.format(rng, czk_format)

    body = {
        "requests": [
            {"addConditionalFormatRule": {"rule": {"ranges": [r["range"]], "booleanRule": r["booleanRule"]}, "index": i}}
            for i, r in enumerate(rules)
        ]
    }
    sh.batch_update(body)

    # Souhrn nahoře v novém listu
    ws_summary = ensure_sheet(sh, "Radar – souhrn", rows=20, cols=6)
    summary_rows = [
        ["OBJEDNÁVKOVÝ RADAR – SOUHRN", "", "", f"Aktualizace dat: {datetime.now().strftime('%Y-%m-%d %H:%M')}"],
        ["(Sloupec 'Dní od obj.' se přepočítává automaticky každý den)"],
        [],
        ["Status", "Popis", "Firem", "Obrat 2025", "Akce"],
    ]

    # Spočítáme aktuální stav
    act["dnu"] = (pd.Timestamp.now() - act["datum_posl_obj"]).dt.days
    segments = [
        ("OK", "< 25 dní", act["dnu"] < 25, "Vše OK, objednal nedávno"),
        ("BRZY OBJEDNAT", "25–35 dní", (act["dnu"] >= 25) & (act["dnu"] < 35), "Oslovit – blíží se měsíc"),
        ("ZTRÁCÍME", "35–60 dní", (act["dnu"] >= 35) & (act["dnu"] < 60), "Volat! Přesáhl měsíční cyklus"),
        ("SPÍCÍ", "60–120 dní", (act["dnu"] >= 60) & (act["dnu"] < 120), "Urgentní kontakt, hrozí odchod"),
        ("ZTRACENÝ", "120+ dní", act["dnu"] >= 120, "Win-back kampaň nebo odpis"),
    ]

    for label, desc, mask, action in segments:
        subset = act[mask]
        summary_rows.append([
            label, desc, len(subset),
            round(subset["obrat_2025"].sum(), 0), action
        ])

    summary_rows += [
        [],
        ["CELKEM aktivních", "", len(act), round(act["obrat_2025"].sum(), 0)],
        [],
        ["TIP: Filtruj list 'Objednávkový radar' podle sloupce Status nebo Vlastník."],
        ["Dny od objednávky se přepočítávají AUTOMATICKY každý den díky formuli =TODAY()."],
    ]

    ws_summary.clear()
    ws_summary.update(range_name="A1", values=summary_rows, value_input_option="USER_ENTERED")
    ws_summary.format("A1", {"textFormat": {"bold": True, "fontSize": 14}})
    ws_summary.format("A4:E4", {"textFormat": {"bold": True}})


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("MOTMOT – RAYNET → Google Sheets")
    print("=" * 60)

    print("\n[1/4] Stahuji data z RAYNETu...")
    companies = fetch_all_companies()

    print("[2/4] Zpracovávám...")
    df = build_dataframe(companies)
    act_count = df["aktivni"].sum()
    print(f"  {len(df)} firem, {act_count} aktivních\n")

    print("[3/4] Připojuji se ke Google Sheets...")
    gc = get_gspread_client()
    sh = get_or_create_spreadsheet(gc)

    # Smazat výchozí prázdný list (pokud existuje)
    try:
        default = sh.worksheet("Sheet1")
        if len(sh.worksheets()) > 1:
            sh.del_worksheet(default)
    except gspread.exceptions.WorksheetNotFound:
        pass

    print("[4/4] Nahrávám data do listů...")

    print("  → Dashboard")
    sheet_dashboard(sh, df)

    print("  → Firmy – obraty")
    sheet_firmy(sh, df)

    print("  → Podle ratingu")
    sheet_rating(sh, df)

    print("  → Podle obchodníka")
    sheet_obchodnici(sh, df)

    print("  → Churn 2025→2026")
    sheet_churn(sh, df)

    print("  → Růst a pokles")
    sheet_top_growth(sh, df)

    print("  → Neaktivní (>180 dní)")
    sheet_neaktivni(sh, df)

    print("  → Objednávkový radar")
    sheet_objednavkovy_radar(sh, df)

    print(f"\n{'=' * 60}")
    print(f"HOTOVO!")
    print(f"  Google Sheet: {sh.url}")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
