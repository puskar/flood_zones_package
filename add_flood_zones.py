"""
Add FEMA Flood Zones to Greenwich CT Real Estate Assessment Excel
----------------------------------------------------------------
Requirements: pip install geopandas pandas openpyxl requests shapely

Usage: python add_flood_zones.py
  - Place this script in the same folder as:
      - 2025_Real_Estate_Assessment.xlsx
      - flood_zones.shp (and companion files: .dbf, .shx, .prj, .cpg)
  - Run: python add_flood_zones.py
  - Output: 2025_Real_Estate_Assessment_with_FloodZones.xlsx
"""

import pandas as pd
import geopandas as gpd
import requests
import re
import time
import os
import sys
from io import StringIO
from shapely.geometry import Point

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
EXCEL_IN  = os.path.join(SCRIPT_DIR, "2025_Real_Estate_Assessment.xlsx")
#EXCEL_IN  = os.path.join(SCRIPT_DIR, "test.xlsx")
EXCEL_OUT = os.path.join(SCRIPT_DIR, "2025_Real_Estate_Assessment_with_FloodZones.xlsx")
FLOOD_SHP = os.path.join(SCRIPT_DIR, "flood_zones.shp")

ZONE_DESCRIPTIONS = {
    "AE": "High Risk – 100-yr floodplain (BFE established)",
    "A":  "High Risk – 100-yr floodplain (no BFE)",
    "AO": "High Risk – shallow flooding (sheet flow)",
    "AH": "High Risk – shallow flooding (ponding)",
    "VE": "High Risk – coastal with wave action",
    "V":  "High Risk – coastal (no BFE)",
    "X":  "Moderate/Low Risk – outside 100-yr floodplain",
    "D":  "Undetermined risk",
}

def format_address(raw):
    """Convert 'AIKEN ROAD 0017' to '17 Aiken Road, Greenwich, CT 06830'"""
    parts = raw.strip().split()
    num_idx = next((i for i, p in enumerate(parts) if re.match(r'^\d{3,4}$', p)), None)
    if num_idx is None:
        return None
    street = ' '.join(parts[:num_idx]).title()
    num = parts[num_idx].lstrip('0') or '0'
    if num == '0':
        return None  # no house number = land parcel, skip
    return f"{num} {street}, Greenwich, CT 06830"

def batch_geocode(addresses, batch_size=9999):
    """Geocode using US Census Bureau batch geocoder (free, no API key)."""
    results = {}
    items = list(addresses.items())  # list of (parcel_addr, formatted_addr)

    for start in range(0, len(items), batch_size):
        chunk = items[start:start + batch_size]
        print(f"  Geocoding addresses {start+1}–{start+len(chunk)} of {len(items)}...")

        # Build CSV for Census batch geocoder
        csv_lines = ["Unique ID,Street address,City,State,ZIP"]
        for uid, (raw, fmt) in enumerate(chunk):
            if fmt:
                # parse out components
                m = re.match(r'^(.+),\s*Greenwich,\s*CT\s*(\d+)$', fmt)
                if m:
                    csv_lines.append(f'{start+uid},"{m.group(1)}",Greenwich,CT,{m.group(2)}')

        csv_data = '\n'.join(csv_lines)

        try:
            response = requests.post(
                'https://geocoding.geo.census.gov/geocoder/locations/addressbatch',
                files={'addressFile': ('addresses.csv', csv_data, 'text/csv')},
                data={'benchmark': 'Public_AR_Current', 'returntype': 'geographies',
                      'vintage': 'Current_Current', 'layers': '10'},
                timeout=120
            )
            #print(f"    Census geocoder response: {response.text}")
            response.raise_for_status()

            for line in response.text.strip().split('\n'):
                parts = line.split(',')
                #print(parts)
                if len(parts) >= 6 and parts[5].strip().lower() == '"match"':
                    #print(f"    Geocoding match found: {parts[1].strip().strip('"')}, {parts[2].strip()}, {parts[3].strip()} {parts[4].strip()}")
                    try:
                        uid = int(parts[0].strip().strip('"'))
                        #print(f"      Processing geocoding result for Unique ID {uid}...")
                        lon = float(parts[11].strip().strip('"'))
                        #print(f"        Parsed longitude: {lon}")
                        lat = float(parts[12].strip().strip('"'))
                        #print(f"        Parsed latitude: {lat}")
                        raw_addr = chunk[uid - start][0]
                        results[raw_addr] = (lat, lon)
                    except (ValueError, IndexError):
                        pass

        except Exception as e:
            print(f"  Warning: geocoding batch failed ({e}). Retrying in 5s...")
            time.sleep(5)

        time.sleep(1)  # be polite

    return results

