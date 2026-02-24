# Texas Utility Capacity Info Guide (Houston + Dallas)

Use this guide to get real utility-capacity data (not just GIS proxy) for data center land targets.

## 1) Official Sources

### Houston Area (CenterPoint)
- ESI ID request: https://www.centerpointenergy.com/en-us/CustomerService/Pages/CNP_Forms/ESI_ID_Electric_Request.aspx?au=res&sa=HO
- ESR portal: https://esrportal.centerpointenergy.com/new-esr/
- Service standards: https://www.centerpointenergy.com/en-us/documents/service-standards.pdf

### Dallas / DFW (Oncor)
- New service portal: https://www.oncor.com/newconstructionportal/new-service
- New construction resources: https://www.oncor.com/content/oncorwww/us/en/home/constructionanddevelopment/new-construction.html
- Transmission interconnection standard (69kV+): https://www.oncor.com/content/dam/oncorwww/documents/about-us/transmission-system/determining-the-need-for-new-lines/Retail%20Customer%20-%20Oncor%20Standard%20520-106%20%28formerly%20500-251%29.pdf.coredownload.pdf

### State / Market (ERCOT + PUCT)
- ERCOT Large Load Integration: https://www.ercot.com/services/rq/large-load-integration
- ERCOT Large Load Working Group: https://www.ercot.com/committees/tac/llwg
- PUCT TDU directory: https://www.puc.texas.gov/industry/electric/directories/tdu/search_tdu/Default.aspx

## 2) What To Request Per Parcel

For each target parcel, request:
- Deliverable capacity in MW at the requested service point
- Whether utility confirms capacity for target load (e.g., 25MW)
- Required upgrades / interconnection scope
- Rough energization timeline
- Cost responsibility / contribution assumptions
- Contact person + source reference (ticket/email ID)

## 3) Required Parcel Keys

Your utility response must include a parcel key that matches pipeline output:
- `parcel_id` preferred
- Also accepted by app overlay loader: `Prop_ID` or `HCAD_NUM`

## 4) Feed Data Into The App

1. Copy template:
   - `docs/utility_capacity_enrichment.template.csv` -> `real_outputs/utility_capacity_enrichment.csv`
   - or generate proxy baseline automatically:
     - `python scripts/generate_utility_capacity_enrichment.py --config config.real.tx.yaml --target-mw 25`
   - optional study file:
     - `docs/utility_capacity_studies.template.csv` -> `real_data/tx/utility_capacity_studies.csv`
2. Fill rows with real utility responses.
3. In Streamlit sidebar, set `Utility Capacity CSV` to:
   - `real_outputs/utility_capacity_enrichment.csv`
   - or config-specific file: `real_outputs/utility_capacity_enrichment_<ranked_filename_stem>.csv`
4. In Ranked tab, keep:
   - `Capacity-first only: require utility-confirmed >= 25MW` = ON

## 5) Minimum CSV Fields (Recommended)

- `parcel_id`
- `capacity_confirmed_mw`
- `capacity_confidence` (`proxy`/`public_signal`/`utility_preliminary`/`interconnection_study`)
- `delivery_timeline_years` (optional)
- `estimated_delivery_year` (optional)
- `upgrade_required` (`Y`/`N`, optional)
- `capacity_source`
- `updated_at`
- `utility_note`

## 6) MW Inference Layer (Not Confirmed MW)

Ranked output now includes an inference-only layer:
- `inferred_mw_band` (`HIGH`/`MEDIUM`/`LOW`)
- `inferred_mw_score` (0-50 heuristic score)
- `inferred_mw_confidence` (`weak`/`moderate`/`strong`)
- `inferred_mw_estimated_range_mw` (heuristic range string)
- `substation_strength_score` (0-100)
- `substation_strength_tier` (`EHV_NODE`/`HV_NODE`/`WEAK_NODE`)
- `nearby_ehv_corridor_count` (within topology radius)

In Streamlit Ranked tab:
- `MW Likely Only (HIGH)` filters to strongest inferred parcels.
- `MW Likely HIGH+MEDIUM` gives a broader inferred shortlist.
- `Minimum substation strength score` further tightens node quality.

These are prioritization signals only, not utility commitments.

## 7) Interpretation

- GIS shortlist = spatially promising parcels.
- MW-likely shortlist = probabilistic MW plausibility from topology and upgrade signals.
- Utility-confirmed shortlist = parcels with confirmed MW and feasibility signal.
- Final site decision still requires legal/title, environmental, and commercial diligence.
