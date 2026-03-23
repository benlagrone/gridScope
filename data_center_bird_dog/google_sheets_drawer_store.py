from __future__ import annotations

import base64
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Iterable, Mapping

try:
    import google.auth
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import Resource, build
except ImportError:
    google = None
    Credentials = None
    Resource = Any
    build = None

from .env_loader import PROJECT_ROOT, load_project_dotenv

load_project_dotenv()


SHEETS_SCOPE = ("https://www.googleapis.com/auth/spreadsheets",)
HEADER_PROTECTION_DESCRIPTION = "GridScope Drawer Schema Header Lock"
DEFAULT_LOCAL_DRAWER_PATH = PROJECT_ROOT / "real_outputs" / "parcel_tracking_notes.csv"
DRAWER_RECORD_COLUMNS = (
    "parcel_id",
    "saved_at_utc",
    "saved_by",
    "status",
    "priority",
    "evaluation_outcome",
    "residential_adjacency_risk",
    "zoning_risk",
    "community_risk",
    "buildable_acres_estimate",
    "follow_up_date",
    "next_action",
    "notes",
    "owner_name",
    "address",
    "metro",
    "acreage",
    "score",
    "target_mw",
    "utility_name",
    "territory",
    "utility_contact_email",
    "utility_contact_phone",
    "source_config",
)

_TRUTHY = {"1", "true", "t", "yes", "y", "on"}


class DrawerStoreError(RuntimeError):
    """Base exception for parcel drawer persistence failures."""


class GoogleSheetsError(DrawerStoreError):
    """Base exception for Google Sheets drawer persistence failures."""


class GoogleSheetsConfigError(GoogleSheetsError):
    """Raised when Google Sheets configuration is missing or invalid."""


class GoogleSheetsSchemaError(GoogleSheetsError):
    """Raised when the target sheet headers do not match expected schema."""


@dataclass(frozen=True)
class DrawerSheetConfig:
    spreadsheet_id: str
    worksheet_title: str
    strict_schema: bool
    protect_header: bool
    protect_warning_only: bool
    protected_editor_emails: tuple[str, ...]


def drawer_sheet_is_configured() -> bool:
    return bool(os.getenv("UI_GOOGLE_SHEETS_SPREADSHEET_ID", "").strip())


def drawer_store_backend() -> str:
    return "google_sheets" if drawer_sheet_is_configured() else "local_file"


def drawer_local_store_path() -> Path:
    raw_path = os.getenv("UI_DRAWER_LOCAL_PATH", "").strip()
    if not raw_path:
        return DEFAULT_LOCAL_DRAWER_PATH
    path = Path(raw_path).expanduser()
    if path.is_absolute():
        return path
    return PROJECT_ROOT / path


def drawer_sheet_url() -> str | None:
    spreadsheet_id = os.getenv("UI_GOOGLE_SHEETS_SPREADSHEET_ID", "").strip()
    if not spreadsheet_id:
        return None
    return f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"


def drawer_record_columns() -> tuple[str, ...]:
    return DRAWER_RECORD_COLUMNS


def load_drawer_record(parcel_id: str) -> dict[str, str] | None:
    parcel_id_norm = str(parcel_id).strip()
    if not parcel_id_norm:
        return None
    return load_drawer_records((parcel_id_norm,)).get(parcel_id_norm)


def load_drawer_records(parcel_ids: Iterable[str]) -> dict[str, dict[str, str]]:
    normalized_ids = {str(parcel_id).strip() for parcel_id in parcel_ids if str(parcel_id).strip()}
    if not normalized_ids:
        return {}
    if not drawer_sheet_is_configured():
        return _load_local_drawer_records(normalized_ids)

    cfg = _load_config()
    svc = _sheets_service()
    _ensure_sheet_ready(svc, cfg)
    max_col = _column_number_to_letter(len(DRAWER_RECORD_COLUMNS))
    values = _read_values(
        svc=svc,
        spreadsheet_id=cfg.spreadsheet_id,
        a1_range=f"{_a1_sheet_prefix(cfg.worksheet_title)}A2:{max_col}",
    )
    records: dict[str, dict[str, str]] = {}
    for row in values:
        normalized = _normalize_row(row, width=len(DRAWER_RECORD_COLUMNS))
        record_parcel_id = normalized[0].strip()
        if record_parcel_id not in normalized_ids or record_parcel_id in records:
            continue
        records[record_parcel_id] = {
            col: normalized[idx] for idx, col in enumerate(DRAWER_RECORD_COLUMNS)
        }
    return records


