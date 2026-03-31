"""
Parser faktur z Money S3 XML + napárování na RAYNET CRM
========================================================
python3 parse_faktury.py

1. Parsuje všechny XML v /faktury/
2. Stáhne firmy z RAYNETu (s IČO)
3. Napáruje faktury na RAYNET firmy přes IČO
4. Exportuje výsledky do output/
"""

import os
import json
import glob
import requests
import pandas as pd
import numpy as np
from pathlib import Path
from datetime import datetime
from lxml import etree
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

FAKTURY_DIR = Path("faktury")
OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)

# ── 1. Parse všech XML faktur ───────────────────────────────────────────────

def parse_invoice(fv) -> Optional[dict]:
    """Parsuje jeden <FaktVyd> element."""
    ico = (fv.findtext(".//DodOdb/ICO") or "").strip()
    if not ico:
        return None  # koncový zákazník, přeskočit

    celkem = fv.findtext("Celkem") or "0"
    proplatit = fv.findtext("Proplatit") or "0"

    # DPH souhrn
    souhrn = fv.find("SouhrnDPH")
    zaklad_low = float(souhrn.findtext("Zaklad5") or 0) if souhrn is not None else 0
    zaklad_high = float(souhrn.findtext("Zaklad22") or 0) if souhrn is not None else 0
    zaklad_zero = float(souhrn.findtext("Zaklad0") or 0) if souhrn is not None else 0
    dph_low = float(souhrn.findtext("DPH5") or 0) if souhrn is not None else 0
    dph_high = float(souhrn.findtext("DPH22") or 0) if souhrn is not None else 0

    # Položky
    polozky = []
    for pol in fv.findall(".//Polozka"):
        cena = float(pol.findtext("Cena") or 0)
        pocet = float(pol.findtext("PocetMJ") or 0)
        if cena == 0 and pocet <= 1:
            continue  # služby s nulovou cenou (doprava, faktura)
        polozky.append({
            "nazev": pol.findtext("Popis") or "",
            "pocet": pocet,
            "cena_bez_dph": cena,
            "sazba_dph": float(pol.findtext("SazbaDPH") or 0),
            "zaklad": float((pol.find("SouhrnDPH") or {}).findtext("Zaklad") or 0) if pol.find("SouhrnDPH") is not None else cena * pocet,
        })

    dobropis = fv.findtext("Dobropis") or "0"

    return {
        "doklad": fv.findtext("Doklad") or "",
        "vystaveno": fv.findtext("Vystaveno") or "",
        "splatno": fv.findtext("Splatno") or "",
        "celkem_s_dph": float(celkem),
        "proplatit": float(proplatit),
        "zaklad_bez_dph": zaklad_low + zaklad_high + zaklad_zero,
        "dph_celkem": dph_low + dph_high,
        "dobropis": dobropis != "0",
        "ico": ico,
        "nazev_firmy": (fv.findtext(".//DodOdb/ObchNazev") or fv.findtext(".//DodOdb/Nazev") or "").strip(),
        "mesto": (fv.findtext(".//DodOdb/ObchAdresa/Misto") or "").strip(),
        "ulice": (fv.findtext(".//DodOdb/ObchAdresa/Ulice") or "").strip(),
        "psc": (fv.findtext(".//DodOdb/ObchAdresa/PSC") or "").strip(),
        "dic": (fv.findtext(".//DodOdb/DIC") or "").strip(),
        "polozky": polozky,
        "pocet_polozek": len(polozky),
        "uhrada": (fv.findtext("Uhrada") or "").strip(),
        "var_symbol": (fv.findtext("VarSymbol") or "").strip(),
    }


def parse_all_xmls() -> list[dict]:
    """Parsuje všechny XML soubory ve složce faktury/."""
    all_invoices = []
    xml_files = sorted(glob.glob(str(FAKTURY_DIR / "*.xml")))

    for xml_file in xml_files:
        print(f"  Parsuju: {Path(xml_file).name}")
        parser = etree.XMLParser(recover=True)
        tree = etree.parse(xml_file, parser)
        root = tree.getroot()

        for fv in root.findall(".//FaktVyd"):
            inv = parse_invoice(fv)
            if inv:
                all_invoices.append(inv)

    print(f"  -> Celkem {len(all_invoices)} faktur s IČO\n")
    return all_invoices


# ── 2. RAYNET data ──────────────────────────────────────────────────────────

