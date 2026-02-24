# Power Data Sourcing (TX): Substations + Utility Capacity

This guide covers how to move from line-only proxy scoring to substation-aware proxy and utility-confirmed capacity enrichment.

## 1) Substation GIS Layer

### Option A: OSM Overpass (public fallback)
Use the script:

```bash
./venv/bin/python scripts/fetch_substations_osm.py \
  --bbox 25.84,-106.65,36.50,-93.51 \
  --output real_data/tx/substations.geojson
```

Then set config:

```yaml
layers:
  substation:
    path: /app/real_data/tx/substations.geojson
    id_field: NAME
    voltage_field: KV
```

### Option B: HIFLD (if available to your org)
- Metadata: https://catalog.data.gov/dataset/electric-substations
- Download/process into `real_data/tx/substations.geojson` with point geometry and ID/voltage fields.

### Option C: Geofabrik Energy Networks extracts (OSM-derived)
- Reference: https://www.geofabrik.de/data/energy-networks.html
- Download the relevant extract and normalize to:
  - `substation_id`
  - `name`
  - `kv`
  - point geometry

## 2) Utility Capacity Enrichment CSV

GridScope expects (default):
- `real_outputs/utility_capacity_enrichment.csv`
- It also writes a config-specific variant:
  - `real_outputs/utility_capacity_enrichment_<ranked_filename_stem>.csv`

Generate baseline enrichment from ranked output:

```bash
./venv/bin/python scripts/generate_utility_capacity_enrichment.py \
  --config config.real.tx.yaml \
  --target-mw 25
```

This produces proxy rows for every parcel and merges:
- Utility studies: `real_data/tx/utility_capacity_studies.csv` (optional)
- Manual overrides: `real_data/tx/manual_capacity_overrides.csv` (optional, highest priority)

## 3) Manual Overrides (real utility confirmations)

Optional file:
- `real_data/tx/manual_capacity_overrides.csv`

Recommended columns:
- `parcel_id`
- `capacity_confirmed_mw`
- `capacity_source`
- `updated_at`
- `capacity_confidence` (`utility` or `study`)
- `utility_name` (optional)
- `utility_note` (optional)
- `delivery_timeline_years` (optional)
- `upgrade_required` (`Y`/`N`, optional)

Example:

```csv
parcel_id,capacity_confirmed_mw,capacity_source,updated_at,capacity_confidence,utility_name,utility_note,delivery_timeline_years,upgrade_required
422436000A01A0000,25,Oncor feasibility email,2026-02-23T00:00:00Z,utility,ONCOR,Interconnection path identified,2,Y
```

## 4) UI Behavior

In Streamlit sidebar:
- Set `Utility Capacity CSV` to `real_outputs/utility_capacity_enrichment.csv`

In Ranked tab:
- Enable `Capacity-first only: require utility-confirmed >= 25MW`
- Optional: enable `Confidence filter: utility/study only`

This filters to utility-confirmed parcels only.

## 5) Useful References

- Overpass query examples: https://wiki.openstreetmap.org/wiki/Overpass_API/Overpass_API_by_Example