def main():
    print("Loading assessment data...")
    df = pd.read_excel(EXCEL_IN)
    print(f"  {len(df):,} parcels loaded.")

    print("Loading FEMA flood zones shapefile...")
    flood = gpd.read_file(FLOOD_SHP)
    if flood.crs.to_epsg() != 4326:
        flood = flood.to_crs('EPSG:4326')
    print(f"  {len(flood):,} flood zone polygons loaded.")

    # Build unique address → formatted address mapping
    print("Formatting addresses...")
    unique_raw = df['Property Street'].unique()
    
    addr_map = {}  # raw -> formatted
    for raw in unique_raw:
        fmt = format_address(str(raw))
        addr_map[raw] = fmt

    # Geocode unique addresses that have a house number
    to_geocode = {raw: fmt for raw, fmt in addr_map.items() if fmt}
    print(f"  {len(to_geocode):,} unique addresses to geocode (skipping land parcels with no number).")

    print("Geocoding via US Census Bureau (free, no API key required)...")
    coords = batch_geocode(to_geocode)
    print(f"  Successfully geocoded {len(coords):,} of {len(to_geocode):,} addresses.")
    
    # Build GeoDataFrame of geocoded points
    print("Performing spatial join with FEMA flood zones...")
    records = []
    for raw, (lat, lon) in coords.items():
        records.append({'Property Street': raw, 'geometry': Point(lon, lat)})

    if not records:
        print("ERROR: No addresses were geocoded. Check your internet connection.")
        sys.exit(1)

    pts = gpd.GeoDataFrame(records, crs='EPSG:4326')

    # Spatial join
    joined = gpd.sjoin(pts, flood[['FLD_ZONE', 'ZONE_SUBTY', 'SFHA_TF', 'STATIC_BFE', 'geometry']],
                       how='left', predicate='within')

    # If a point falls in multiple zones (unlikely but possible), keep highest risk
    zone_rank = {'VE': 0, 'V': 1, 'AE': 2, 'A': 3, 'AO': 4, 'AH': 5, 'X': 6, 'D': 7}
    joined['zone_rank'] = joined['FLD_ZONE'].map(zone_rank).fillna(99)
    joined = joined.sort_values('zone_rank').drop_duplicates('Property Street', keep='first')

    # Build lookup dict
    flood_lookup = joined.set_index('Property Street').to_dict(orient='index')

    # Map back to main dataframe
    def get_field(raw, field, default=''):
        rec = flood_lookup.get(raw, {})
        return rec.get(field, default)

    df['Flood Zone'] = df['Property Street'].apply(lambda x: get_field(x, 'FLD_ZONE', 'Not Geocoded'))
    df['Flood Zone Description'] = df['Flood Zone'].map(ZONE_DESCRIPTIONS).fillna('')
    df['SFHA (Ins. Required)'] = df['Property Street'].apply(
        lambda x: 'Yes' if get_field(x, 'SFHA_TF') == 'T' else ('No' if get_field(x, 'FLD_ZONE') else ''))
    df['Zone Subtype'] = df['Property Street'].apply(
        lambda x: get_field(x, 'ZONE_SUBTY') if pd.notna(get_field(x, 'ZONE_SUBTY')) else '')
    df['Base Flood Elev (ft)'] = df['Property Street'].apply(
        lambda x: get_field(x, 'STATIC_BFE') if get_field(x, 'STATIC_BFE') not in ('', -9999.0) else '')

    # Clean up -9999 BFE values
    df['Base Flood Elev (ft)'] = df['Base Flood Elev (ft)'].replace(-9999.0, '')

    # Summary
    print("\nFlood zone summary:")
    print(df['Flood Zone'].value_counts().to_string())

    # Save to Excel with formatting
    print(f"\nSaving to {EXCEL_OUT}...")
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    df.to_excel(EXCEL_OUT, index=False, engine='openpyxl')

    wb = load_workbook(EXCEL_OUT)
    ws = wb.active

    # Header formatting
    header_fill = PatternFill('solid', start_color='1F497D')
    header_font = Font(name='Arial', bold=True, color='FFFFFF', size=10)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    ws.row_dimensions[1].height = 30

    # Flood zone column colors
    zone_colors = {
        'AE': 'FFB3C6', 'A': 'FFB3C6', 'AO': 'FFB3C6', 'AH': 'FFB3C6',
        'VE': 'FF6B6B', 'V': 'FF6B6B',
        'X': 'D9EAD3',
        'D': 'FFF2CC',
    }

    # Find flood zone column index
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    fz_col = headers.index('Flood Zone') + 1 if 'Flood Zone' in headers else None

    data_font = Font(name='Arial', size=9)
    light_fill = PatternFill('solid', start_color='DCE6F1')

    for i, row in enumerate(ws.iter_rows(min_row=2), start=2):
        for cell in row:
            cell.font = data_font
            if i % 2 == 0:
                cell.fill = light_fill

        # Color the flood zone cell
        if fz_col:
            fz_val = ws.cell(i, fz_col).value or ''
            if fz_val in zone_colors:
                ws.cell(i, fz_col).fill = PatternFill('solid', start_color=zone_colors[fz_val])

    # Column widths
    base_widths = [12, 30, 14, 14, 8, 14, 14, 14, 22, 8, 8, 10, 10]
    flood_widths = [12, 30, 20, 18, 12]
    all_widths = base_widths + flood_widths
    for i, w in enumerate(all_widths[:ws.max_column], 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions

    wb.save(EXCEL_OUT)
    print(f"Done! Saved: {EXCEL_OUT}")
    print(f"\nFlood zone columns added:")
    print("  • Flood Zone (e.g. AE, X, VE)")
    print("  • Flood Zone Description")
    print("  • SFHA (Ins. Required) – Yes/No")
    print("  • Zone Subtype (e.g. Floodway, 0.2% Annual Chance)")
    print("  • Base Flood Elev (ft) – where available")

if __name__ == '__main__':
    main()
