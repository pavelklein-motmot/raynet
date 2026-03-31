"""
MOTMOT – Kompletní analytický dashboard v2
============================================
python3 faktury_dashboard.py
"""

import os, json, glob, re, requests
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime
from typing import Optional
from lxml import etree
from dotenv import load_dotenv
import webbrowser

load_dotenv()
FAKTURY_DIR = Path("faktury")
OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)

MOTMOT_ICO = "05824885"  # vyloučit z analýz

# ══════════════════════════════════════════════════════════════════════════════
# PARSE XML
# ══════════════════════════════════════════════════════════════════════════════

def parse_invoice(fv) -> Optional[dict]:
    ico = (fv.findtext(".//DodOdb/ICO") or "").strip()
    if not ico:
        return None
    celkem = float(fv.findtext("Celkem") or 0)
    souhrn = fv.find("SouhrnDPH")
    zl = float(souhrn.findtext("Zaklad5") or 0) if souhrn is not None else 0
    zh = float(souhrn.findtext("Zaklad22") or 0) if souhrn is not None else 0
    z0 = float(souhrn.findtext("Zaklad0") or 0) if souhrn is not None else 0
    dl = float(souhrn.findtext("DPH5") or 0) if souhrn is not None else 0
    dh = float(souhrn.findtext("DPH22") or 0) if souhrn is not None else 0

    polozky = []
    for pol in fv.findall(".//Polozka"):
        cena = float(pol.findtext("Cena") or 0)
        pocet = float(pol.findtext("PocetMJ") or 0)
        sdph = pol.find("SouhrnDPH")
        zaklad = float(sdph.findtext("Zaklad") or 0) if sdph is not None else cena * pocet
        if cena == 0 and pocet <= 1:
            continue
        polozky.append({
            "nazev": pol.findtext("Popis") or "",
            "pocet": pocet,
            "cena_bez_dph": cena,
            "zaklad": zaklad,
        })

    return {
        "doklad": fv.findtext("Doklad") or "",
        "vystaveno": fv.findtext("Vystaveno") or "",
        "splatno": fv.findtext("Splatno") or "",
        "celkem_s_dph": celkem,
        "zaklad_bez_dph": zl + zh + z0,
        "dph_celkem": dl + dh,
        "dobropis": (fv.findtext("Dobropis") or "0") != "0",
        "ico": ico,
        "nazev_firmy": (fv.findtext(".//DodOdb/ObchNazev") or fv.findtext(".//DodOdb/Nazev") or "").strip(),
        "mesto": (fv.findtext(".//DodOdb/ObchAdresa/Misto") or "").strip(),
        "dic": (fv.findtext(".//DodOdb/DIC") or "").strip(),
        "polozky": polozky,
    }


def parse_all_xmls():
    all_inv = []
    for f in sorted(glob.glob(str(FAKTURY_DIR / "*.xml"))):
        print(f"  {Path(f).name}")
        parser = etree.XMLParser(recover=True)
        tree = etree.parse(f, parser)
        for fv in tree.getroot().findall(".//FaktVyd"):
            inv = parse_invoice(fv)
            if inv and inv["ico"] != MOTMOT_ICO:
                all_inv.append(inv)
    print(f"  → {len(all_inv)} faktur (bez MOTMOT Company)\n")
    return all_inv


# ══════════════════════════════════════════════════════════════════════════════
# RAYNET
# ══════════════════════════════════════════════════════════════════════════════

FIELD_MAP = {
    "Datum_posl_87082": "datum_posl_obj",
    "Datum_posl_0e240": "datum_posl_obj_eshop",
    "Castka_pod_3ce29": "castka_posl_obj",
    "Mena_2841b": "mena",
    "uhrazeno_0675d": "uhrazeno",
    "26__5dc9a": "rn_obrat_2026",
    "26_ks_bbb1b": "rn_pocet_obj_2026",
    "Suma_obj_b6fe7": "rn_obrat_2025",
    "Pocet_obj_3a32b": "rn_pocet_obj_2025",
    "Suma_obj_223f3": "rn_obrat_2024",
    "Pocet_obj_289f6": "rn_pocet_obj_2024",
    "Suma_obj_fbca4": "rn_obrat_2023",
    "Pocet_obj_89fa9": "rn_pocet_obj_2023",
    "Sleva_ae3f6": "sleva_pct",
    "Splatnost__72245": "splatnost_dni",
    "NP_ano_e3006": "np_ano",
    "ano_dd4b2": "logo_na_bal",
}


def fetch_raynet():
    session = requests.Session()
    session.auth = (os.getenv("RAYNET_USER"), os.getenv("RAYNET_API_KEY"))
    session.headers.update({"X-Instance-Name": os.getenv("RAYNET_INSTANCE")})
    companies, offset = [], 0
    while True:
        print(f"  RAYNET offset={offset}")
        r = session.get("https://app.raynet.cz/api/v2/company/", params={"offset": offset, "limit": 1000})
        r.raise_for_status()
        d = r.json()
        batch = d.get("data", [])
        if not batch:
            break
        companies.extend(batch)
        if offset + 1000 >= d.get("totalCount", 0):
            break
        offset += 1000
    print(f"  → {len(companies)} firem\n")
    return companies


def build_raynet_df(companies):
    rows = []
    for c in companies:
        ico = str(c.get("regNumber") or "").strip()
        if not ico or ico == MOTMOT_ICO:
            continue
        row = {
            "ico": ico,
            "raynet_id": c.get("id"),
            "raynet_name": c.get("name"),
            "rating": c.get("rating"),
            "state": c.get("state"),
            "owner": (c.get("owner") or {}).get("fullName"),
            "category": (c.get("category") or {}).get("value"),
        }
        cf = c.get("customFields") or {}
        for raw_key, nice_key in FIELD_MAP.items():
            row[nice_key] = cf.get(raw_key)
        rows.append(row)

    rn = pd.DataFrame(rows)
    for col in ["rn_obrat_2023", "rn_obrat_2024", "rn_obrat_2025", "rn_obrat_2026",
                 "rn_pocet_obj_2023", "rn_pocet_obj_2024", "rn_pocet_obj_2025", "rn_pocet_obj_2026",
                 "sleva_pct", "splatnost_dni", "castka_posl_obj"]:
        if col in rn.columns:
            rn[col] = pd.to_numeric(rn[col], errors="coerce")
    for col in ["datum_posl_obj", "datum_posl_obj_eshop"]:
        if col in rn.columns:
            rn[col] = pd.to_datetime(rn[col], errors="coerce")
    return rn


# ══════════════════════════════════════════════════════════════════════════════
# PRODUCT WEIGHT PARSING
# ══════════════════════════════════════════════════════════════════════════════

def extract_weight_kg(name):
    """Extrahuje gramáž z názvu produktu a vrací kg. None pokud nenajde."""
    # "1 Kg" / "3 kg" / "5 kg"
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*[Kk]g\b', name)
    if m:
        return float(m.group(1).replace(",", "."))
    # "1000g" / "300g" / "150 g" / "100% ARABICA, 300 g"
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*g\b', name)
    if m:
        val = float(m.group(1).replace(",", "."))
        if val >= 10:  # avoid matching weird stuff; grams are >= 50 typically
            return val / 1000.0
    return None


def normalize_product_name(name):
    """Odstraní gramáž a normalizuje název pro seskupení."""
    # Remove weight suffix
    n = re.sub(r',?\s*\d+(?:[.,]\d+)?\s*[Kk]g\b', '', name)
    n = re.sub(r',?\s*\d+(?:[.,]\d+)?\s*g\b', '', n)
    # Remove "100% ARABICA" etc
    n = re.sub(r'\s*100%\s*ARABICA', '', n)
    n = re.sub(r'\s*směs\s*ARABICA\s*ROBUSTA', '', n)
    # Clean up
    n = re.sub(r'\s+', ' ', n).strip().rstrip(',').strip()
    return n