def upsert_drawer_record(record: Mapping[str, Any]) -> dict[str, Any]:
    parcel_id_norm = str(record.get("parcel_id", "")).strip()
    if not parcel_id_norm:
        raise GoogleSheetsConfigError("`parcel_id` is required for drawer record persistence.")
    payload = _normalize_payload(record, parcel_id_norm)
    if not drawer_sheet_is_configured():
        return _upsert_local_drawer_record(payload)

    cfg = _load_config()
    svc = _sheets_service()
    _ensure_sheet_ready(svc, cfg)

    row_values = [payload.get(col, "") for col in DRAWER_RECORD_COLUMNS]
    max_col = _column_number_to_letter(len(DRAWER_RECORD_COLUMNS))
    row_number = _find_row_number_for_parcel(svc, cfg, parcel_id_norm)

    if row_number is None:
        response = (
            svc.spreadsheets()
            .values()
            .append(
                spreadsheetId=cfg.spreadsheet_id,
                range=f"{_a1_sheet_prefix(cfg.worksheet_title)}A:{max_col}",
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body={"values": [row_values]},
            )
            .execute()
        )
        updated_range = str(response.get("updates", {}).get("updatedRange", ""))
        parsed_row = _extract_row_number_from_a1(updated_range)
        return {
            "updated": False,
            "row_number": parsed_row,
            "record": payload,
            "worksheet_title": cfg.worksheet_title,
        }

    (
        svc.spreadsheets()
        .values()
        .update(
            spreadsheetId=cfg.spreadsheet_id,
            range=f"{_a1_sheet_prefix(cfg.worksheet_title)}A{row_number}:{max_col}{row_number}",
            valueInputOption="USER_ENTERED",
            body={"values": [row_values]},
        )
        .execute()
    )
    return {
        "updated": True,
        "row_number": row_number,
        "record": payload,
        "worksheet_title": cfg.worksheet_title,
    }


def _normalize_payload(record: Mapping[str, Any], parcel_id_norm: str) -> dict[str, str]:
    payload: dict[str, str] = {}
    for col in DRAWER_RECORD_COLUMNS:
        value = record.get(col, "")
        payload[col] = "" if value is None else str(value).strip()
    payload["parcel_id"] = parcel_id_norm
    if not payload["saved_at_utc"]:
        payload["saved_at_utc"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return payload


def _load_local_drawer_record(parcel_id: str) -> dict[str, str] | None:
    return _load_local_drawer_records({parcel_id}).get(parcel_id)


def _load_local_drawer_records(parcel_ids: set[str]) -> dict[str, dict[str, str]]:
    rows = _read_local_rows()
    records: dict[str, dict[str, str]] = {}
    for row in rows:
        record_parcel_id = str(row.get("parcel_id", "")).strip()
        if record_parcel_id not in parcel_ids or record_parcel_id in records:
            continue
        records[record_parcel_id] = {
            col: str(row.get(col, "")).strip() for col in DRAWER_RECORD_COLUMNS
        }
    return records


def _upsert_local_drawer_record(payload: Mapping[str, Any]) -> dict[str, Any]:
    parcel_id = str(payload.get("parcel_id", "")).strip()
    rows = _read_local_rows()
    updated = False
    row_index = len(rows)
    normalized_payload = {
        col: "" if payload.get(col) is None else str(payload.get(col, "")).strip()
        for col in DRAWER_RECORD_COLUMNS
    }
    for idx, row in enumerate(rows):
        if str(row.get("parcel_id", "")).strip() != parcel_id:
            continue
        rows[idx] = dict(normalized_payload)
        updated = True
        row_index = idx
        break
    if not updated:
        rows.append(dict(normalized_payload))
    _write_local_rows(rows)
    return {
        "updated": updated,
        "row_number": row_index + 2,
        "record": dict(normalized_payload),
        "worksheet_title": drawer_local_store_path().name,
        "store_path": str(drawer_local_store_path()),
    }


def _read_local_rows() -> list[dict[str, str]]:
    path = drawer_local_store_path()
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            rows: list[dict[str, str]] = []
            for row in reader:
                rows.append({col: str((row or {}).get(col, "")).strip() for col in DRAWER_RECORD_COLUMNS})
            return rows
    except OSError as exc:
        raise DrawerStoreError(f"Unable to read local tracking file `{path}`.") from exc


def _write_local_rows(rows: list[Mapping[str, Any]]) -> None:
    path = drawer_local_store_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DrawerStoreError(f"Unable to create local tracking directory for `{path}`.") from exc

    temp_path: Path | None = None
    try:
        with NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
            writer = csv.DictWriter(temp_file, fieldnames=list(DRAWER_RECORD_COLUMNS))
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {col: "" if row.get(col) is None else str(row.get(col, "")).strip() for col in DRAWER_RECORD_COLUMNS}
                )
        os.replace(temp_path, path)
    except OSError as exc:
        raise DrawerStoreError(f"Unable to write local tracking file `{path}`.") from exc
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)


