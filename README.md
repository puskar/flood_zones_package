Add FEMA Flood Zones to Greenwich CT Real Estate Assessment Excel
----------------------------------------------------------------
Requirements: `geopandas pandas openpyxl requests shapely`

Usage: `python add_flood_zones.py`
  - Place this script in the same folder as:
      - `2025_Real_Estate_Assessment.xlsx`
      - `flood_zones.shp` (and companion files: .dbf, .shx, .prj, .cpg)
  - Run: `python add_flood_zones.py`
  - Output: `2025_Real_Estate_Assessment_with_FloodZones.xlsx`

This is setup to use `uv` rather than `pip`, but you can use either in.