def is_coffee_product(name):
    """Detekuje zda jde o kávový produkt (má gramáž a není příslušenství)."""
    lower = name.lower()
    # Non-coffee with grams: sirup, čokoláda, ořechy, cascara, filtry
    non_coffee = ["sirup", "čokolád", "chocolate", "oříš", "ořech", "filtr",
                  "cascara", "honey", "evořišk", "mandle", "arašíd"]
    for nc in non_coffee:
        if nc in lower:
            return False
    return extract_weight_kg(name) is not None


# ══════════════════════════════════════════════════════════════════════════════
# BUILD DATA
# ══════════════════════════════════════════════════════════════════════════════

def build_data(invoices, rn_df):
    df = pd.DataFrame(invoices)
    df["vystaveno"] = pd.to_datetime(df["vystaveno"], errors="coerce")
    df["splatno"] = pd.to_datetime(df["splatno"], errors="coerce")
    df["rok"] = df["vystaveno"].dt.year
    df["mesic"] = df["vystaveno"].dt.month
    df["kvartal"] = df["vystaveno"].dt.quarter
    df["rok_mesic"] = df["vystaveno"].dt.to_period("M").astype(str)
    df["rok_kvartal"] = df["vystaveno"].apply(lambda x: f"{x.year} Q{x.quarter}" if pd.notna(x) else "")

    # Merge RAYNET
    merged = df.merge(rn_df, on="ico", how="left", suffixes=("", "_rn"))
    merged["v_raynetu"] = merged["raynet_id"].notna()

    # Items
    items = []
    for _, row in merged.iterrows():
        for pol in row["polozky"]:
            weight = extract_weight_kg(pol["nazev"])
            is_coffee = is_coffee_product(pol["nazev"])
            items.append({
                "doklad": row["doklad"],
                "vystaveno": row["vystaveno"],
                "rok": row["rok"],
                "mesic": row["mesic"],
                "kvartal": row["kvartal"],
                "rok_mesic": row["rok_mesic"],
                "rok_kvartal": row["rok_kvartal"],
                "ico": row["ico"],
                "nazev_firmy": row["nazev_firmy"],
                "owner": row.get("owner"),
                "polozka": pol["nazev"],
                "polozka_norm": normalize_product_name(pol["nazev"]),
                "pocet": pol["pocet"],
                "cena_bez_dph": pol["cena_bez_dph"],
                "zaklad": pol["zaklad"],
                "weight_kg": weight,
                "total_kg": weight * pol["pocet"] if weight else None,
                "is_coffee": is_coffee,
            })
    df_items = pd.DataFrame(items)

    return merged, df_items


# ══════════════════════════════════════════════════════════════════════════════
# RFM
# ══════════════════════════════════════════════════════════════════════════════

def compute_rfm(df):
    now = pd.Timestamp.now()
    fakt = df[~df["dobropis"]].copy()
    rfm = fakt.groupby(["ico", "nazev_firmy"]).agg(
        recency_days=("vystaveno", lambda x: (now - x.max()).days),
        frequency=("doklad", "count"),
        monetary=("celkem_s_dph", "sum"),
        first_invoice=("vystaveno", "min"),
        last_invoice=("vystaveno", "max"),
        avg_invoice=("celkem_s_dph", "mean"),
        owner=("owner", "first"),
        rating=("rating", "first"),
    ).reset_index()

    for col, asc in [("recency_days", True), ("frequency", False), ("monetary", False)]:
        key = col[0].upper() + "_score"
        rfm[key] = pd.qcut(rfm[col].rank(method="first", ascending=asc), q=5, labels=[1,2,3,4,5]).astype(int)

    rfm["RFM_total"] = rfm["R_score"] + rfm["F_score"] + rfm["M_score"]

    def segment(row):
        r, f, m = row["R_score"], row["F_score"], row["M_score"]
        if r >= 4 and f >= 4 and m >= 4: return "VIP / Šampioni"
        elif r >= 4 and f >= 3: return "Loajální"
        elif r >= 4 and f <= 2: return "Noví / Slibní"
        elif r == 3 and f >= 3: return "Potenciální loajální"
        elif r <= 2 and f >= 4: return "Nelze ztratit!"
        elif r <= 2 and f >= 2 and m >= 3: return "V ohrožení"
        elif r <= 2 and f <= 2: return "Spící / Ztracení"
        else: return "Ostatní"
    rfm["segment"] = rfm.apply(segment, axis=1)
    return rfm


# ══════════════════════════════════════════════════════════════════════════════
# HTML DASHBOARD
# ══════════════════════════════════════════════════════════════════════════════

def czk(val):
    if abs(val) >= 1_000_000:
        return f"{val/1_000_000:,.1f}M Kč".replace(",", " ")
    return f"{val:,.0f} Kč".replace(",", " ")

def czk_full(val):
    return f"{val:,.0f} Kč".replace(",", " ")

def pct(val):
    return f"{val:+.1f}%" if val != 0 else "0%"

def pct_change(curr, prev):
    if prev == 0:
        return "N/A"
    return f"{(curr/prev - 1)*100:+.1f}%"


