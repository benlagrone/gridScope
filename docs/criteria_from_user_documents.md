# Criteria Mapping From Supplied Documents

Source files:
- `/Users/benjaminlagrone/Downloads/德州全州数据中心土地收购标准.pdf`
- `/Users/benjaminlagrone/Downloads/Houston IAH 附近数据中心土地调研.pdf`
- `/Users/benjaminlagrone/Downloads/dallasemergency.zip` (`紧急土地采购要求.pdf`)

## Implemented profile

Config: `config.real.tx.iah10mi.groupa.yaml`

Applied filters:
- Geography: within 10 miles of IAH (`real_data/houston_iah_10mi_boundary.geojson`)
- Acreage: 20-50 acres
- Transmission voltage: >= 138 kV
- Transmission distance: <= 1 mile (1609 m)
- Flood overlap: 0% using FEMA NFHL polygons in
  `real_data/tx_houston/floodplain_fema_iah10mi.geojson`
  with `FEMA_EXCLUDE=Y` interpreted as ineligible flood-zone area
- Parcel contiguity ratio: >= 0.8

Scoring emphasis (aligned to power/flood/fiber priorities):
- Power proximity: max 40
- Flood safety: max 20
- Fiber proximity: max 15
- Acreage quality: max 10
- Water district: 0

## Not enforceable yet with current layers

These criteria are in the PDFs but are not currently hard-enforced in the pipeline with the active Houston dataset:
- Confirmed MW deliverability (for example, 20MW or 25-35MW) and energization timeline
- Substation distance preference (1-3 miles) when substation layer is absent
- FEMA 100-year vs 500-year flood zone classes (active flood layer is `AREAWATER`, not FEMA flood zones)
- Industrial zoning-only filter when parcel zoning field is unavailable
- Environmental contamination, wetlands, title/deed constraints, utility written confirmation

To enforce these, add: FEMA flood zones, substation GIS, parcel zoning attributes, and utility capacity data.
