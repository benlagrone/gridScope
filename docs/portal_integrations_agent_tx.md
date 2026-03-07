# Texas Data Center Development - Portal Integrations Agent Reference

This reference consolidates public portals used to validate utility, zoning, water, fiber, and regulatory readiness for Texas data center land.

## 1) Electric Utility Portals

### CenterPoint Energy (Houston Area)
- New Service / ESI ID Request: https://www.centerpointenergy.com/en-us/CustomerService/Pages/CNP_Forms/ESI_ID_Electric_Request.aspx?au=res&sa=HO
- Electric Service Request (ESR) Portal: https://esrportal.centerpointenergy.com/new-esr/
- Service Standards: https://www.centerpointenergy.com/en-us/documents/service-standards.pdf

### Oncor (DFW Area)
- New Construction Portal: https://www.oncor.com/newconstructionportal/new-service
- New Construction Resources: https://www.oncor.com/content/oncorwww/us/en/home/constructionanddevelopment/new-construction.html
- Transmission Interconnection Standard: https://www.oncor.com/content/dam/oncorwww/documents/about-us/transmission-system/determining-the-need-for-new-lines/Retail%20Customer%20-%20Oncor%20Standard%20520-106%20%28formerly%20500-251%29.pdf.coredownload.pdf

### AEP Texas
- New Service Portal: https://www.aeptexas.com/business/builders/newservice

## 2) ERCOT and State-Level Regulatory Portals

- ERCOT Large Load Integration: https://www.ercot.com/services/rq/large-load-integration
- ERCOT Large Load Working Group: https://www.ercot.com/committees/tac/llwg
- PUCT TDU Directory: https://www.puc.texas.gov/industry/electric/directories/tdu/search_tdu/Default.aspx

## 3) Planning and Zoning Portals

- City of Houston Planning and Development: https://www.houstonplanning.com/
- Harris County: https://www.harriscountytx.gov/
- Dallas Planning and Urban Design: https://dallascityhall.com/departments/pnv/Pages/default.aspx
- Dallas County: https://www.dallascounty.org/

## 4) Water and Public Works Portals

- Houston Water: https://www.houstonwater.org/
- Dallas Water Utilities: https://dallascityhall.com/departments/waterutilities/Pages/default.aspx

## 5) Fiber Provider Portals

- AT&T Business: https://www.business.att.com/
- Lumen: https://www.lumen.com/en-us/business.html
- Zayo: https://www.zayo.com/
- Crown Castle: https://www.crowncastle.com/

## 6) Automation and Agent Workflow

Use the Streamlit `Ranked` tab section `Portal Integrations Agent` to generate:

- `portal_agent_<parcel_id>.json`: automation payload with parcel context + selected portal targets.
- `portal_agent_brief_<parcel_id>.md`: execution brief for an autonomous agent.

Optional API trigger:

- Configure `MoltBot API URL` and `MoltBot Shared Secret`.
- Trigger endpoint path defaults to `/trigger/portal-validation`.
- If your agent uses a different route, update endpoint path in the UI before triggering.