def generate_html(df, df_items, rfm, rn_df):
    fakt = df[~df["dobropis"]].copy()
    now = datetime.now()

    # ── KPI ──
    total_obrat = fakt["celkem_s_dph"].sum()
    total_bez = fakt["zaklad_bez_dph"].sum()
    total_faktur = len(fakt)
    unique_firem = fakt["ico"].nunique()
    matched = fakt[fakt["v_raynetu"]]["ico"].nunique()
    avg_fakt = fakt["celkem_s_dph"].mean()
    median_fakt = fakt["celkem_s_dph"].median()

    # Roky
    roky = sorted(fakt["rok"].dropna().unique().astype(int))

    # ── YEARLY ──
    yearly = fakt.groupby("rok").agg(
        faktur=("doklad", "count"), obrat=("celkem_s_dph", "sum"), obrat_bez=("zaklad_bez_dph", "sum"),
        firem=("ico", "nunique"), avg=("celkem_s_dph", "mean"), median=("celkem_s_dph", "median"),
    ).reset_index()

    # ── QUARTERLY ──
    quarterly = fakt.groupby(["rok", "kvartal"]).agg(
        faktur=("doklad", "count"), obrat=("celkem_s_dph", "sum"), firem=("ico", "nunique"),
    ).reset_index()
    quarterly["label"] = quarterly.apply(lambda r: f"{int(r['rok'])} Q{int(r['kvartal'])}", axis=1)
    # QoQ change
    quarterly["obrat_prev"] = quarterly["obrat"].shift(1)
    quarterly["qoq_pct"] = ((quarterly["obrat"] / quarterly["obrat_prev"]) - 1) * 100

    # Q comparison: same quarter across years
    q_compare = quarterly.pivot(index="kvartal", columns="rok", values="obrat").fillna(0)

    # ── MONTHLY ──
    monthly = fakt.groupby("rok_mesic").agg(
        faktur=("doklad", "count"), obrat=("celkem_s_dph", "sum"),
        firem=("ico", "nunique"), avg=("celkem_s_dph", "mean"),
    ).reset_index().sort_values("rok_mesic")
    monthly["obrat_prev"] = monthly["obrat"].shift(1)
    monthly["mom_pct"] = ((monthly["obrat"] / monthly["obrat_prev"]) - 1) * 100

    # Monthly by year for comparison
    m_by_year = fakt.groupby(["rok", "mesic"])["celkem_s_dph"].sum().reset_index()
    m_pivot = m_by_year.pivot(index="mesic", columns="rok", values="celkem_s_dph").fillna(0)

    # ── BY OWNER ──
    by_owner = fakt[fakt["v_raynetu"]].groupby("owner").agg(
        firem=("ico", "nunique"), faktur=("doklad", "count"), obrat=("celkem_s_dph", "sum"),
    ).sort_values("obrat", ascending=False).reset_index()

    # Owner by year
    owner_yearly = fakt[fakt["v_raynetu"]].groupby(["owner", "rok"]).agg(
        obrat=("celkem_s_dph", "sum"),
    ).reset_index()
    owner_pivot = owner_yearly.pivot(index="owner", columns="rok", values="obrat").fillna(0)

    # Owner by month
    owner_monthly = fakt[fakt["v_raynetu"]].groupby(["owner", "rok_mesic"]).agg(
        obrat=("celkem_s_dph", "sum"),
    ).reset_index()

    # ── TOP FIRMS ──
    by_firma = fakt.groupby(["ico", "nazev_firmy"]).agg(
        faktur=("doklad", "count"), obrat=("celkem_s_dph", "sum"),
        prvni=("vystaveno", "min"), posledni=("vystaveno", "max"),
        owner=("owner", "first"), rating=("rating", "first"),
        v_raynetu=("v_raynetu", "first"),
    ).sort_values("obrat", ascending=False).reset_index()
    by_firma["avg_fakt"] = by_firma["obrat"] / by_firma["faktur"]
    by_firma["months_active"] = ((by_firma["posledni"] - by_firma["prvni"]).dt.days / 30.44).clip(lower=1)
    by_firma["freq_per_month"] = by_firma["faktur"] / by_firma["months_active"]

    # Firm yearly breakdown
    firma_yearly = fakt.groupby(["ico", "rok"]).agg(obrat=("celkem_s_dph", "sum"), faktur=("doklad", "count")).reset_index()
    firma_ypivot = firma_yearly.pivot(index="ico", columns="rok", values="obrat").fillna(0)

    # ── PRODUCTS ──
    coffee_items = df_items[df_items["is_coffee"]].copy()
    prod_summary = coffee_items.groupby("polozka_norm").agg(
        total_ks=("pocet", "sum"),
        total_kg=("total_kg", "sum"),
        obrat=("zaklad", "sum"),
        faktur=("doklad", "nunique"),
    ).sort_values("total_kg", ascending=False).reset_index()
    prod_summary["avg_cena_kg"] = prod_summary["obrat"] / prod_summary["total_kg"].replace(0, np.nan)

    # All products (including non-coffee)
    all_prod = df_items.groupby("polozka_norm").agg(
        total_ks=("pocet", "sum"), obrat=("zaklad", "sum"), faktur=("doklad", "nunique"),
        total_kg=("total_kg", "sum"),
    ).sort_values("obrat", ascending=False).reset_index()

    # Product by year
    prod_yearly = coffee_items.groupby(["polozka_norm", "rok"]).agg(
        kg=("total_kg", "sum"), obrat=("zaklad", "sum"),
    ).reset_index()

    # Product by quarter
    prod_quarterly = coffee_items.groupby(["polozka_norm", "rok_kvartal"]).agg(
        kg=("total_kg", "sum"),
    ).reset_index()

    # Product monthly trend top 5
    top5_prods = prod_summary.head(5)["polozka_norm"].tolist()
    prod_monthly = coffee_items[coffee_items["polozka_norm"].isin(top5_prods)].groupby(
        ["polozka_norm", "rok_mesic"]).agg(kg=("total_kg", "sum")).reset_index()

    # Total kg
    total_kg_all = coffee_items["total_kg"].sum()
    kg_monthly = coffee_items.groupby("rok_mesic")["total_kg"].sum().reset_index().sort_values("rok_mesic")
    kg_yearly = coffee_items.groupby("rok")["total_kg"].sum()

    # ── FIRM × PRODUCT (top firms, what do they buy) ──
    firm_prod = coffee_items.groupby(["ico", "nazev_firmy", "polozka_norm"]).agg(
        kg=("total_kg", "sum"), obrat=("zaklad", "sum"),
    ).reset_index()

    # ── CITIES ──
    by_city = fakt.groupby("mesto").agg(
        firem=("ico", "nunique"), faktur=("doklad", "count"), obrat=("celkem_s_dph", "sum"),
    ).sort_values("obrat", ascending=False).reset_index().head(20)

    # ── DOW ──
    fakt_dow = fakt.copy()
    fakt_dow["dow"] = fakt_dow["vystaveno"].dt.dayofweek
    dow_names = ["Po", "Út", "St", "Čt", "Pá", "So", "Ne"]
    by_dow = fakt_dow.groupby("dow").agg(obrat=("celkem_s_dph", "sum"), pocet=("doklad", "count")).reindex(range(7), fill_value=0)

    # ── PARETO ──
    sf = by_firma.sort_values("obrat", ascending=False).copy()
    sf["cum_obrat"] = sf["obrat"].cumsum()
    sf["cum_pct"] = sf["cum_obrat"] / sf["obrat"].sum() * 100
    p20 = int(len(sf) * 0.2)
    pct_top20 = sf.iloc[p20 - 1]["cum_pct"] if p20 > 0 else 0

    # ── SIZE DIST ──
    bins = [0, 1000, 3000, 5000, 10000, 20000, 50000, 100000, float("inf")]
    labels_sz = ["<1k", "1-3k", "3-5k", "5-10k", "10-20k", "20-50k", "50-100k", "100k+"]
    fakt["size_bin"] = pd.cut(fakt["celkem_s_dph"], bins=bins, labels=labels_sz)
    size_dist = fakt.groupby("size_bin", observed=False).agg(
        pocet=("doklad", "count"), obrat=("celkem_s_dph", "sum")).reset_index()

    # ── RFM SUMMARY ──
    rfm_summary = rfm.groupby("segment").agg(
        firem=("ico", "count"), obrat=("monetary", "sum"),
        avg_freq=("frequency", "mean"), avg_recency=("recency_days", "mean"),
    ).sort_values("obrat", ascending=False).reset_index()

    # ── MIMO RAYNET ──
    mimo = fakt[~fakt["v_raynetu"]].groupby(["ico", "nazev_firmy"]).agg(
        faktur=("doklad", "count"), obrat=("celkem_s_dph", "sum"),
    ).sort_values("obrat", ascending=False).reset_index()

    # ── RAYNET vs FAKTURY comparison ──
    # Compare RAYNET stored values vs actual invoice totals
    fakt_by_ico_year = fakt.groupby(["ico", "rok"])["celkem_s_dph"].sum().reset_index()
    fakt_25 = fakt_by_ico_year[fakt_by_ico_year["rok"] == 2025].set_index("ico")["celkem_s_dph"]
    fakt_26 = fakt_by_ico_year[fakt_by_ico_year["rok"] == 2026].set_index("ico")["celkem_s_dph"]

    rn_compare = rn_df[rn_df["ico"].isin(fakt["ico"].unique())].copy()
    rn_compare["fakt_obrat_2025"] = rn_compare["ico"].map(fakt_25).fillna(0)
    rn_compare["fakt_obrat_2026"] = rn_compare["ico"].map(fakt_26).fillna(0)
    rn_compare["diff_2025"] = rn_compare["fakt_obrat_2025"] - rn_compare["rn_obrat_2025"].fillna(0)
    rn_compare["diff_2026"] = rn_compare["fakt_obrat_2026"] - rn_compare["rn_obrat_2026"].fillna(0)

    # ── CUSTOMER LIFECYCLE ──
    first_order = fakt.groupby("ico")["vystaveno"].min().reset_index()
    first_order.columns = ["ico", "first_order_date"]
    first_order["cohort"] = first_order["first_order_date"].dt.to_period("Q").astype(str)
    cohort_sizes = first_order.groupby("cohort").size()

    # ══════════════════════════════════════════════════════════════════════
    # HTML
    # ══════════════════════════════════════════════════════════════════════

    # Helper for firm yearly pivot
    yr_cols_avail = [c for c in firma_ypivot.columns if c in roky]

    # Owners for monthly chart
    all_months_sorted = sorted(monthly["rok_mesic"].tolist())
    owner_monthly_series = {}
    for owner in by_owner["owner"].tolist():
        om = owner_monthly[owner_monthly["owner"] == owner].set_index("rok_mesic")["obrat"]
        owner_monthly_series[owner] = [float(om.get(m, 0)) for m in all_months_sorted]

    # Product monthly for chart
    prod_monthly_series = {}
    for pn in top5_prods:
        pm = prod_monthly[prod_monthly["polozka_norm"] == pn].set_index("rok_mesic")["kg"]
        prod_monthly_series[pn] = [round(float(pm.get(m, 0)), 1) for m in all_months_sorted]

    # Top 10 firm product breakdown
    top10_icos = by_firma.head(10)["ico"].tolist()
    top10_names = by_firma.head(10).set_index("ico")["nazev_firmy"].to_dict()
    firm_prod_top10 = firm_prod[firm_prod["ico"].isin(top10_icos)].copy()

    # Colors
    COLORS_JS = "['#38bdf8','#4ade80','#fb923c','#f87171','#a78bfa','#fbbf24','#2dd4bf','#f472b6','#818cf8','#34d399','#fb7185','#facc15','#67e8f9','#86efac','#fdba74']"

    html = f"""<!DOCTYPE html>
<html lang="cs">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>MOTMOT – Obchodní analytika</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#0f172a;color:#e2e8f0;line-height:1.6}}
.header{{background:linear-gradient(135deg,#1e293b,#0f172a);padding:40px;text-align:center;border-bottom:2px solid #334155}}
.header h1{{font-size:2.5em;color:#f8fafc;margin-bottom:8px}}
.header .sub{{color:#94a3b8;font-size:1.1em}}
.container{{max-width:1440px;margin:0 auto;padding:20px}}
.kpi-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:30px 0}}
.kpi{{background:#1e293b;border-radius:12px;padding:20px;text-align:center;border:1px solid #334155}}
.kpi .v{{font-size:1.8em;font-weight:700;color:#38bdf8}}.kpi .l{{color:#94a3b8;font-size:.82em;margin-top:4px}}
.kpi.g .v{{color:#4ade80}}.kpi.o .v{{color:#fb923c}}.kpi.p .v{{color:#a78bfa}}.kpi.r .v{{color:#f87171}}
.sec{{background:#1e293b;border-radius:12px;padding:28px;margin:20px 0;border:1px solid #334155}}
.sec h2{{font-size:1.4em;margin-bottom:18px;color:#f8fafc;border-bottom:2px solid #334155;padding-bottom:8px}}
.sec h3{{font-size:1.1em;margin:16px 0 10px;color:#cbd5e1}}
.cc{{position:relative;height:400px;margin:16px 0}}
.cr{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
.cr3{{display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px}}
.cr .cc,.cr3 .cc{{height:340px}}
table{{width:100%;border-collapse:collapse;margin:14px 0;font-size:.88em}}
th{{background:#334155;color:#f8fafc;padding:10px 8px;text-align:left;position:sticky;top:0;z-index:1}}
td{{padding:8px;border-bottom:1px solid #1e293b}}
tr:hover{{background:#334155}}
.r{{text-align:right}}.m{{font-family:'SF Mono',Monaco,monospace}}
.scroll{{max-height:500px;overflow-y:auto}}
.bar{{display:inline-block;height:16px;background:#38bdf8;border-radius:3px;vertical-align:middle;min-width:2px}}
.bg{{background:#4ade80}}.bo{{background:#fb923c}}.bp{{background:#a78bfa}}
.badge{{display:inline-block;padding:2px 8px;border-radius:10px;font-size:.78em;font-weight:600}}
.b-vip{{background:#166534;color:#4ade80}}.b-loyal{{background:#1e3a5f;color:#38bdf8}}
.b-new{{background:#3b0764;color:#c084fc}}.b-risk{{background:#7c2d12;color:#fb923c}}
.b-lost{{background:#450a0a;color:#f87171}}.b-other{{background:#334155;color:#94a3b8}}
.tabs{{display:flex;gap:4px;margin-bottom:16px;flex-wrap:wrap}}
.tab{{padding:8px 18px;background:#334155;border:none;color:#94a3b8;border-radius:8px;cursor:pointer;font-size:.88em}}
.tab.active{{background:#38bdf8;color:#0f172a;font-weight:600}}
.tc{{display:none}}.tc.active{{display:block}}
.up{{color:#4ade80}}.down{{color:#f87171}}
.note{{color:#64748b;font-size:.82em;margin:8px 0}}
@media(max-width:768px){{.cr,.cr3{{grid-template-columns:1fr}}.kpi-grid{{grid-template-columns:repeat(2,1fr)}}}}
</style>
</head>
<body>
<div class="header">
<h1>MOTMOT – Obchodní analytika</h1>
<div class="sub">Faktury Money S3 × RAYNET CRM &nbsp;|&nbsp; {now.strftime('%d.%m.%Y %H:%M')} &nbsp;|&nbsp; Bez MOTMOT Company</div>
</div>
<div class="container">

<div class="kpi-grid">
<div class="kpi"><div class="v">{czk(total_obrat)}</div><div class="l">Obrat s DPH</div></div>
<div class="kpi g"><div class="v">{czk(total_bez)}</div><div class="l">Obrat bez DPH</div></div>
<div class="kpi o"><div class="v">{total_faktur:,}</div><div class="l">Faktur</div></div>
<div class="kpi p"><div class="v">{unique_firem}</div><div class="l">Firem (IČO)</div></div>
<div class="kpi"><div class="v">{czk_full(avg_fakt)}</div><div class="l">Ø faktura</div></div>
<div class="kpi g"><div class="v">{czk_full(median_fakt)}</div><div class="l">Medián faktury</div></div>
<div class="kpi o"><div class="v">{total_kg_all:,.0f} kg</div><div class="l">Káva prodáno</div></div>
<div class="kpi p"><div class="v">{pct_top20:.0f}%</div><div class="l">Obrat top 20% firem</div></div>
</div>

<div class="tabs">
<button class="tab active" onclick="showTab('t1')">Obrat & Srovnání</button>
<button class="tab" onclick="showTab('t2')">Kvartály & Měsíce</button>
<button class="tab" onclick="showTab('t3')">Produkty & Káva (kg)</button>
<button class="tab" onclick="showTab('t4')">Top Firmy</button>
<button class="tab" onclick="showTab('t5')">Obchodníci</button>
<button class="tab" onclick="showTab('t6')">RFM Segmentace</button>
<button class="tab" onclick="showTab('t7')">RAYNET × Faktury</button>
<button class="tab" onclick="showTab('t8')">Pareto & Distribuce</button>
<button class="tab" onclick="showTab('t9')">Města & Dny</button>
<button class="tab" onclick="showTab('t10')">Mimo RAYNET</button>
</div>

<!-- ═══ T1: OBRAT & SROVNÁNÍ ═══ -->
<div class="tc active" id="t1">
<div class="sec">
<h2>Roční přehled</h2>
<div class="cr">
<div class="cc"><canvas id="cYearly"></canvas></div>
<div class="cc"><canvas id="cYearlyKg"></canvas></div>
</div>
<table>
<thead><tr><th>Rok</th><th class="r">Faktur</th><th class="r">Firem</th><th class="r">Obrat s DPH</th><th class="r">Obrat bez DPH</th><th class="r">Ø faktura</th><th class="r">Medián</th><th class="r">Káva (kg)</th><th class="r">YoY</th></tr></thead>
<tbody>"""

    prev_y_obrat = 0
    for _, yr in yearly.iterrows():
        y = int(yr["rok"])
        kg_y = float(kg_yearly.get(y, 0))
        yoy = pct_change(yr["obrat"], prev_y_obrat) if prev_y_obrat > 0 else "—"
        yoy_cls = "up" if "+" in str(yoy) else ("down" if "-" in str(yoy) else "")
        html += f"""<tr><td><strong>{y}</strong></td><td class="r">{yr['faktur']:.0f}</td><td class="r">{yr['firem']:.0f}</td>
<td class="r m">{czk_full(yr['obrat'])}</td><td class="r m">{czk_full(yr['obrat_bez'])}</td>
<td class="r m">{czk_full(yr['avg'])}</td><td class="r m">{czk_full(yr['median'])}</td>
<td class="r m">{kg_y:,.0f}</td><td class="r {yoy_cls}">{yoy}</td></tr>"""
        prev_y_obrat = yr["obrat"]

    html += """</tbody></table></div>

<div class="sec">
<h2>Měsíční srovnání 2025 vs 2026</h2>
<div class="cc"><canvas id="cYoYMonths"></canvas></div>
<table>
<thead><tr><th>Měsíc</th>"""
    for y in roky:
        html += f"<th class='r'>{y} obrat</th><th class='r'>{y} faktur</th>"
    html += "<th class='r'>YoY změna</th></tr></thead><tbody>"

    mesic_names = ["Leden","Únor","Březen","Duben","Květen","Červen","Červenec","Srpen","Září","Říjen","Listopad","Prosinec"]
    for m in range(1, 13):
        html += f"<tr><td>{mesic_names[m-1]}</td>"
        vals = []
        for y in roky:
            v = float(m_pivot.loc[m, y]) if m in m_pivot.index and y in m_pivot.columns else 0
            cnt = len(fakt[(fakt["rok"] == y) & (fakt["mesic"] == m)])
            html += f'<td class="r m">{czk_full(v) if v > 0 else "—"}</td><td class="r">{cnt if cnt > 0 else "—"}</td>'
            vals.append(v)
        if len(vals) >= 2 and vals[-2] > 0 and vals[-1] > 0:
            ch = pct_change(vals[-1], vals[-2])
            cls = "up" if "+" in ch else "down"
            html += f'<td class="r {cls}">{ch}</td>'
        else:
            html += '<td class="r">—</td>'
        html += "</tr>"

    html += """</tbody></table></div></div>

<!-- ═══ T2: KVARTÁLY & MĚSÍCE ═══ -->
<div class="tc" id="t2">
<div class="sec">
<h2>Kvartální vývoj</h2>
<div class="cr">
<div class="cc"><canvas id="cQuarterly"></canvas></div>
<div class="cc"><canvas id="cQCompare"></canvas></div>
</div>
<table>
<thead><tr><th>Kvartál</th><th class="r">Faktur</th><th class="r">Firem</th><th class="r">Obrat</th><th class="r">QoQ změna</th><th>Vizuál</th></tr></thead>
<tbody>"""

    max_q = quarterly["obrat"].max()
    for _, qr in quarterly.iterrows():
        w = qr["obrat"] / max_q * 250
        qoq = f"{qr['qoq_pct']:+.1f}%" if pd.notna(qr["qoq_pct"]) else "—"
        qcls = "up" if "+" in str(qoq) else ("down" if "-" in str(qoq) else "")
        html += f"""<tr><td><strong>{qr['label']}</strong></td><td class="r">{qr['faktur']}</td><td class="r">{qr['firem']}</td>
<td class="r m">{czk_full(qr['obrat'])}</td><td class="r {qcls}">{qoq}</td>
<td><div class="bar" style="width:{w:.0f}px"></div></td></tr>"""

    html += """</tbody></table></div>

<div class="sec">
<h2>Měsíční detail s MoM změnou</h2>
<div class="cc"><canvas id="cMonthly"></canvas></div>
<div class="scroll"><table>
<thead><tr><th>Měsíc</th><th class="r">Faktur</th><th class="r">Firem</th><th class="r">Obrat</th><th class="r">Ø faktura</th><th class="r">MoM</th><th>Vizuál</th></tr></thead>
<tbody>"""

    max_m = monthly["obrat"].max()
    for _, mr in monthly.iterrows():
        w = mr["obrat"] / max_m * 250
        mom = f"{mr['mom_pct']:+.1f}%" if pd.notna(mr["mom_pct"]) else "—"
        mcls = "up" if "+" in str(mom) else ("down" if "-" in str(mom) else "")
        html += f"""<tr><td class="m">{mr['rok_mesic']}</td><td class="r">{mr['faktur']}</td><td class="r">{mr['firem']}</td>
<td class="r m">{czk_full(mr['obrat'])}</td><td class="r m">{czk_full(mr['avg'])}</td>
<td class="r {mcls}">{mom}</td><td><div class="bar" style="width:{w:.0f}px"></div></td></tr>"""

    html += """</tbody></table></div></div></div>

<!-- ═══ T3: PRODUKTY ═══ -->
<div class="tc" id="t3">
<div class="sec">
<h2>Káva – prodej v kg</h2>
<div class="cr">
<div class="cc"><canvas id="cProdKg"></canvas></div>
<div class="cc"><canvas id="cProdMonthly"></canvas></div>
</div>
<p class="note">Pouze kávové produkty s identifikovanou gramáží. Celkem prodáno: <strong>""" + f"{total_kg_all:,.0f}" + """ kg</strong> kávy.</p>
<table>
<thead><tr><th>#</th><th>Produkt</th><th class="r">Prodáno kg</th><th class="r">Prodáno ks</th><th class="r">Obrat bez DPH</th><th class="r">Ø cena/kg</th><th class="r">Faktur</th><th>Vizuál</th></tr></thead>
<tbody>"""

    max_pkg = prod_summary["total_kg"].iloc[0] if len(prod_summary) > 0 else 1
    for i, (_, pr) in enumerate(prod_summary.head(30).iterrows(), 1):
        w = pr["total_kg"] / max_pkg * 250
        avg_kg = pr["avg_cena_kg"] if pd.notna(pr["avg_cena_kg"]) else 0
        html += f"""<tr><td>{i}</td><td>{pr['polozka_norm'][:50]}</td><td class="r m">{pr['total_kg']:,.1f}</td>
<td class="r">{pr['total_ks']:,.0f}</td><td class="r m">{czk_full(pr['obrat'])}</td>
<td class="r m">{czk_full(avg_kg)}</td><td class="r">{pr['faktur']}</td>
<td><div class="bar bg" style="width:{w:.0f}px"></div></td></tr>"""

    html += """</tbody></table></div>

<div class="sec">
<h2>Všechny produkty (včetně non-coffee) – top 30 podle obratu</h2>
<table>
<thead><tr><th>#</th><th>Produkt</th><th class="r">Ks</th><th class="r">Kg</th><th class="r">Obrat bez DPH</th><th class="r">Faktur</th></tr></thead>
<tbody>"""

    for i, (_, pr) in enumerate(all_prod.head(30).iterrows(), 1):
        kg_str = f"{pr['total_kg']:,.1f}" if pr["total_kg"] > 0 else "—"
        html += f"""<tr><td>{i}</td><td>{pr['polozka_norm'][:55]}</td><td class="r">{pr['total_ks']:,.0f}</td>
<td class="r m">{kg_str}</td><td class="r m">{czk_full(pr['obrat'])}</td><td class="r">{pr['faktur']}</td></tr>"""

    html += """</tbody></table></div>

<div class="sec">
<h2>Kg kávy měsíčně</h2>
<div class="cc"><canvas id="cKgMonthly"></canvas></div>
</div></div>

<!-- ═══ T4: TOP FIRMY ═══ -->
<div class="tc" id="t4">
<div class="sec">
<h2>Top 50 firem</h2>
<div class="cc" style="height:500px"><canvas id="cTopFirmy"></canvas></div>
<div class="scroll"><table>
<thead><tr><th>#</th><th>Firma</th><th>Obchodník</th><th>Rating</th><th class="r">Faktur</th><th class="r">Obrat</th><th class="r">Ø faktura</th><th class="r">Fakt/měs</th>"""
    for y in roky:
        html += f'<th class="r">{y}</th>'
    html += """<th>Vizuál</th></tr></thead><tbody>"""

    max_fo = by_firma["obrat"].iloc[0] if len(by_firma) > 0 else 1
    for i, (_, fr) in enumerate(by_firma.head(50).iterrows(), 1):
        w = fr["obrat"] / max_fo * 200
        html += f"""<tr><td>{i}</td><td>{fr['nazev_firmy'][:40]}</td><td>{fr['owner'] or '—'}</td><td>{fr['rating'] or '—'}</td>
<td class="r">{fr['faktur']}</td><td class="r m">{czk_full(fr['obrat'])}</td>
<td class="r m">{czk_full(fr['avg_fakt'])}</td><td class="r">{fr['freq_per_month']:.1f}</td>"""
        for y in roky:
            yval = float(firma_ypivot.loc[fr["ico"], y]) if fr["ico"] in firma_ypivot.index and y in firma_ypivot.columns else 0
            html += f'<td class="r m">{czk_full(yval) if yval > 0 else "—"}</td>'
        html += f'<td><div class="bar" style="width:{w:.0f}px"></div></td></tr>'

    html += """</tbody></table></div></div>

<div class="sec">
<h2>Top 10 firem – co kupují (káva v kg)</h2>"""

    for ico in top10_icos:
        name = top10_names.get(ico, ico)
        fp = firm_prod_top10[firm_prod_top10["ico"] == ico].sort_values("kg", ascending=False).head(8)
        if fp.empty:
            continue
        html += f'<h3>{name}</h3><table><thead><tr><th>Produkt</th><th class="r">Kg</th><th class="r">Obrat</th></tr></thead><tbody>'
        for _, p in fp.iterrows():
            html += f'<tr><td>{p["polozka_norm"][:45]}</td><td class="r m">{p["kg"]:,.1f}</td><td class="r m">{czk_full(p["obrat"])}</td></tr>'
        html += "</tbody></table>"

    html += """</div></div>

<!-- ═══ T5: OBCHODNÍCI ═══ -->
<div class="tc" id="t5">
<div class="sec">
<h2>Výkon obchodníků</h2>
<div class="cr">
<div class="cc"><canvas id="cOwnerPie"></canvas></div>
<div class="cc"><canvas id="cOwnerMonthly"></canvas></div>
</div>
<table>
<thead><tr><th>Obchodník</th><th class="r">Firem</th><th class="r">Faktur</th><th class="r">Obrat</th><th class="r">%</th>"""
    for y in roky:
        html += f'<th class="r">{y}</th>'
    html += """</tr></thead><tbody>"""

    total_own = by_owner["obrat"].sum()
    for _, ow in by_owner.iterrows():
        pctv = ow["obrat"] / total_own * 100 if total_own > 0 else 0
        html += f"""<tr><td><strong>{ow['owner']}</strong></td><td class="r">{ow['firem']}</td><td class="r">{ow['faktur']}</td>
<td class="r m">{czk_full(ow['obrat'])}</td><td class="r">{pctv:.1f}%</td>"""
        for y in roky:
            v = float(owner_pivot.loc[ow["owner"], y]) if ow["owner"] in owner_pivot.index and y in owner_pivot.columns else 0
            html += f'<td class="r m">{czk_full(v) if v > 0 else "—"}</td>'
        html += "</tr>"

    html += """</tbody></table></div></div>

<!-- ═══ T6: RFM ═══ -->
<div class="tc" id="t6">
<div class="sec">
<h2>RFM Segmentace</h2>
<p class="note">R = kdy naposledy objednal, F = jak často, M = kolik utratil. Skóre 1–5, vyšší = lepší.</p>
<div class="cr">
<div class="cc"><canvas id="cRfmSeg"></canvas></div>
<div class="cc"><canvas id="cRfmObrat"></canvas></div>
</div>
<table>
<thead><tr><th>Segment</th><th class="r">Firem</th><th class="r">Obrat</th><th class="r">Ø frekvence</th><th class="r">Ø recency (dní)</th></tr></thead>
<tbody>"""

    seg_badge = {"VIP / Šampioni":"b-vip","Loajální":"b-loyal","Noví / Slibní":"b-new",
                 "Potenciální loajální":"b-loyal","Nelze ztratit!":"b-risk","V ohrožení":"b-risk","Spící / Ztracení":"b-lost","Ostatní":"b-other"}
    for _, rs in rfm_summary.iterrows():
        b = seg_badge.get(rs["segment"], "b-other")
        html += f"""<tr><td><span class="badge {b}">{rs['segment']}</span></td><td class="r">{rs['firem']}</td>
<td class="r m">{czk_full(rs['obrat'])}</td><td class="r">{rs['avg_freq']:.1f}</td><td class="r">{rs['avg_recency']:.0f}</td></tr>"""

    html += """</tbody></table></div>
<div class="sec"><h3>Top 80 firem – RFM detail</h3>
<div class="scroll"><table>
<thead><tr><th>Firma</th><th>Obchodník</th><th>Segment</th><th class="r">R</th><th class="r">F</th><th class="r">M</th><th class="r">Obrat</th><th class="r">Faktur</th><th class="r">Dní od obj.</th></tr></thead>
<tbody>"""

    for _, rr in rfm.sort_values("monetary", ascending=False).head(80).iterrows():
        b = seg_badge.get(rr["segment"], "b-other")
        html += f"""<tr><td>{rr['nazev_firmy'][:40]}</td><td>{rr['owner'] or '—'}</td><td><span class="badge {b}">{rr['segment']}</span></td>
<td class="r">{rr['R_score']}</td><td class="r">{rr['F_score']}</td><td class="r">{rr['M_score']}</td>
<td class="r m">{czk_full(rr['monetary'])}</td><td class="r">{rr['frequency']}</td><td class="r">{rr['recency_days']:.0f}</td></tr>"""

    html += """</tbody></table></div></div></div>

<!-- ═══ T7: RAYNET × FAKTURY ═══ -->
<div class="tc" id="t7">
<div class="sec">
<h2>RAYNET data vs reálné faktury – rozdíly</h2>
<p class="note">Porovnání obratů evidovaných v RAYNET CRM s reálnými částkami z vydaných faktur. Rozdíl = Faktury minus RAYNET.</p>
<div class="scroll"><table>
<thead><tr><th>Firma</th><th>IČO</th><th class="r">RAYNET 2025</th><th class="r">Faktury 2025</th><th class="r">Rozdíl 2025</th><th class="r">RAYNET 2026</th><th class="r">Faktury 2026</th><th class="r">Rozdíl 2026</th></tr></thead>
<tbody>"""

    rn_top = rn_compare.sort_values("fakt_obrat_2025", ascending=False).head(60)
    for _, rc in rn_top.iterrows():
        d25 = rc["diff_2025"]
        d26 = rc["diff_2026"]
        c25 = "up" if d25 > 100 else ("down" if d25 < -100 else "")
        c26 = "up" if d26 > 100 else ("down" if d26 < -100 else "")
        rn25 = rc["rn_obrat_2025"] if pd.notna(rc["rn_obrat_2025"]) else 0
        rn26 = rc["rn_obrat_2026"] if pd.notna(rc["rn_obrat_2026"]) else 0
        html += f"""<tr><td>{rc['raynet_name'][:40] if pd.notna(rc['raynet_name']) else '—'}</td><td class="m">{rc['ico']}</td>
<td class="r m">{czk_full(rn25)}</td><td class="r m">{czk_full(rc['fakt_obrat_2025'])}</td><td class="r m {c25}">{czk_full(d25)}</td>
<td class="r m">{czk_full(rn26)}</td><td class="r m">{czk_full(rc['fakt_obrat_2026'])}</td><td class="r m {c26}">{czk_full(d26)}</td></tr>"""

    html += """</tbody></table></div></div></div>

<!-- ═══ T8: PARETO ═══ -->
<div class="tc" id="t8">
<div class="sec">
<h2>Pareto analýza</h2>
<div class="cc"><canvas id="cPareto"></canvas></div>
</div>
<div class="sec">
<h2>Distribuce velikosti faktur</h2>
<div class="cr">
<div class="cc"><canvas id="cSizeCnt"></canvas></div>
<div class="cc"><canvas id="cSizeObrat"></canvas></div>
</div>
</div></div>

<!-- ═══ T9: MĚSTA & DNY ═══ -->
<div class="tc" id="t9">
<div class="sec">
<h2>Top města</h2>
<div class="cr">
<div class="cc" style="height:450px"><canvas id="cCities"></canvas></div>
<div class="cc"><canvas id="cDow"></canvas></div>
</div>
<table>
<thead><tr><th>Město</th><th class="r">Firem</th><th class="r">Faktur</th><th class="r">Obrat</th></tr></thead>
<tbody>"""

    for _, ct in by_city.iterrows():
        html += f'<tr><td>{ct["mesto"]}</td><td class="r">{ct["firem"]}</td><td class="r">{ct["faktur"]}</td><td class="r m">{czk_full(ct["obrat"])}</td></tr>'

    html += """</tbody></table></div></div>

<!-- ═══ T10: MIMO RAYNET ═══ -->
<div class="tc" id="t10">
<div class="sec">
<h2>Firmy mimo RAYNET (""" + str(len(mimo)) + """ firem, """ + czk_full(mimo["obrat"].sum()) + """)</h2>
<p class="note">Firmy s IČO na fakturách, ale bez záznamu v RAYNET CRM.</p>
<div class="scroll"><table>
<thead><tr><th>#</th><th>Firma</th><th>IČO</th><th class="r">Faktur</th><th class="r">Obrat</th></tr></thead>
<tbody>"""

    for i, (_, mm) in enumerate(mimo.iterrows(), 1):
        html += f'<tr><td>{i}</td><td>{mm["nazev_firmy"][:45]}</td><td class="m">{mm["ico"]}</td><td class="r">{mm["faktur"]}</td><td class="r m">{czk_full(mm["obrat"])}</td></tr>'

    html += """</tbody></table></div></div></div>

</div><!-- /container -->
<div style="text-align:center;padding:40px;color:#475569;font-size:.82em">
MOTMOT Plus, s.r.o. | Data: Money S3 × RAYNET CRM | """ + now.strftime('%d.%m.%Y') + """
</div>

<script>
function showTab(id){
    document.querySelectorAll('.tc').forEach(t=>t.classList.remove('active'));
    document.querySelectorAll('.tab').forEach(t=>t.classList.remove('active'));
    document.getElementById(id).classList.add('active');
    event.target.classList.add('active');
    setTimeout(()=>window.dispatchEvent(new Event('resize')),50);
}
Chart.defaults.color='#94a3b8';Chart.defaults.borderColor='#334155';
const C=""" + COLORS_JS + """;
const fmtM=v=>(v/1e6).toFixed(1)+'M';
const fmtK=v=>(v/1e3).toFixed(0)+'k';

// Yearly obrat
new Chart(document.getElementById('cYearly'),{type:'bar',
    data:{labels:""" + json.dumps([int(y) for y in yearly["rok"]]) + """,
    datasets:[{label:'Obrat s DPH',data:""" + json.dumps(yearly["obrat"].tolist()) + """,backgroundColor:'#38bdf880',borderColor:'#38bdf8',borderWidth:1},
    {label:'Faktur',data:""" + json.dumps(yearly["faktur"].tolist()) + """,type:'line',borderColor:'#fb923c',yAxisID:'y1',tension:.3,pointRadius:5}]},
    options:{responsive:true,maintainAspectRatio:false,scales:{y:{beginAtZero:true,ticks:{callback:fmtM}},y1:{position:'right',beginAtZero:true,grid:{drawOnChartArea:false}}}}});

// Yearly kg
new Chart(document.getElementById('cYearlyKg'),{type:'bar',
    data:{labels:""" + json.dumps([int(y) for y in kg_yearly.index]) + """,
    datasets:[{label:'Káva (kg)',data:""" + json.dumps([round(float(v), 0) for v in kg_yearly.values]) + """,backgroundColor:'#4ade8080',borderColor:'#4ade80',borderWidth:1}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Prodej kávy v kg'}},scales:{y:{beginAtZero:true}}}});

// YoY months
new Chart(document.getElementById('cYoYMonths'),{type:'bar',
    data:{labels:['Led','Úno','Bře','Dub','Kvě','Čvn','Čvc','Srp','Zář','Říj','Lis','Pro'],
    datasets:[""" + ",".join([
        f"{{label:'{int(y)}',data:{json.dumps([float(m_pivot.loc[m, y]) if m in m_pivot.index and y in m_pivot.columns else 0 for m in range(1,13)])},backgroundColor:C[{i}]+'80'}}"
        for i, y in enumerate(roky)
    ]) + """]},
    options:{responsive:true,maintainAspectRatio:false,scales:{y:{beginAtZero:true,ticks:{callback:fmtM}}}}});

// Quarterly
new Chart(document.getElementById('cQuarterly'),{type:'bar',
    data:{labels:""" + json.dumps(quarterly["label"].tolist()) + """,datasets:[{data:""" + json.dumps(quarterly["obrat"].tolist()) + """,backgroundColor:C}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{y:{beginAtZero:true,ticks:{callback:fmtM}}}}});

// Q compare (same Q across years)
new Chart(document.getElementById('cQCompare'),{type:'bar',
    data:{labels:['Q1','Q2','Q3','Q4'],
    datasets:[""" + ",".join([
        f"{{label:'{int(y)}',data:{json.dumps([float(q_compare.loc[q, y]) if q in q_compare.index and y in q_compare.columns else 0 for q in range(1,5)])},backgroundColor:C[{i}]+'80'}}"
        for i, y in enumerate(roky)
    ]) + """]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Srovnání kvartálů napříč roky'}},scales:{y:{beginAtZero:true,ticks:{callback:fmtM}}}}});

// Monthly
new Chart(document.getElementById('cMonthly'),{type:'bar',
    data:{labels:""" + json.dumps(monthly["rok_mesic"].tolist()) + """,
    datasets:[{label:'Obrat',data:""" + json.dumps(monthly["obrat"].tolist()) + """,backgroundColor:'#38bdf850',borderColor:'#38bdf8',borderWidth:1},
    {label:'Faktur',data:""" + json.dumps(monthly["faktur"].tolist()) + """,type:'line',borderColor:'#fb923c',yAxisID:'y1',tension:.3,pointRadius:3}]},
    options:{responsive:true,maintainAspectRatio:false,scales:{y:{beginAtZero:true,ticks:{callback:fmtM}},y1:{position:'right',beginAtZero:true,grid:{drawOnChartArea:false}}}}});

// Products kg
new Chart(document.getElementById('cProdKg'),{type:'bar',
    data:{labels:""" + json.dumps(prod_summary.head(12)["polozka_norm"].str[:30].tolist()) + """,
    datasets:[{label:'kg',data:""" + json.dumps(prod_summary.head(12)["total_kg"].round(0).tolist()) + """,backgroundColor:'#4ade8080',borderColor:'#4ade80',borderWidth:1}]},
    options:{indexAxis:'y',responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}}}});

// Product monthly trend
new Chart(document.getElementById('cProdMonthly'),{type:'line',
    data:{labels:""" + json.dumps(all_months_sorted) + """,
    datasets:[""" + ",".join([
        f"{{label:'{pn[:25]}',data:{json.dumps(prod_monthly_series[pn])},borderColor:C[{i}],tension:.3,pointRadius:2,fill:false}}"
        for i, pn in enumerate(top5_prods)
    ]) + """]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Top 5 produktů – kg/měsíc'}}}});

// Kg monthly
new Chart(document.getElementById('cKgMonthly'),{type:'bar',
    data:{labels:""" + json.dumps(kg_monthly["rok_mesic"].tolist()) + """,
    datasets:[{label:'kg kávy',data:""" + json.dumps(kg_monthly["total_kg"].round(0).tolist()) + """,backgroundColor:'#4ade8060',borderColor:'#4ade80',borderWidth:1}]},
    options:{responsive:true,maintainAspectRatio:false,scales:{y:{beginAtZero:true}}}});

// Top firms
new Chart(document.getElementById('cTopFirmy'),{type:'bar',
    data:{labels:""" + json.dumps(by_firma.head(15)["nazev_firmy"].str[:28].tolist()) + """,
    datasets:[{data:""" + json.dumps(by_firma.head(15)["obrat"].tolist()) + """,backgroundColor:C}]},
    options:{indexAxis:'y',responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{ticks:{callback:fmtM}}}}});

// Owner pie
new Chart(document.getElementById('cOwnerPie'),{type:'doughnut',
    data:{labels:""" + json.dumps(by_owner["owner"].tolist()) + """,datasets:[{data:""" + json.dumps(by_owner["obrat"].tolist()) + """,backgroundColor:C}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{position:'right'}}}});

// Owner monthly
new Chart(document.getElementById('cOwnerMonthly'),{type:'line',
    data:{labels:""" + json.dumps(all_months_sorted) + """,
    datasets:[""" + ",".join([
        f"{{label:'{owner}',data:{json.dumps(owner_monthly_series[owner])},borderColor:C[{i}],tension:.3,fill:false,pointRadius:2}}"
        for i, owner in enumerate(by_owner["owner"].tolist())
    ]) + """]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Obrat obchodníků po měsících'}},scales:{y:{ticks:{callback:fmtK}}}}});

// RFM
new Chart(document.getElementById('cRfmSeg'),{type:'doughnut',
    data:{labels:""" + json.dumps(rfm_summary["segment"].tolist()) + """,datasets:[{data:""" + json.dumps(rfm_summary["firem"].tolist()) + """,backgroundColor:C}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Počet firem'},legend:{position:'bottom'}}}});
new Chart(document.getElementById('cRfmObrat'),{type:'doughnut',
    data:{labels:""" + json.dumps(rfm_summary["segment"].tolist()) + """,datasets:[{data:""" + json.dumps(rfm_summary["obrat"].round(0).tolist()) + """,backgroundColor:C}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Obrat v segmentu'},legend:{position:'bottom'}}}});

// Pareto
new Chart(document.getElementById('cPareto'),{type:'bar',
    data:{labels:""" + json.dumps(list(range(1, min(len(sf), 80)+1))) + """,
    datasets:[{label:'Obrat',data:""" + json.dumps(sf.head(80)["obrat"].tolist()) + """,backgroundColor:'#38bdf850',yAxisID:'y'},
    {label:'Kumulativní %',data:""" + json.dumps(sf.head(80)["cum_pct"].round(1).tolist()) + """,type:'line',borderColor:'#f87171',yAxisID:'y1',tension:.3,pointRadius:0}]},
    options:{responsive:true,maintainAspectRatio:false,scales:{y:{beginAtZero:true,ticks:{callback:fmtM}},y1:{position:'right',min:0,max:100,grid:{drawOnChartArea:false}}}}});

// Size dist
new Chart(document.getElementById('cSizeCnt'),{type:'bar',
    data:{labels:""" + json.dumps(size_dist["size_bin"].astype(str).tolist()) + """,datasets:[{label:'Faktur',data:""" + json.dumps(size_dist["pocet"].tolist()) + """,backgroundColor:'#a78bfa80'}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Počet faktur'}}}});
new Chart(document.getElementById('cSizeObrat'),{type:'bar',
    data:{labels:""" + json.dumps(size_dist["size_bin"].astype(str).tolist()) + """,datasets:[{label:'Obrat',data:""" + json.dumps(size_dist["obrat"].tolist()) + """,backgroundColor:'#fbbf2480'}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Obrat'}},scales:{y:{ticks:{callback:fmtM}}}}});

// Cities
new Chart(document.getElementById('cCities'),{type:'bar',
    data:{labels:""" + json.dumps(by_city.head(15)["mesto"].tolist()) + """,datasets:[{data:""" + json.dumps(by_city.head(15)["obrat"].tolist()) + """,backgroundColor:C}]},
    options:{indexAxis:'y',responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}},scales:{x:{ticks:{callback:fmtM}}}}});

// DOW
new Chart(document.getElementById('cDow'),{type:'bar',
    data:{labels:""" + json.dumps(dow_names) + """,datasets:[{data:""" + json.dumps(by_dow["obrat"].tolist()) + """,backgroundColor:C}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{title:{display:true,text:'Obrat podle dne v týdnu'},legend:{display:false}},scales:{y:{ticks:{callback:fmtM}}}}});

</script>
</body></html>"""

    return html


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    print("=" * 60)
    print("MOTMOT – Kompletní analytický dashboard v2")
    print("=" * 60)

    print("\n[1/6] Parsuju XML faktury...")
    invoices = parse_all_xmls()

    print("[2/6] Stahuji RAYNET...")
    companies = fetch_raynet()
    rn_df = build_raynet_df(companies)
    print(f"  {len(rn_df)} firem s IČO (bez MOTMOT)\n")

    print("[3/6] Stavím data...")
    df, df_items = build_data(invoices, rn_df)
    print(f"  {len(df)} faktur, {len(df_items)} položek\n")

    print("[4/6] RFM segmentace...")
    rfm = compute_rfm(df)
    print(f"  {len(rfm)} firem\n")

    print("[5/6] Generuju dashboard...")
    html = generate_html(df, df_items, rfm, rn_df)

    path = OUTPUT_DIR / "motmot_dashboard.html"
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)

    # CSV exports
    df.drop(columns=["polozky"]).to_csv(OUTPUT_DIR / "faktury_vsechny.csv", index=False)
    df_items.to_csv(OUTPUT_DIR / "faktury_polozky.csv", index=False)
    rfm.to_csv(OUTPUT_DIR / "rfm_segmentace.csv", index=False)

    print(f"\n{'=' * 60}")
    print("HOTOVO!")
    print(f"  Dashboard:  {path}")
    print(f"{'=' * 60}")

    webbrowser.open(f"file://{path.resolve()}")


if __name__ == "__main__":
    main()