def _load_config() -> DrawerSheetConfig:
    spreadsheet_id = os.getenv("UI_GOOGLE_SHEETS_SPREADSHEET_ID", "").strip()
    if not spreadsheet_id:
        raise GoogleSheetsConfigError(
            "Missing `UI_GOOGLE_SHEETS_SPREADSHEET_ID`. "
            "Set it to enable drawer data persistence."
        )
    worksheet_title = os.getenv("UI_GOOGLE_SHEETS_WORKSHEET", "parcel_drawer").strip() or "parcel_drawer"
    strict_schema = _env_bool("UI_GOOGLE_SHEETS_STRICT_SCHEMA", default=True)
    protect_header = _env_bool("UI_GOOGLE_SHEETS_PROTECT_HEADER", default=True)
    protect_warning_only = _env_bool("UI_GOOGLE_SHEETS_PROTECT_WARNING_ONLY", default=False)
    protected_editor_emails = tuple(
        email.strip()
        for email in os.getenv("UI_GOOGLE_SHEETS_PROTECTED_EDITOR_EMAILS", "").split(",")
        if email.strip()
    )
    return DrawerSheetConfig(
        spreadsheet_id=spreadsheet_id,
        worksheet_title=worksheet_title,
        strict_schema=strict_schema,
        protect_header=protect_header,
        protect_warning_only=protect_warning_only,
        protected_editor_emails=protected_editor_emails,
    )


