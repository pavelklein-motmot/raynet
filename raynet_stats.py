
"""
RAYNET CRM – Pokročilá statistika volitelných polí (Company)
=============================================================
pip install requests python-dotenv pandas matplotlib seaborn
python raynet_stats.py
"""

import os
import json
import requests
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import seaborn as sns
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

# ── Konfigurace ──────────────────────────────────────────────────────────────

load_dotenv()
USER = os.getenv("RAYNET_USER")
API_KEY = os.getenv("RAYNET_API_KEY")
INSTANCE = os.getenv("RAYNET_INSTANCE")
BASE_URL = "https://app.raynet.cz/api/v2"

OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)

session = requests.Session()
session.auth = (USER, API_KEY)
session.headers.update({"X-Instance-Name": INSTANCE})

# ── Mapování custom fields ──────────────────────────────────────────────────

FIELD_MAP = {
    # Objednávka - Fakturace
    "Datum_posl_87082": "datum_posl_obj",
    "Datum_posl_0e240": "datum_posl_obj_eshop",
    "Castka_pod_3ce29": "castka_posl_obj",
    "Mena_2841b":       "mena",
    "Posledni_o_fd913": "posledni_obj_url",
    "uhrazeno_0675d":   "uhrazeno",
    "Faktura_d377c":    "faktura_url",
    # Roční obraty (Kč) a počty objednávek
    "26__5dc9a":        "obrat_2026",
    "26_ks_bbb1b":      "pocet_obj_2026",
    "Suma_obj_b6fe7":   "obrat_2025",
    "Pocet_obj_3a32b":  "pocet_obj_2025",
    "Suma_obj_223f3":   "obrat_2024",
    "Pocet_obj_289f6":  "pocet_obj_2024",
    "Suma_obj_fbca4":   "obrat_2023",
    "Pocet_obj_89fa9":  "pocet_obj_2023",
    # Nastavení klienta
    "Sleva_ae3f6":      "sleva_pct",
    "Splatnost__72245": "splatnost_dni",
    "NP_ano_e3006":     "np_ano",
    "ano_dd4b2":        "logo_na_bal",
    "Pocet_tisk_572e7": "pocet_tisk_faktur",
}

YEARS = [2023, 2024, 2025, 2026]

# ── Stažení dat ──────────────────────────────────────────────────────────────

def fetch_all_companies() -> list[dict]:
    companies = []
    offset = 0
    limit = 1000
    while True:
        print(f"  Stahuji firmy offset={offset} ...")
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
    print(f"  -> Celkem {len(companies)} firem.\n")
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

    # Konverze typů
    for y in YEARS:
        df[f"obrat_{y}"] = pd.to_numeric(df[f"obrat_{y}"], errors="coerce").fillna(0)
        df[f"pocet_obj_{y}"] = pd.to_numeric(df[f"pocet_obj_{y}"], errors="coerce").fillna(0)
    df["castka_posl_obj"] = pd.to_numeric(df["castka_posl_obj"], errors="coerce")
    df["sleva_pct"] = pd.to_numeric(df["sleva_pct"], errors="coerce")
    df["splatnost_dni"] = pd.to_numeric(df["splatnost_dni"], errors="coerce")
    df["datum_posl_obj"] = pd.to_datetime(df["datum_posl_obj"], errors="coerce")
    df["datum_posl_obj_eshop"] = pd.to_datetime(df["datum_posl_obj_eshop"], errors="coerce")

    # Odvozená pole
    df["obrat_celkem"] = sum(df[f"obrat_{y}"] for y in YEARS)
    df["obj_celkem"] = sum(df[f"pocet_obj_{y}"] for y in YEARS)
    df["avg_obj_hodnota"] = (df["obrat_celkem"] / df["obj_celkem"]).replace([np.inf, -np.inf], np.nan)

    # Růst YoY
    for y1, y2 in zip(YEARS[:-1], YEARS[1:]):
        prev = df[f"obrat_{y1}"]
        curr = df[f"obrat_{y2}"]
        df[f"rust_{y1}_{y2}_pct"] = ((curr - prev) / prev.replace(0, np.nan) * 100)

    # Aktivní = měl alespoň jednu objednávku
    df["aktivni"] = df["obrat_celkem"] > 0

    return df

# ── Styly grafů ──────────────────────────────────────────────────────────────

sns.set_theme(style="whitegrid", font_scale=1.1)
COLORS = ["#3b82f6", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6"]

def czk(val):
    return f"{val:,.0f} Kč".replace(",", " ")

def save_fig(fig, name):
    fig.tight_layout()
    fig.savefig(OUTPUT_DIR / name, dpi=150, bbox_inches="tight")
    plt.close(fig)

# ── Generování reportu ──────────────────────────────────────────────────────

def generate_report(df: pd.DataFrame):
    r = []  # řádky reportu
    act = df[df["aktivni"]]

    # =========================================================================
    # 1. SOUHRN
    # =========================================================================
    r.append("# MOTMOT – Statistika klientů z RAYNET CRM")
    r.append(f"_Vygenerováno: {datetime.now().strftime('%Y-%m-%d %H:%M')}_\n")

    r.append("## 1. Souhrn")
    r.append(f"- Celkem firem v CRM: **{len(df)}**")
    r.append(f"- Firem s alespoň 1 objednávkou (2023–2026): **{len(act)}** ({len(act)/len(df)*100:.1f} %)")
    for y in YEARS:
        total = df[f"obrat_{y}"].sum()
        cnt = (df[f"obrat_{y}"] > 0).sum()
        r.append(f"- **{y}**: obrat {czk(total)}, aktivních firem {cnt}")

    # =========================================================================
    # 2. VÝVOJ OBRATU PO LETECH
    # =========================================================================
    r.append("\n## 2. Vývoj obratu po letech")
    yearly_totals = [df[f"obrat_{y}"].sum() for y in YEARS]
    yearly_counts = [(df[f"obrat_{y}"] > 0).sum() for y in YEARS]
    yearly_obj = [df[f"pocet_obj_{y}"].sum() for y in YEARS]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5))
    ax1.bar([str(y) for y in YEARS], yearly_totals, color=COLORS[:4])
    ax1.set_title("Celkový obrat po letech")
    ax1.set_ylabel("Kč")
    ax1.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x/1e6:.1f}M"))
    for i, v in enumerate(yearly_totals):
        ax1.text(i, v, czk(v), ha="center", va="bottom", fontsize=9)

    ax2.bar([str(y) for y in YEARS], yearly_obj, color=COLORS[:4])
    ax2.set_title("Celkový počet objednávek po letech")
    ax2.set_ylabel("ks")
    for i, v in enumerate(yearly_obj):
        ax2.text(i, v, f"{v:.0f}", ha="center", va="bottom", fontsize=9)
    save_fig(fig, "01_obrat_rocne.png")
    r.append("![obrat](01_obrat_rocne.png)")

    # =========================================================================
    # 3. DISTRIBUCE OBRATU (aktivní firmy)
    # =========================================================================
    r.append("\n## 3. Distribuce obratu firem")
    for y in YEARS:
        col = f"obrat_{y}"
        s = act[col][act[col] > 0]
        if s.empty:
            continue
        r.append(f"\n**{y}** (firmy s obratem > 0):")
        r.append(f"- Průměr: {czk(s.mean())}")
        r.append(f"- Medián: {czk(s.median())}")
        r.append(f"- Min: {czk(s.min())}  |  Max: {czk(s.max())}")
        r.append(f"- Top 10 % firem tvoří: {czk(s.nlargest(max(1, int(len(s)*0.1))).sum())} "
                 f"({s.nlargest(max(1, int(len(s)*0.1))).sum() / s.sum() * 100:.0f} % obratu)")

    # Histogram obratů 2025 + 2026
    fig, axes = plt.subplots(1, 2, figsize=(14, 5))
    for ax, y in zip(axes, [2025, 2026]):
        s = act[f"obrat_{y}"][act[f"obrat_{y}"] > 0]
        if s.empty:
            continue
        ax.hist(s.clip(upper=s.quantile(0.95)), bins=30, edgecolor="white", color=COLORS[0])
        ax.set_title(f"Distribuce obratu {y} (do 95. percentilu)")
        ax.set_xlabel("Kč")
        ax.set_ylabel("Počet firem")
    save_fig(fig, "02_distribuce_obratu.png")
    r.append("\n![distribuce](02_distribuce_obratu.png)")

    # =========================================================================
    # 4. TOP KLIENTI
    # =========================================================================
    r.append("\n## 4. Top 20 klientů podle obratu 2025")
    top25 = act.nlargest(20, "obrat_2025")[["name", "obrat_2023", "obrat_2024", "obrat_2025", "obrat_2026"]]
    r.append("")
    r.append("| # | Firma | 2023 | 2024 | 2025 | 2026 |")
    r.append("|---|-------|-----:|-----:|-----:|-----:|")
    for i, (_, row) in enumerate(top25.iterrows(), 1):
        r.append(f"| {i} | {row['name'][:35]} | {czk(row['obrat_2023'])} | {czk(row['obrat_2024'])} | {czk(row['obrat_2025'])} | {czk(row['obrat_2026'])} |")

    fig, ax = plt.subplots(figsize=(12, 8))
    top10 = act.nlargest(10, "obrat_2025")
    x = range(len(top10))
    w = 0.2
    for i, y in enumerate(YEARS):
        ax.barh([xi + i*w for xi in x], top10[f"obrat_{y}"], height=w, label=str(y), color=COLORS[i])
    ax.set_yticks([xi + 1.5*w for xi in x])
    ax.set_yticklabels(top10["name"].str[:30])
    ax.set_xlabel("Kč")
    ax.set_title("Top 10 klientů – obrat 2023–2026")
    ax.legend()
    ax.invert_yaxis()
    save_fig(fig, "03_top_klienti.png")
    r.append("\n![top](03_top_klienti.png)")

    # =========================================================================
    # 5. MEZIROČNÍ RŮST
    # =========================================================================
    r.append("\n## 5. Meziroční růst obratu")
    for y1, y2 in zip(YEARS[:-1], YEARS[1:]):
        col = f"rust_{y1}_{y2}_pct"
        s = act[col].dropna()
        s_finite = s[s.between(-500, 5000)]  # ořez extrémů
        if s_finite.empty:
            continue
        r.append(f"\n**{y1} → {y2}:**")
        r.append(f"- Medián růstu: {s_finite.median():+.1f} %")
        r.append(f"- Průměr růstu: {s_finite.mean():+.1f} %")
        r.append(f"- Firem s růstem: {(s > 0).sum()} | s poklesem: {(s < 0).sum()}")
        total_prev = act[f"obrat_{y1}"].sum()
        total_curr = act[f"obrat_{y2}"].sum()
        if total_prev > 0:
            r.append(f"- Celkový růst obratu: {(total_curr/total_prev - 1)*100:+.1f} %")

    fig, axes = plt.subplots(1, len(YEARS)-1, figsize=(5*len(YEARS), 5))
    if len(YEARS) - 1 == 1:
        axes = [axes]
    for ax, (y1, y2) in zip(axes, zip(YEARS[:-1], YEARS[1:])):
        col = f"rust_{y1}_{y2}_pct"
        s = act[col].dropna().clip(-200, 500)
        if s.empty:
            continue
        ax.hist(s, bins=40, edgecolor="white", color=COLORS[0])
        ax.axvline(0, color="red", linestyle="--")
        ax.axvline(s.median(), color="green", linestyle="--", label=f"medián: {s.median():.0f}%")
        ax.set_title(f"Růst {y1} → {y2}")
        ax.set_xlabel("% změna")
        ax.legend()
    save_fig(fig, "04_rust_yoy.png")
    r.append("\n![rust](04_rust_yoy.png)")

    # =========================================================================
    # 6. SEGMENTACE
    # =========================================================================
    r.append("\n## 6. Segmentace klientů")

    # Podle ratingu
    if act["rating"].notna().any():
        r.append("\n### Podle ratingu")
        rating_stats = act.groupby("rating").agg(
            pocet=("id", "count"),
            obrat_2025=("obrat_2025", "sum"),
            obrat_2026=("obrat_2026", "sum"),
            avg_obrat=("obrat_2025", "mean"),
        ).sort_values("obrat_2025", ascending=False)
        r.append("")
        r.append("| Rating | Firem | Obrat 2025 | Obrat 2026 | Avg obrat 2025 |")
        r.append("|--------|------:|-----------:|-----------:|---------------:|")
        for rating, row in rating_stats.iterrows():
            r.append(f"| {rating} | {row['pocet']:.0f} | {czk(row['obrat_2025'])} | {czk(row['obrat_2026'])} | {czk(row['avg_obrat'])} |")

        fig, ax = plt.subplots(figsize=(8, 5))
        rating_stats[["obrat_2025", "obrat_2026"]].plot(kind="bar", ax=ax, color=[COLORS[2], COLORS[3]])
        ax.set_title("Obrat podle ratingu")
        ax.set_ylabel("Kč")
        ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x/1e6:.1f}M"))
        ax.legend(["2025", "2026"])
        save_fig(fig, "05_rating.png")
        r.append("\n![rating](05_rating.png)")

    # Podle vlastníka
    if act["owner"].notna().any():
        r.append("\n### Podle obchodníka (vlastník firmy)")
        owner_stats = act.groupby("owner").agg(
            pocet=("id", "count"),
            obrat_2025=("obrat_2025", "sum"),
            obrat_2026=("obrat_2026", "sum"),
        ).sort_values("obrat_2025", ascending=False).head(15)
        r.append("")
        r.append("| Obchodník | Firem | Obrat 2025 | Obrat 2026 |")
        r.append("|-----------|------:|-----------:|-----------:|")
        for owner, row in owner_stats.iterrows():
            r.append(f"| {owner} | {row['pocet']:.0f} | {czk(row['obrat_2025'])} | {czk(row['obrat_2026'])} |")

        fig, ax = plt.subplots(figsize=(12, 6))
        owner_stats[["obrat_2025", "obrat_2026"]].plot(kind="barh", ax=ax, color=[COLORS[2], COLORS[3]])
        ax.set_title("Obrat podle obchodníka")
        ax.set_xlabel("Kč")
        ax.legend(["2025", "2026"])
        ax.invert_yaxis()
        save_fig(fig, "06_obchodnici.png")
        r.append("\n![obchodnici](06_obchodnici.png)")

    # =========================================================================
    # 7. NASTAVENÍ KLIENTŮ
    # =========================================================================
    r.append("\n## 7. Nastavení klientů")

    # Slevy
    slevy = act["sleva_pct"].dropna()
    if not slevy.empty:
        r.append(f"\n### Slevy")
        r.append(f"- Firem se slevou > 0: {(slevy > 0).sum()}")
        r.append(f"- Průměrná sleva (kde > 0): {slevy[slevy > 0].mean():.1f} %")
        r.append(f"- Medián slevy (kde > 0): {slevy[slevy > 0].median():.1f} %")
        r.append(f"- Max sleva: {slevy.max():.0f} %")

        fig, ax = plt.subplots(figsize=(8, 4))
        slevy[slevy > 0].hist(bins=20, ax=ax, edgecolor="white", color=COLORS[4])
        ax.set_title("Distribuce slev (kde sleva > 0)")
        ax.set_xlabel("Sleva %")
        ax.set_ylabel("Počet firem")
        save_fig(fig, "07_slevy.png")
        r.append("![slevy](07_slevy.png)")

        # Korelace sleva vs obrat
        valid = act[["sleva_pct", "obrat_2025"]].dropna()
        valid = valid[valid["sleva_pct"] > 0]
        if len(valid) > 10:
            fig, ax = plt.subplots(figsize=(8, 5))
            ax.scatter(valid["sleva_pct"], valid["obrat_2025"], alpha=0.4, color=COLORS[0])
            ax.set_xlabel("Sleva %")
            ax.set_ylabel("Obrat 2025 (Kč)")
            ax.set_title("Vztah: Sleva vs Obrat 2025")
            save_fig(fig, "07b_sleva_vs_obrat.png")
            r.append("![sleva_obrat](07b_sleva_vs_obrat.png)")

    # Splatnost
    splat = act["splatnost_dni"].dropna()
    if not splat.empty:
        r.append(f"\n### Splatnost faktur")
        r.append(f"- Průměr: {splat.mean():.0f} dní")
        r.append(f"- Medián: {splat.median():.0f} dní")
        vc = splat.value_counts().sort_index()
        r.append("")
        r.append("| Splatnost (dní) | Počet firem |")
        r.append("|----------------:|------------:|")
        for val, cnt in vc.items():
            r.append(f"| {val:.0f} | {cnt} |")

    # NP a Logo
    for col, label in [("np_ano", "NP ano"), ("logo_na_bal", "LOGO na bal.")]:
        s = act[col].dropna()
        if not s.empty:
            ano = s.sum()
            r.append(f"\n**{label}:** Ano: {int(ano)} | Ne: {int(len(s) - ano)}")

    # Tisk faktur
    tisk = act["pocet_tisk_faktur"].dropna()
    if not tisk.empty:
        r.append(f"\n### Počet tisk. faktur")
        vc = tisk.value_counts()
        for val, cnt in vc.items():
            r.append(f"- {val}: {cnt}")

    # =========================================================================
    # 8. POSLEDNÍ OBJEDNÁVKA
    # =========================================================================
    r.append("\n## 8. Poslední objednávka – analýza")
    dates = act["datum_posl_obj"].dropna()
    if not dates.empty:
        r.append(f"- Nejstarší: {dates.min().strftime('%Y-%m-%d')}")
        r.append(f"- Nejnovější: {dates.max().strftime('%Y-%m-%d')}")
        days_since = (pd.Timestamp.now() - dates).dt.days
        r.append(f"- Průměrný stáří posl. obj.: {days_since.mean():.0f} dní")
        r.append(f"- Medián stáří: {days_since.median():.0f} dní")

        # Kolik firem neobjednalo 90/180/365 dní
        for d in [90, 180, 365]:
            cnt = (days_since > d).sum()
            r.append(f"- Neobjednaly > {d} dní: {cnt} firem ({cnt/len(dates)*100:.1f} %)")

        fig, ax = plt.subplots(figsize=(10, 5))
        monthly = dates.dt.to_period("M").value_counts().sort_index()
        monthly.plot(kind="bar", ax=ax, color=COLORS[0], edgecolor="white")
        ax.set_title("Rozložení posl. objednávky v čase")
        ax.set_xlabel("Měsíc")
        ax.set_ylabel("Počet firem")
        # Zobraz jen každý 3. label
        ticks = ax.get_xticks()
        labels = [l.get_text() for l in ax.get_xticklabels()]
        ax.set_xticks(ticks[::3])
        ax.set_xticklabels(labels[::3], rotation=45)
        save_fig(fig, "08_posledni_obj.png")
        r.append("![posledni_obj](08_posledni_obj.png)")

    # Uhrazeno
    uhr = act["uhrazeno"].dropna()
    if not uhr.empty:
        ano = uhr.sum()
        r.append(f"\n**Uhrazeno (posl. obj.):** Ano: {int(ano)} | Ne: {int(len(uhr) - ano)}")

    # Částka posl. obj.
    castky = act["castka_posl_obj"].dropna()
    if not castky.empty:
        r.append(f"\n**Částka poslední objednávky:**")
        r.append(f"- Průměr: {czk(castky.mean())}")
        r.append(f"- Medián: {czk(castky.median())}")
        r.append(f"- Min: {czk(castky.min())} | Max: {czk(castky.max())}")

    # =========================================================================
    # 9. CHURN / RETENCE
    # =========================================================================
    r.append("\n## 9. Retence a churn")

    had_2024 = set(act[act["obrat_2024"] > 0]["id"])
    had_2025 = set(act[act["obrat_2025"] > 0]["id"])
    had_2026 = set(act[act["obrat_2026"] > 0]["id"])

    retained_25 = had_2024 & had_2025
    churned_25 = had_2024 - had_2025
    new_25 = had_2025 - had_2024

    retained_26 = had_2025 & had_2026
    churned_26 = had_2025 - had_2026
    new_26 = had_2026 - had_2025

    r.append(f"\n**2024 → 2025:**")
    r.append(f"- Udržení: {len(retained_25)} firem")
    r.append(f"- Ztracení (churn): {len(churned_25)} firem ({len(churned_25)/max(1,len(had_2024))*100:.1f} %)")
    r.append(f"- Noví: {len(new_25)} firem")
    if retained_25:
        ret_obrat = act[act["id"].isin(retained_25)]["obrat_2025"].sum()
        r.append(f"- Obrat udržených: {czk(ret_obrat)}")

    r.append(f"\n**2025 → 2026 (dosud):**")
    r.append(f"- Udržení: {len(retained_26)} firem")
    r.append(f"- Zatím neobjednali v 2026: {len(churned_26)} firem")
    r.append(f"- Noví v 2026: {len(new_26)} firem")

    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    for ax, (lbl, ret, churn, new) in zip(axes, [
        ("2024→2025", len(retained_25), len(churned_25), len(new_25)),
        ("2025→2026", len(retained_26), len(churned_26), len(new_26)),
    ]):
        ax.bar(["Udržení", "Churn", "Noví"], [ret, churn, new], color=[COLORS[1], COLORS[3], COLORS[0]])
        ax.set_title(f"Retence {lbl}")
        ax.set_ylabel("Počet firem")
        for i, v in enumerate([ret, churn, new]):
            ax.text(i, v, str(v), ha="center", va="bottom")
    save_fig(fig, "09_retence.png")
    r.append("\n![retence](09_retence.png)")

    # =========================================================================
    # 10. KORELAČNÍ MATICE
    # =========================================================================
    r.append("\n## 10. Korelace")
    num_cols = [f"obrat_{y}" for y in YEARS] + [f"pocet_obj_{y}" for y in YEARS] + ["sleva_pct", "splatnost_dni", "castka_posl_obj"]
    corr_df = act[num_cols].dropna(how="all")
    if len(corr_df) > 20:
        corr = corr_df.corr()
        fig, ax = plt.subplots(figsize=(12, 10))
        sns.heatmap(corr, annot=True, fmt=".2f", cmap="RdBu_r", center=0, ax=ax, square=True)
        ax.set_title("Korelační matice")
        save_fig(fig, "10_korelace.png")
        r.append("![korelace](10_korelace.png)")

    # =========================================================================
    # ULOŽENÍ
    # =========================================================================
    report_path = OUTPUT_DIR / "report.md"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(r))

    # CSV export
    act.to_csv(OUTPUT_DIR / "firmy_aktivni.csv", index=False)
    df.to_csv(OUTPUT_DIR / "firmy_vsechny.csv", index=False)

    return report_path


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("MOTMOT – RAYNET statistika")
    print("=" * 60)

    print("\n[1/3] Stahuji firmy...")
    companies = fetch_all_companies()

    with open(OUTPUT_DIR / "companies_raw.json", "w", encoding="utf-8") as f:
        json.dump(companies, f, ensure_ascii=False, indent=2)

    print("[2/3] Zpracovávám data...")
    df = build_dataframe(companies)

    print(f"[3/3] Generuji report a grafy...")
    report_path = generate_report(df)

    print(f"\n{'=' * 60}")
    print(f"HOTOVO!")
    print(f"  Report:  {report_path}")
    print(f"  Grafy:   {OUTPUT_DIR}/*.png")
    print(f"  CSV:     {OUTPUT_DIR}/firmy_aktivni.csv")
    print(f"  CSV:     {OUTPUT_DIR}/firmy_vsechny.csv")
    print(f"  Raw:     {OUTPUT_DIR}/companies_raw.json")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
