# Globe map data

The original `atlas-country-shapes.json` remains the lightweight world fallback.
Regional and detailed files derive from Natural Earth **5.1.2**, scales 1:50m and 1:10m, in the public domain. Sources:

- https://github.com/nvkelso/natural-earth-vector/tree/v5.1.2/geojson
- https://www.naturalearthdata.com/about/terms-of-use/

Only country names, geometry types and coordinates are retained. Douglas–Peucker tolerances are 0.015 degrees (regional) and 0.007 degrees (detail), coordinates rounded to four decimals. Closed rings retain at least four points; small islands are preserved. This is coastline/country-border detail, not street or satellite imagery. Natural Earth boundaries follow that dataset's administrative conventions.

Regenerate with `scripts/prepare_globe_assets.py --regional-source <ne_50m_admin_0_countries.geojson> --detail-source <ne_10m_admin_0_countries.geojson>`. These files are served locally and requested only when their zoom level is reached.