@lru_cache(maxsize=1)
def _sheets_service() -> Resource:
    if google is None or Credentials is None or build is None:
        raise GoogleSheetsConfigError(
            "Google Sheets dependencies are not installed in this Python environment. "
            "Install `google-auth`, `google-auth-oauthlib`, `google-auth-httplib2`, and "
            "`google-api-python-client`, or disable drawer Sheets persistence."
        )

    service_account_info = _service_account_info()
    if service_account_info:
        credentials = Credentials.from_service_account_info(
            service_account_info,
            scopes=list(SHEETS_SCOPE),
        )
    else:
        try:
            credentials, _ = google.auth.default(scopes=list(SHEETS_SCOPE))
        except Exception as exc:  # noqa: BLE001
            raise GoogleSheetsConfigError(
                "Google Sheets credentials not found. Set one of: "
                "`UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON`, "
                "`UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_FILE`, or "
                "`GOOGLE_APPLICATION_CREDENTIALS`."
            ) from exc

    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def _service_account_info() -> dict[str, Any] | None:
    raw_b64 = os.getenv("UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64", "").strip()
    if raw_b64:
        try:
            return json.loads(base64.b64decode(raw_b64).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise GoogleSheetsConfigError(
                "Invalid base64 JSON in `UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64`."
            ) from exc

    raw_json = os.getenv("UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON", "").strip()
    if raw_json:
        try:
            return json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise GoogleSheetsConfigError(
                "Invalid JSON in `UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON`."
            ) from exc

    for env_name in ("UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_FILE", "GOOGLE_APPLICATION_CREDENTIALS"):
        raw_path = os.getenv(env_name, "").strip()
        if not raw_path:
            continue
        path = Path(raw_path)
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        except json.JSONDecodeError as exc:
            raise GoogleSheetsConfigError(
                f"Credentials file pointed by `{env_name}` is not valid JSON: {path}"
            ) from exc
    return None


def _ensure_sheet_ready(svc: Resource, cfg: DrawerSheetConfig) -> None:
    metadata = _spreadsheet_metadata(svc, cfg.spreadsheet_id)
    sheet = _sheet_by_title(metadata, cfg.worksheet_title)
    if sheet is None:
        _add_worksheet(svc, cfg.spreadsheet_id, cfg.worksheet_title)
        metadata = _spreadsheet_metadata(svc, cfg.spreadsheet_id)
        sheet = _sheet_by_title(metadata, cfg.worksheet_title)
        if sheet is None:
            raise GoogleSheetsError(
                f"Unable to create worksheet `{cfg.worksheet_title}` in spreadsheet `{cfg.spreadsheet_id}`."
            )

    sheet_id = int(sheet.get("properties", {}).get("sheetId", 0))
    frozen_rows = int(sheet.get("properties", {}).get("gridProperties", {}).get("frozenRowCount", 0))
    if frozen_rows < 1:
        _freeze_header_row(svc, cfg.spreadsheet_id, sheet_id)

    headers = _current_header_row(
        svc=svc,
        spreadsheet_id=cfg.spreadsheet_id,
        worksheet_title=cfg.worksheet_title,
    )
    expected_headers = list(DRAWER_RECORD_COLUMNS)
    if headers != expected_headers:
        has_existing_schema = any(cell.strip() for cell in headers)
        can_auto_extend = _header_is_prefix_of_expected(headers, expected_headers)
        if cfg.strict_schema and has_existing_schema and not can_auto_extend:
            raise GoogleSheetsSchemaError(
                "Google Sheet header schema was modified. "
                f"Expected: {expected_headers}. Found: {headers}. "
                "Restore the header row or disable strict mode with "
                "`UI_GOOGLE_SHEETS_STRICT_SCHEMA=false`."
            )
        _write_header_row(svc, cfg.spreadsheet_id, cfg.worksheet_title, expected_headers)

    if cfg.protect_header:
        _ensure_header_protected(svc, cfg, sheet_id)


def _spreadsheet_metadata(svc: Resource, spreadsheet_id: str) -> dict[str, Any]:
    try:
        return (
            svc.spreadsheets()
            .get(
                spreadsheetId=spreadsheet_id,
                fields="sheets(properties(sheetId,title,gridProperties),protectedRanges(protectedRangeId,description,range))",
            )
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        raise GoogleSheetsError(
            f"Unable to access spreadsheet `{spreadsheet_id}`. "
            "Share the sheet with the service account and verify permissions."
        ) from exc


def _sheet_by_title(metadata: Mapping[str, Any], worksheet_title: str) -> dict[str, Any] | None:
    for sheet in metadata.get("sheets", []):
        title = str(sheet.get("properties", {}).get("title", "")).strip()
        if title == worksheet_title:
            return dict(sheet)
    return None


def _add_worksheet(svc: Resource, spreadsheet_id: str, worksheet_title: str) -> None:
    (
        svc.spreadsheets()
        .batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "addSheet": {
                            "properties": {
                                "title": worksheet_title,
                                "gridProperties": {"frozenRowCount": 1},
                            }
                        }
                    }
                ]
            },
        )
        .execute()
    )


def _freeze_header_row(svc: Resource, spreadsheet_id: str, sheet_id: int) -> None:
    (
        svc.spreadsheets()
        .batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={
                "requests": [
                    {
                        "updateSheetProperties": {
                            "properties": {
                                "sheetId": sheet_id,
                                "gridProperties": {"frozenRowCount": 1},
                            },
                            "fields": "gridProperties.frozenRowCount",
                        }
                    }
                ]
            },
        )
        .execute()
    )


def _current_header_row(
    svc: Resource,
    spreadsheet_id: str,
    worksheet_title: str,
) -> list[str]:
    values = _read_values(
        svc=svc,
        spreadsheet_id=spreadsheet_id,
        a1_range=f"{_a1_sheet_prefix(worksheet_title)}1:1",
    )
    if not values:
        return []
    return [str(cell).strip() for cell in values[0]]


