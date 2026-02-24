#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import pandas as pd


XLSX_NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pkgrel": "http://schemas.openxmlformats.org/package/2006/relationships",
}

TPIT_SHEETS = {
    "FutureTPIT020126NoCost",
    "PlannedTPIT020126NoCost",
    "CompletedTPIT020126NoCost",
}

DFW_COUNTIES = {"DALLAS", "TARRANT", "DENTON", "COLLIN"}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Analyze ERCOT TPIT workbook for transformer-based MW proxy insights.",
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Path to ERCOT TPIT .xlsx file.",
    )
    parser.add_argument(
        "--output-json",
        default="real_outputs/ercot_tpit_mw_insights.json",
        help="Output JSON summary path.",
    )
    parser.add_argument(
        "--output-csv",
        default="real_outputs/ercot_tpit_key_nodes.csv",
        help="Output CSV of key electrical nodes.",
    )
    parser.add_argument(
        "--output-dfw-csv",
        default="real_outputs/ercot_tpit_key_nodes_dfw.csv",
        help="Output CSV of DFW-focused key nodes.",
    )
    return parser.parse_args()


def _first_existing_column(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for name in candidates:
        if name in df.columns:
            return name
    return None


def _clean_text(value: object) -> str:
    text = str(value or "")
    return text.replace("_x000D_", " ").replace("\n", " ").strip()


def _to_numeric(value: object) -> float | None:
    text = _clean_text(value)
    if not text:
        return None
    matches = re.findall(r"-?\d+(?:\.\d+)?", text)
    if not matches:
        return None
    try:
        return float(matches[0])
    except ValueError:
        return None


def _extract_transformer_mva_from_text(text: str) -> float | None:
    if not text:
        return None
    if not re.search(r"transformer|autotransformer|xfmr|xfrmr|auto", text, flags=re.IGNORECASE):
        return None
    candidates: list[float] = []
    for match in re.finditer(r"(\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)*)\s*MVA", text, flags=re.IGNORECASE):
        chunk = match.group(1)
        for token in re.findall(r"\d+(?:\.\d+)?", chunk):
            try:
                candidates.append(float(token))
            except ValueError:
                continue
    if not candidates:
        return None
    return max(candidates)


def _infer_substation_name(title: str, terminal_from: str, terminal_to: str) -> str:
    t_from = _clean_text(terminal_from)
    t_to = _clean_text(terminal_to)
    t_title = _clean_text(title)
    if t_from and (not t_to or t_from.lower() == t_to.lower()):
        return t_from
    if t_title and "substation" in t_title.lower():
        head = t_title.split(":")[0].strip()
        head = re.sub(r"^(add|new|construct|establish|upgrade|install)\s+", "", head, flags=re.IGNORECASE)
        return head
    if t_from:
        return t_from
    return t_title[:120]


def _xlsx_read_shared_strings(zip_file: ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zip_file.namelist():
        return []
    root = ET.fromstring(zip_file.read("xl/sharedStrings.xml"))
    shared: list[str] = []
    for si in root.findall("main:si", XLSX_NS):
        shared.append("".join(t.text or "" for t in si.findall(".//main:t", XLSX_NS)))
    return shared


def _xlsx_cell_value(cell: ET.Element, shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get("t")
    if cell_type == "s":
        value_el = cell.find("main:v", XLSX_NS)
        if value_el is None or value_el.text is None:
            return ""
        try:
            idx = int(float(value_el.text))
        except ValueError:
            return ""
        return shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
    if cell_type == "inlineStr":
        return "".join(t.text or "" for t in cell.findall(".//main:t", XLSX_NS))
    value_el = cell.find("main:v", XLSX_NS)
    return "" if value_el is None or value_el.text is None else value_el.text


def _xlsx_sheet_to_records(
    zip_file: ZipFile,
    shared_strings: list[str],
    sheet_xml_path: str,
    sheet_name: str,
) -> list[dict[str, str]]:
    root = ET.fromstring(zip_file.read(sheet_xml_path))
    rows = root.findall(".//main:sheetData/main:row", XLSX_NS)
    row_map = {int(row.attrib.get("r", "0")): row for row in rows}
    header_row = row_map.get(2)
    if header_row is None:
        return []

    header_map: dict[str, str] = {}
    for cell in header_row.findall("main:c", XLSX_NS):
        ref = cell.attrib.get("r", "")
        col = re.sub(r"\d+", "", ref)
        header_map[col] = _xlsx_cell_value(cell, shared_strings)

    records: list[dict[str, str]] = []
    for row_num, row in row_map.items():
        if row_num < 3:
            continue
        record: dict[str, str] = {"_sheet": sheet_name, "_row": str(row_num)}
        has_value = False
        for cell in row.findall("main:c", XLSX_NS):
            ref = cell.attrib.get("r", "")
            col = re.sub(r"\d+", "", ref)
            value = _xlsx_cell_value(cell, shared_strings)
            if value:
                has_value = True
            record[header_map.get(col, col)] = value
        if has_value:
            records.append(record)
    return records


def load_tpit_dataframe(xlsx_path: Path) -> pd.DataFrame:
    with ZipFile(xlsx_path) as zf:
        shared_strings = _xlsx_read_shared_strings(zf)
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        relationships = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rid_to_target = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in relationships.findall("pkgrel:Relationship", XLSX_NS)
        }

        records: list[dict[str, str]] = []
        for sheet in workbook.findall("main:sheets/main:sheet", XLSX_NS):
            name = sheet.attrib.get("name", "")
            if name not in TPIT_SHEETS:
                continue
            rid = sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            target = rid_to_target.get(rid, "")
            if not target:
                continue
            xml_path = str(PurePosixPath("xl") / PurePosixPath(target.lstrip("/")))
            if xml_path not in zf.namelist():
                continue
            records.extend(_xlsx_sheet_to_records(zf, shared_strings, xml_path, name))
    return pd.DataFrame(records)


def build_key_nodes(df: pd.DataFrame) -> pd.DataFrame:
    project_num_col = "ERCOT Project Number"
    title_col = "Project Title (text, please start with location name first)"
    description_col = "Project Description (text)"
    comments_col = "Comments/Reasons for Delays/Changes/Speedup (text) (Optional)"
    from_col = 'Terminal "from" Location'
    to_col = 'Terminal "to" Location'
    status_col = 'Transmission Status "under construction, planned or conceptual"'
    owner_col = "Transmission Owner (text)"
    kv_col = "Service Level kV"
    mva_col = "Autotransformer Capacity (MVA)"
    county_start_col = "County Location for Substation or Starting Point for a Line"
    county_end_col = "County Location for Ending Point for a Line (Optional for Substation projects)"
    in_service_col = "Projected In-Service Date (Month/Yr)"

    out = pd.DataFrame()
    out["sheet"] = df.get("_sheet", "")
    out["project_id"] = df.get(project_num_col, "").map(_clean_text)
    out["project_title"] = df.get(title_col, "").map(_clean_text)
    out["project_description"] = df.get(description_col, "").map(_clean_text)
    out["project_comments"] = df.get(comments_col, "").map(_clean_text)
    out["terminal_from"] = df.get(from_col, "").map(_clean_text)
    out["terminal_to"] = df.get(to_col, "").map(_clean_text)
    out["project_status"] = df.get(status_col, "").map(_clean_text)
    out["transmission_owner"] = df.get(owner_col, "").map(_clean_text)
    out["projected_in_service"] = df.get(in_service_col, "").map(_clean_text)
    out["county_start"] = df.get(county_start_col, "").map(_clean_text)
    out["county_end"] = df.get(county_end_col, "").map(_clean_text)
    out["county"] = out["county_start"].where(out["county_start"].ne(""), out["county_end"])
    out["voltage_kv"] = pd.to_numeric(df.get(kv_col), errors="coerce")

    mva_from_col = pd.to_numeric(df.get(mva_col), errors="coerce")
    parsed_text_mva = (
        out["project_title"].fillna("")
        + " "
        + out["project_description"].fillna("")
        + " "
        + out["project_comments"].fillna("")
    ).map(_extract_transformer_mva_from_text)
    out["xfmr_mva"] = mva_from_col.combine_first(pd.to_numeric(parsed_text_mva, errors="coerce"))
    out["estimated_mw_capability"] = out["xfmr_mva"] * 0.95
    out["substation"] = [
        _infer_substation_name(title, t_from, t_to)
        for title, t_from, t_to in zip(out["project_title"], out["terminal_from"], out["terminal_to"])
    ]

    text_blob = (
        out["project_title"].fillna("")
        + " "
        + out["project_description"].fillna("")
        + " "
        + out["project_comments"].fillna("")
    ).str.lower()
    out["signal_large_load"] = text_blob.str.contains(
        r"large load|data center|customer sub|serve .*load|load serving|tesla",
        regex=True,
    )
    out["signal_generation"] = text_blob.str.contains(
        r"gen tie|generator|interconnect|solar|wind|bess|battery",
        regex=True,
    )
    out["signal_upgrade"] = text_blob.str.contains(
        r"upgrade|expand|expansion|add|replacement|replace|2nd|second|rebuild|reconductor|increase thermal",
        regex=True,
    )
    out["signal_constraint"] = text_blob.str.contains(
        r"constraint|congestion|delay|limit|overload|infeasible",
        regex=True,
    )

    out["notes"] = (
        out["signal_large_load"].map(lambda x: "large-load signal" if bool(x) else "")
        + out["signal_generation"].map(lambda x: ", generation signal" if bool(x) else "")
        + out["signal_upgrade"].map(lambda x: ", upgrade/expansion" if bool(x) else "")
        + out["signal_constraint"].map(lambda x: ", possible constraint/delay" if bool(x) else "")
    ).str.strip(", ").str.strip()

    return out


def run_analysis(input_path: Path) -> dict[str, object]:
    raw = load_tpit_dataframe(input_path)
    nodes = build_key_nodes(raw)
    nodes_with_capacity = nodes.loc[nodes["xfmr_mva"].fillna(0) > 0].copy()

    # Keep deterministic sort for output tables.
    nodes_with_capacity = nodes_with_capacity.sort_values(
        ["estimated_mw_capability", "voltage_kv", "substation"],
        ascending=[False, False, True],
    ).reset_index(drop=True)

    # DFW view.
    dfw_mask = (
        nodes_with_capacity["county_start"].str.upper().isin(DFW_COUNTIES)
        | nodes_with_capacity["county_end"].str.upper().isin(DFW_COUNTIES)
        | nodes_with_capacity["county"].str.upper().isin(DFW_COUNTIES)
    )
    dfw_nodes = nodes_with_capacity.loc[dfw_mask].copy().reset_index(drop=True)

    # Node-level ranking aggregation.
    ranking = (
        nodes_with_capacity.groupby(
            ["substation", "county", "voltage_kv"],
            dropna=False,
            as_index=False,
        )
        .agg(
            total_xfmr_mva=("xfmr_mva", "sum"),
            max_xfmr_mva=("xfmr_mva", "max"),
            estimated_mw_capability=("estimated_mw_capability", "sum"),
            project_count=("project_id", "nunique"),
            sample_status=("project_status", "first"),
        )
        .sort_values(["estimated_mw_capability", "max_xfmr_mva"], ascending=[False, False])
        .reset_index(drop=True)
    )

    ranking_dfw = ranking.loc[ranking["county"].fillna("").str.upper().isin(DFW_COUNTIES)].copy()

    summary = {
        "source_file": str(input_path),
        "parsed_at_utc": datetime.now(timezone.utc).isoformat(),
        "sheet_rows_parsed": raw["_sheet"].value_counts().to_dict(),
        "records_with_transformer_capacity": int(len(nodes_with_capacity)),
        "dfw_records_with_transformer_capacity": int(len(dfw_nodes)),
        "methodology": {
            "estimated_mw_formula": "estimated_mw_capability = 0.95 * xfmr_mva",
            "xfmr_mva_source_priority": [
                "Autotransformer Capacity (MVA) column",
                "Transformer-context MVA parsed from title/description/comments",
            ],
        },
        "signal_counts": {
            "large_load_rows": int(nodes["signal_large_load"].sum()),
            "generation_rows": int(nodes["signal_generation"].sum()),
            "upgrade_rows": int(nodes["signal_upgrade"].sum()),
            "constraint_rows": int(nodes["signal_constraint"].sum()),
        },
        "top_statewide_nodes_by_estimated_mw": ranking.head(15).to_dict(orient="records"),
        "top_dfw_nodes_by_estimated_mw": ranking_dfw.head(15).to_dict(orient="records"),
        "limitations": [
            "TPIT does not publish parcel-level available hosting capacity (deliverable MW) for a new load.",
            "Transformer/project MVA is not equivalent to immediately available MW for one customer.",
            "Queue position, breaker availability, and upgrade dependency are not resolved in TPIT alone.",
            "County-level placement does not guarantee proximity to a specific parcel.",
        ],
        "next_data_for_real_mw": [
            "Oncor/CenterPoint feasibility response tied to parcel and requested MW.",
            "Interconnection study outcome (timeline, required upgrades, cost responsibility).",
            "Substation-specific loading and breaker/bay availability from utility planning teams.",
            "ERCOT large-load process artifacts and any binding utility service commitments.",
        ],
    }

    return {
        "summary": summary,
        "nodes_with_capacity": nodes_with_capacity,
        "nodes_with_capacity_dfw": dfw_nodes,
    }


def main() -> int:
    args = _parse_args()
    input_path = Path(args.input).expanduser().resolve()
    if not input_path.exists():
        print(f"Input file not found: {input_path}")
        return 1

    result = run_analysis(input_path)
    output_json = Path(args.output_json).expanduser().resolve()
    output_csv = Path(args.output_csv).expanduser().resolve()
    output_dfw_csv = Path(args.output_dfw_csv).expanduser().resolve()
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    output_dfw_csv.parent.mkdir(parents=True, exist_ok=True)

    key_cols = [
        "substation",
        "county",
        "voltage_kv",
        "xfmr_mva",
        "estimated_mw_capability",
        "project_status",
        "notes",
        "project_id",
        "project_title",
        "transmission_owner",
        "projected_in_service",
    ]
    result["nodes_with_capacity"][key_cols].to_csv(output_csv, index=False)
    result["nodes_with_capacity_dfw"][key_cols].to_csv(output_dfw_csv, index=False)
    output_json.write_text(json.dumps(result["summary"], indent=2), encoding="utf-8")

    print(f"Wrote JSON summary: {output_json}")
    print(f"Wrote key nodes CSV: {output_csv}")
    print(f"Wrote DFW key nodes CSV: {output_dfw_csv}")
    print(
        "Counts:",
        {
            "records_with_transformer_capacity": result["summary"]["records_with_transformer_capacity"],
            "dfw_records_with_transformer_capacity": result["summary"]["dfw_records_with_transformer_capacity"],
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
