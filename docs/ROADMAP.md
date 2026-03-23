# Roadmap

## UI Features

- [x] Parcel profile pop-out link to open a dedicated Property Profile page in a new tab.
- [x] Property Profile page upgraded into a marketing view with a single-parcel map and parcel data table.
- [x] One-click privacy mode button to obscure parcel ID and owner name in the UI.

## Owner Enrichment

- [ ] Add an owner normalization layer to standardize raw owner strings across parcel records.
- [ ] Add owner clustering to group repeated owners across parcels and surface portfolio-style holdings near substations.
- [ ] Add owner-type classification to distinguish operators, developers, land banks, utilities, and government owners.
- [ ] Store confidence-scored owner enrichment fields alongside each parcel, including `parent_company`, `contact_candidates`, `owner_type`, and `confidence_score`.
- [ ] Add a manual research queue/export for county appraisal district, Secretary of State, and follow-up contact resolution.
- [ ] Keep owner resolution explicitly split into deterministic, probabilistic, and manual stages rather than presenting shell-entity resolution as fully automated.