def _write_header_row(
    svc: Resource,
    spreadsheet_id: str,
    worksheet_title: str,
    headers: list[str],
) -> None:
    (
        svc.spreadsheets()
        .values()
        .update(
            spreadsheetId=spreadsheet_id,
            range=f"{_a1_sheet_prefix(worksheet_title)}1:1",
            valueInputOption="RAW",
            body={"values": [headers]},
        )
        .execute()
    )


def _ensure_header_protected(svc: Resource, cfg: DrawerSheetConfig, sheet_id: int) -> None:
    metadata = _spreadsheet_metadata(svc, cfg.spreadsheet_id)
    sheet = _sheet_by_title(metadata, cfg.worksheet_title)
    if sheet is None:
        return

    protected_ranges = sheet.get("protectedRanges", [])
    for protected_range in protected_ranges:
        description = str(protected_range.get("description", "")).strip()
        range_obj = protected_range.get("range", {})
        if (
            description == HEADER_PROTECTION_DESCRIPTION
            and int(range_obj.get("sheetId", -1)) == sheet_id
            and int(range_obj.get("startRowIndex", -1)) == 0
            and int(range_obj.get("endRowIndex", -1)) == 1
        ):
            return

    protected_payload: dict[str, Any] = {
        "range": {
            "sheetId": sheet_id,
            "startRowIndex": 0,
            "endRowIndex": 1,
            "startColumnIndex": 0,
            "endColumnIndex": len(DRAWER_RECORD_COLUMNS),
        },
        "description": HEADER_PROTECTION_DESCRIPTION,
        "warningOnly": bool(cfg.protect_warning_only),
    }
    if cfg.protected_editor_emails:
        protected_payload["editors"] = {"users": list(cfg.protected_editor_emails)}

    try:
        (
            svc.spreadsheets()
            .batchUpdate(
                spreadsheetId=cfg.spreadsheet_id,
                body={"requests": [{"addProtectedRange": {"protectedRange": protected_payload}}]},
            )
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        raise GoogleSheetsError(
            "Failed to apply header protection in Google Sheets. "
            "Ensure the service account is owner/editor and can manage protected ranges, "
            "or disable with `UI_GOOGLE_SHEETS_PROTECT_HEADER=false`."
        ) from exc


def _find_row_number_for_parcel(
    svc: Resource,
    cfg: DrawerSheetConfig,
    parcel_id: str,
) -> int | None:
    values = _read_values(
        svc=svc,
        spreadsheet_id=cfg.spreadsheet_id,
        a1_range=f"{_a1_sheet_prefix(cfg.worksheet_title)}A2:A",
    )
    for idx, row in enumerate(values, start=2):
        if not row:
            continue
        if str(row[0]).strip() == parcel_id:
            return idx
    return None


def _read_values(svc: Resource, spreadsheet_id: str, a1_range: str) -> list[list[str]]:
    response = (
        svc.spreadsheets()
        .values()
        .get(
            spreadsheetId=spreadsheet_id,
            range=a1_range,
            majorDimension="ROWS",
        )
        .execute()
    )
    return response.get("values", [])


def _normalize_row(row: list[str], width: int) -> list[str]:
    normalized = [str(cell) for cell in row[:width]]
    if len(normalized) < width:
        normalized.extend([""] * (width - len(normalized)))
    return normalized


def _header_is_prefix_of_expected(headers: list[str], expected_headers: list[str]) -> bool:
    cleaned_headers = [str(cell).strip() for cell in headers]
    if not cleaned_headers:
        return True
    if len(cleaned_headers) > len(expected_headers):
        return False
    return cleaned_headers == expected_headers[: len(cleaned_headers)]


def _extract_row_number_from_a1(updated_range: str) -> int | None:
    if not updated_range:
        return None
    match = re.search(r"[A-Z]+(\d+)", updated_range)
    if not match:
        return None
    return int(match.group(1))


def _a1_sheet_prefix(worksheet_title: str) -> str:
    escaped = worksheet_title.replace("'", "''")
    return f"'{escaped}'!"


def _column_number_to_letter(column_number: int) -> str:
    if column_number < 1:
        raise ValueError("Column number must be >= 1.")
    output = ""
    remainder = column_number
    while remainder:
        remainder, chunk = divmod(remainder - 1, 26)
        output = chr(65 + chunk) + output
    return output


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUTHY
