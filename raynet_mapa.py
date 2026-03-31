"""
RAYNET CRM – Mapa odběratelů (B2B)
====================================
python3 raynet_mapa.py
Otevře interaktivní HTML mapu v prohlížeči.
"""

import json
import folium
from folium.plugins import MarkerCluster
from pathlib import Path

OUTPUT_DIR = Path("output")

# ── Načtení dat ──────────────────────────────────────────────────────────────

with open(OUTPUT_DIR / "companies_raw.json", encoding="utf-8") as f:
    companies = json.load(f)

YEARS = {
    "2026": "26__5dc9a",
    "2025": "Suma_obj_b6fe7",
    "2024": "Suma_obj_223f3",
    "2023": "Suma_obj_fbca4",
}

# ── Příprava dat ─────────────────────────────────────────────────────────────

markers = []
for c in companies:
    pa = c.get("primaryAddress") or {}
    addr = pa.get("address") or {}
    lat = addr.get("lat")
    lng = addr.get("lng")
    if not lat or not lng:
        continue

    cf = c.get("customFields") or {}
    obraty = {}
    obrat_total = 0
    for year_label, key in YEARS.items():
        val = float(cf.get(key, 0) or 0)
        obraty[year_label] = val
        obrat_total += val

    if obrat_total == 0:
        continue  # jen aktivní firmy

    name = c.get("name", "?")
    city = addr.get("city", "")
    street = addr.get("street", "")
    rating = c.get("rating", "?")
    owner = (c.get("owner") or {}).get("fullName", "?")

    # Datum poslední objednávky
    datum_posl = cf.get("Datum_posl_87082", "")

    markers.append({
        "lat": lat,
        "lng": lng,
        "name": name,
        "city": city,
        "street": street,
        "rating": rating,
        "owner": owner,
        "obrat_total": obrat_total,
        "obraty": obraty,
        "datum_posl": datum_posl,
    })

print(f"Firem na mapě: {len(markers)}")

# ── Barvy podle obratu ───────────────────────────────────────────────────────

def get_color(obrat):
    if obrat >= 100_000:
        return "darkred"
    elif obrat >= 50_000:
        return "red"
    elif obrat >= 20_000:
        return "orange"
    elif obrat >= 5_000:
        return "blue"
    else:
        return "lightblue"

def get_radius(obrat):
    if obrat >= 100_000:
        return 12
    elif obrat >= 50_000:
        return 10
    elif obrat >= 20_000:
        return 8
    elif obrat >= 5_000:
        return 6
    else:
        return 4

# ── Mapa ─────────────────────────────────────────────────────────────────────

# Střed ČR
m = folium.Map(location=[49.8, 15.5], zoom_start=7, tiles="CartoDB positron")

# Cluster pro přehlednost
cluster = MarkerCluster(name="Firmy (cluster)", show=True)

# Také vrstva bez clusteru pro velké odběratele
big_layer = folium.FeatureGroup(name="Top odběratelé (> 50k Kč)", show=True)

for mk in markers:
    obrat_25 = mk["obraty"].get("2025", 0)
    obrat_26 = mk["obraty"].get("2026", 0)

    popup_html = f"""
    <div style="min-width:200px; font-family:sans-serif; font-size:13px;">
        <b style="font-size:14px;">{mk['name']}</b><br>
        📍 {mk['street']}, {mk['city']}<br>
        ⭐ Rating: {mk['rating']} | 👤 {mk['owner']}<br>
        <hr style="margin:5px 0;">
        <b>Obraty:</b><br>
        2023: {mk['obraty'].get('2023',0):,.0f} Kč<br>
        2024: {mk['obraty'].get('2024',0):,.0f} Kč<br>
        2025: {mk['obraty'].get('2025',0):,.0f} Kč<br>
        2026: {mk['obraty'].get('2026',0):,.0f} Kč<br>
        <b>Celkem: {mk['obrat_total']:,.0f} Kč</b><br>
        <hr style="margin:5px 0;">
        📅 Posl. obj.: {mk['datum_posl'] or 'N/A'}
    </div>
    """

    color = get_color(obrat_25)
    radius = get_radius(obrat_25)

    marker = folium.CircleMarker(
        location=[mk["lat"], mk["lng"]],
        radius=radius,
        color=color,
        fill=True,
        fill_color=color,
        fill_opacity=0.7,
        popup=folium.Popup(popup_html, max_width=300),
        tooltip=f"{mk['name']} ({obrat_25:,.0f} Kč / 2025)",
    )

    cluster.add_child(marker)

    # Velcí odběratelé i jako samostatná vrstva
    if obrat_25 >= 50_000:
        folium.CircleMarker(
            location=[mk["lat"], mk["lng"]],
            radius=radius + 3,
            color="darkred",
            fill=True,
            fill_color="darkred",
            fill_opacity=0.8,
            popup=folium.Popup(popup_html, max_width=300),
            tooltip=f"⭐ {mk['name']} ({obrat_25:,.0f} Kč)",
        ).add_to(big_layer)

m.add_child(cluster)
m.add_child(big_layer)

# Vrstvy podle vlastníka
owners = set(mk["owner"] for mk in markers)
for owner in sorted(owners):
    if owner == "?":
        continue
    layer = folium.FeatureGroup(name=f"👤 {owner}", show=False)
    for mk in markers:
        if mk["owner"] != owner:
            continue
        obrat_25 = mk["obraty"].get("2025", 0)
        folium.CircleMarker(
            location=[mk["lat"], mk["lng"]],
            radius=get_radius(obrat_25),
            color=get_color(obrat_25),
            fill=True,
            fill_color=get_color(obrat_25),
            fill_opacity=0.7,
            tooltip=f"{mk['name']} ({obrat_25:,.0f} Kč)",
            popup=f"<b>{mk['name']}</b><br>{mk['city']}",
        ).add_to(layer)
    m.add_child(layer)

# Legenda
legend_html = """
<div style="position: fixed; bottom: 30px; left: 30px; z-index: 1000;
     background: white; padding: 12px 16px; border-radius: 8px;
     box-shadow: 0 2px 8px rgba(0,0,0,0.3); font-family: sans-serif; font-size: 13px;">
    <b>MOTMOT – Mapa odběratelů</b><br>
    <span style="color:darkred;">⬤</span> > 100 000 Kč (obrat 2025)<br>
    <span style="color:red;">⬤</span> 50 000 – 100 000 Kč<br>
    <span style="color:orange;">⬤</span> 20 000 – 50 000 Kč<br>
    <span style="color:blue;">⬤</span> 5 000 – 20 000 Kč<br>
    <span style="color:lightblue;">⬤</span> < 5 000 Kč
</div>
"""
m.get_root().html.add_child(folium.Element(legend_html))

# Přepínač vrstev
folium.LayerControl(collapsed=False).add_to(m)

# Uložení
map_path = OUTPUT_DIR / "mapa_odberatelu.html"
m.save(str(map_path))
print(f"Mapa uložena: {map_path}")
print("Otevírám v prohlížeči...")

import webbrowser
webbrowser.open(f"file://{map_path.resolve()}")