def fetch_raynet_companies() -> list[dict]:
    """Stáhne firmy z RAYNETu."""
    user = os.getenv("RAYNET_USER")
    api_key = os.getenv("RAYNET_API_KEY")
    instance = os.getenv("RAYNET_INSTANCE")

    session = requests.Session()
    session.auth = (user, api_key)
    session.headers.update({"X-Instance-Name": instance})

    companies = []
    offset = 0
    limit = 1000
    while True:
        print(f"  RAYNET: offset={offset} ...")
        resp = session.get("https://app.raynet.cz/api/v2/company/",
                           params={"offset": offset, "limit": limit})
        resp.raise_for_status()
        data = resp.json()
        batch = data.get("data", [])
        if not batch:
            break
        companies.extend(batch)
        if offset + limit >= data.get("totalCount", 0):
            break
        offset += limit

    print(f"  -> {len(companies)} firem z RAYNETu\n")
    return companies


def build_raynet_ico_map(companies: list[dict]) -> dict:
    """Vytvoří mapování IČO -> RAYNET firma."""
    ico_map = {}
    for c in companies:
        ico = str(c.get("regNumber") or "").strip()
        if ico:
            ico_map[ico] = {
                "raynet_id": c.get("id"),
                "raynet_name": c.get("name"),
                "rating": c.get("rating"),
                "state": c.get("state"),
                "owner": (c.get("owner") or {}).get("fullName"),
                "category": (c.get("category") or {}).get("value"),
            }
    return ico_map


# ── 3. Napárování a analýza ─────────────────────────────────────────────────

def match_and_analyze(invoices: list[dict], ico_map: dict):
    """Napáruje faktury na RAYNET a vytvoří analýzu."""

    # DataFrame faktur
    df = pd.DataFrame(invoices)
    df["vystaveno"] = pd.to_datetime(df["vystaveno"], errors="coerce")
    df["splatno"] = pd.to_datetime(df["splatno"], errors="coerce")
    df["rok"] = df["vystaveno"].dt.year
    df["mesic"] = df["vystaveno"].dt.month
    df["kvartal"] = df["vystaveno"].dt.quarter

    # Napárování
    df["raynet_id"] = df["ico"].map(lambda x: (ico_map.get(x) or {}).get("raynet_id"))
    df["raynet_name"] = df["ico"].map(lambda x: (ico_map.get(x) or {}).get("raynet_name"))
    df["raynet_owner"] = df["ico"].map(lambda x: (ico_map.get(x) or {}).get("owner"))
    df["raynet_rating"] = df["ico"].map(lambda x: (ico_map.get(x) or {}).get("rating"))
    df["v_raynetu"] = df["raynet_id"].notna()

    matched = df["v_raynetu"].sum()
    unmatched = (~df["v_raynetu"]).sum()
    unique_ico = df["ico"].nunique()
    unique_matched = df[df["v_raynetu"]]["ico"].nunique()

    print(f"NAPÁROVÁNÍ:")
    print(f"  Faktur celkem:       {len(df)}")
    print(f"  Unikátních IČO:      {unique_ico}")
    print(f"  Napárováno:          {matched} faktur ({unique_matched} firem)")
    print(f"  Nenalezeno v RAYNET: {unmatched} faktur ({unique_ico - unique_matched} firem)")
    print()

    return df


def generate_stats(df: pd.DataFrame):
    """Generuje kompletní statistiky."""

    # ── Export: všechny faktury (bez položek) ──
    export_cols = [
        "doklad", "vystaveno", "splatno", "celkem_s_dph", "zaklad_bez_dph",
        "dph_celkem", "dobropis", "ico", "nazev_firmy", "mesto",
        "rok", "mesic", "kvartal",
        "v_raynetu", "raynet_id", "raynet_name", "raynet_owner", "raynet_rating",
    ]
    df[export_cols].to_csv(OUTPUT_DIR / "faktury_vsechny.csv", index=False)

    # ── Export: položky faktur ──
    items_rows = []
    for _, row in df.iterrows():
        for pol in row["polozky"]:
            items_rows.append({
                "doklad": row["doklad"],
                "vystaveno": row["vystaveno"],
                "ico": row["ico"],
                "nazev_firmy": row["nazev_firmy"],
                "polozka": pol["nazev"],
                "pocet": pol["pocet"],
                "cena_bez_dph": pol["cena_bez_dph"],
                "zaklad": pol["zaklad"],
                "sazba_dph": pol["sazba_dph"],
                "rok": row["rok"],
                "v_raynetu": row["v_raynetu"],
            })
    df_items = pd.DataFrame(items_rows)
    df_items.to_csv(OUTPUT_DIR / "faktury_polozky.csv", index=False)

    # ── Filtr: jen ne-dobropisy pro statistiky ──
    fakt = df[~df["dobropis"]].copy()

    # ── REPORT ──
    r = []
    r.append("# MOTMOT – Statistika faktur (Money S3 → RAYNET)")
    r.append(f"_Vygenerováno: {datetime.now().strftime('%Y-%m-%d %H:%M')}_\n")

    # 1. Souhrn
    r.append("## 1. Souhrn")
    r.append(f"- Celkem faktur: **{len(df)}** (z toho dobropisů: {df['dobropis'].sum()})")
    r.append(f"- Období: **{df['vystaveno'].min().strftime('%Y-%m-%d')}** – **{df['vystaveno'].max().strftime('%Y-%m-%d')}**")
    r.append(f"- Unikátních firem (IČO): **{df['ico'].nunique()}**")
    r.append(f"- Napárováno na RAYNET: **{df[df['v_raynetu']]['ico'].nunique()}** firem")
    r.append(f"- Celkový obrat (bez DPH): **{fakt['zaklad_bez_dph'].sum():,.0f} Kč**")
    r.append(f"- Celkový obrat (s DPH): **{fakt['celkem_s_dph'].sum():,.0f} Kč**")

    # 2. Obrat po letech
    r.append("\n## 2. Obrat po letech")
    yearly = fakt.groupby("rok").agg(
        pocet_faktur=("doklad", "count"),
        obrat_bez_dph=("zaklad_bez_dph", "sum"),
        obrat_s_dph=("celkem_s_dph", "sum"),
        unikatni_firmy=("ico", "nunique"),
        prumerna_faktura=("celkem_s_dph", "mean"),
    ).round(0)
    r.append("")
    r.append("| Rok | Faktur | Obrat bez DPH | Obrat s DPH | Firem | Avg faktura |")
    r.append("|-----|-------:|--------------:|------------:|------:|------------:|")
    for rok, row in yearly.iterrows():
        r.append(f"| {rok} | {row['pocet_faktur']:.0f} | {row['obrat_bez_dph']:,.0f} Kč | {row['obrat_s_dph']:,.0f} Kč | {row['unikatni_firmy']:.0f} | {row['prumerna_faktura']:,.0f} Kč |")

    # 3. Obrat po kvartálech
    r.append("\n## 3. Obrat po kvartálech")
    quarterly = fakt.groupby(["rok", "kvartal"]).agg(
        pocet=("doklad", "count"),
        obrat=("celkem_s_dph", "sum"),
    ).round(0)
    r.append("")
    r.append("| Rok / Q | Faktur | Obrat s DPH |")
    r.append("|---------|-------:|------------:|")
    for (rok, q), row in quarterly.iterrows():
        r.append(f"| {rok} Q{q} | {row['pocet']:.0f} | {row['obrat']:,.0f} Kč |")

    # 4. Top 30 firem podle obratu
    r.append("\n## 4. Top 30 firem (celkový obrat)")
    by_firma = fakt.groupby(["ico", "nazev_firmy"]).agg(
        pocet_faktur=("doklad", "count"),
        obrat_s_dph=("celkem_s_dph", "sum"),
        obrat_bez_dph=("zaklad_bez_dph", "sum"),
        prvni_faktura=("vystaveno", "min"),
        posledni_faktura=("vystaveno", "max"),
    ).sort_values("obrat_s_dph", ascending=False)

    r.append("")
    r.append("| # | Firma | IČO | Faktur | Obrat s DPH | První | Poslední |")
    r.append("|---|-------|-----|-------:|------------:|-------|----------|")
    for i, ((ico, nazev), row) in enumerate(by_firma.head(30).iterrows(), 1):
        r.append(f"| {i} | {nazev[:40]} | {ico} | {row['pocet_faktur']:.0f} | {row['obrat_s_dph']:,.0f} Kč | {row['prvni_faktura'].strftime('%Y-%m')} | {row['posledni_faktura'].strftime('%Y-%m')} |")

    # 5. Napárování – firmy MIMO RAYNET
    r.append("\n## 5. Firmy s fakturami, ale MIMO RAYNET")
    mimo = fakt[~fakt["v_raynetu"]].groupby(["ico", "nazev_firmy"]).agg(
        pocet=("doklad", "count"),
        obrat=("celkem_s_dph", "sum"),
    ).sort_values("obrat", ascending=False)

    r.append(f"\nFirem mimo RAYNET: **{len(mimo)}** (obrat: {mimo['obrat'].sum():,.0f} Kč)")
    r.append("")
    r.append("| Firma | IČO | Faktur | Obrat s DPH |")
    r.append("|-------|-----|-------:|------------:|")
    for (ico, nazev), row in mimo.head(20).iterrows():
        r.append(f"| {nazev[:40]} | {ico} | {row['pocet']:.0f} | {row['obrat']:,.0f} Kč |")

    # 6. Měsíční vývoj
    r.append("\n## 6. Měsíční vývoj obratu")
    monthly = fakt.groupby(fakt["vystaveno"].dt.to_period("M")).agg(
        pocet=("doklad", "count"),
        obrat=("celkem_s_dph", "sum"),
    )
    r.append("")
    r.append("| Měsíc | Faktur | Obrat s DPH |")
    r.append("|-------|-------:|------------:|")
    for period, row in monthly.iterrows():
        r.append(f"| {period} | {row['pocet']:.0f} | {row['obrat']:,.0f} Kč |")

    # 7. Top produkty/položky
    r.append("\n## 7. Top 20 produktů (podle obratu)")
    if not df_items.empty:
        top_prod = df_items.groupby("polozka").agg(
            pocet_prodej=("pocet", "sum"),
            obrat=("zaklad", "sum"),
            faktur=("doklad", "nunique"),
        ).sort_values("obrat", ascending=False)

        r.append("")
        r.append("| Produkt | Prodáno ks | Obrat bez DPH | Na fakturách |")
        r.append("|---------|----------:|--------------:|-------------:|")
        for nazev, row in top_prod.head(20).iterrows():
            r.append(f"| {nazev[:50]} | {row['pocet_prodej']:,.0f} | {row['obrat']:,.0f} Kč | {row['faktur']:.0f} |")

    # 8. Statistiky podle obchodníka (RAYNET owner)
    r.append("\n## 8. Obrat podle obchodníka (RAYNET)")
    matched_fakt = fakt[fakt["v_raynetu"]]
    if not matched_fakt.empty:
        by_owner = matched_fakt.groupby("raynet_owner").agg(
            firem=("ico", "nunique"),
            faktur=("doklad", "count"),
            obrat=("celkem_s_dph", "sum"),
        ).sort_values("obrat", ascending=False)
        r.append("")
        r.append("| Obchodník | Firem | Faktur | Obrat s DPH |")
        r.append("|-----------|------:|-------:|------------:|")
        for owner, row in by_owner.iterrows():
            r.append(f"| {owner} | {row['firem']:.0f} | {row['faktur']:.0f} | {row['obrat']:,.0f} Kč |")

    # 9. Průměrná hodnota faktur a frekvence
    r.append("\n## 9. Frekvence objednávání (top 30 firem)")
    top_firmy = by_firma.head(30)
    r.append("")
    r.append("| Firma | Faktur | Obrat | Avg faktura | Období (měs.) | Faktur/měsíc |")
    r.append("|-------|-------:|------:|------------:|--------------:|-------------:|")
    for (ico, nazev), row in top_firmy.iterrows():
        months = max(1, (row["posledni_faktura"] - row["prvni_faktura"]).days / 30.44)
        freq = row["pocet_faktur"] / months
        avg = row["obrat_s_dph"] / row["pocet_faktur"]
        r.append(f"| {nazev[:35]} | {row['pocet_faktur']:.0f} | {row['obrat_s_dph']:,.0f} Kč | {avg:,.0f} Kč | {months:.0f} | {freq:.1f} |")

    # Uložení
    report_path = OUTPUT_DIR / "report_faktury.md"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(r))

    # JSON export napárování pro další použití
    matching = by_firma.reset_index()
    matching.to_json(OUTPUT_DIR / "faktury_by_firma.json", orient="records", force_ascii=False, date_format="iso")

    return report_path


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("MOTMOT – Parser faktur + napárování na RAYNET")
    print("=" * 60)

    print("\n[1/4] Parsuju XML faktury...")
    invoices = parse_all_xmls()

    print("[2/4] Stahuji firmy z RAYNETu...")
    companies = fetch_raynet_companies()
    ico_map = build_raynet_ico_map(companies)
    print(f"  RAYNET firem s IČO: {len(ico_map)}\n")

    print("[3/4] Páruju faktury s RAYNETem...")
    df = match_and_analyze(invoices, ico_map)

    print("[4/4] Generuju statistiky...")
    report = generate_stats(df)

    print(f"\n{'=' * 60}")
    print("HOTOVO!")
    print(f"  Report:    {report}")
    print(f"  Faktury:   {OUTPUT_DIR}/faktury_vsechny.csv")
    print(f"  Položky:   {OUTPUT_DIR}/faktury_polozky.csv")
    print(f"  By firma:  {OUTPUT_DIR}/faktury_by_firma.json")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
