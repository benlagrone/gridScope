from __future__ import annotations

import base64
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

try:
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import Resource, build
except ImportError:
    Credentials = None
    Resource = Any
    build = None

from .env_loader import load_project_dotenv

load_project_dotenv()


GMAIL_COMPOSE_SCOPE = ("https://www.googleapis.com/auth/gmail.compose",)
DEFAULT_GMAIL_WORKSPACE_DOMAIN = os.getenv("UI_ALLOWED_GMAIL_DOMAIN", "lecrownproperties.com").strip().lower()


class GmailDraftError(RuntimeError):
    """Base exception for Gmail draft creation failures."""


class GmailDraftConfigError(GmailDraftError):
    """Raised when Gmail draft creation is not configured."""


@dataclass(frozen=True)
class GmailDraftStatus:
    enabled: bool
    mailbox_email: str
    detail: str
    mode: str


def gmail_drafts_folder_url() -> str:
    return "https://mail.google.com/mail/u/0/#drafts"


def resolve_gmail_mailbox(sender_email: str = "") -> str:
    sender_email_norm = str(sender_email or "").strip()
    default_mailbox = str(os.getenv("UI_GMAIL_DEFAULT_MAILBOX", "")).strip()
    mailbox_candidate = sender_email_norm or default_mailbox
    if not mailbox_candidate:
        return ""
    if not mailbox_allowed_for_workspace(mailbox_candidate):
        return ""
    return mailbox_candidate


def allowed_gmail_workspace_domain() -> str:
    return DEFAULT_GMAIL_WORKSPACE_DOMAIN


def mailbox_allowed_for_workspace(email: str) -> bool:
    email_norm = str(email or "").strip().lower()
    if not email_norm or "@" not in email_norm:
        return False
    if not DEFAULT_GMAIL_WORKSPACE_DOMAIN:
        return True
    return email_norm.rsplit("@", 1)[-1] == DEFAULT_GMAIL_WORKSPACE_DOMAIN


def gmail_draft_status(sender_email: str = "") -> GmailDraftStatus:
    sender_email_norm = str(sender_email or "").strip()
    if sender_email_norm and not mailbox_allowed_for_workspace(sender_email_norm):
        return GmailDraftStatus(
            enabled=False,
            mailbox_email="",
            mode="disabled",
            detail=(
                f"Sender Email must use the @{allowed_gmail_workspace_domain()} Workspace domain "
                "for Gmail draft routing."
            ),
        )
    mailbox_email = resolve_gmail_mailbox(sender_email)
    if not mailbox_email:
        return GmailDraftStatus(
            enabled=False,
            mailbox_email="",
            mode="disabled",
            detail=(
                f"Set Sender Email in the sidebar to a @{allowed_gmail_workspace_domain()} mailbox "
                "to target the Gmail account for draft creation."
            ),
        )
    if Credentials is None or build is None:
        return GmailDraftStatus(
            enabled=False,
            mailbox_email=mailbox_email,
            mode="disabled",
            detail=(
                "Google API dependencies are unavailable in this runtime. "
                "Install `google-api-python-client` and `google-auth-oauthlib`."
            ),
        )
    try:
        service_account_info = _service_account_info()
    except GmailDraftConfigError as exc:
        return GmailDraftStatus(
            enabled=False,
            mailbox_email=mailbox_email,
            mode="disabled",
            detail=str(exc),
        )
    if service_account_info is None:
        return GmailDraftStatus(
            enabled=False,
            mailbox_email=mailbox_email,
            mode="disabled",
            detail=(
                "Direct Gmail draft creation is not configured. Set "
                "`UI_GMAIL_SERVICE_ACCOUNT_JSON_B64`, `UI_GMAIL_SERVICE_ACCOUNT_JSON`, or "
                "`UI_GMAIL_SERVICE_ACCOUNT_FILE` with a domain-wide delegated service account."
            ),
        )
    return GmailDraftStatus(
        enabled=True,
        mailbox_email=mailbox_email,
        mode="delegated_service_account",
        detail=(
            "Direct Gmail draft creation is enabled via delegated Gmail API credentials. "
            "Drafts will be created in the target mailbox and require manual send."
        ),
    )


def create_gmail_draft(
    draft_row: Mapping[str, Any],
    *,
    mailbox_email: str = "",
) -> dict[str, str]:
    mailbox_email_norm = resolve_gmail_mailbox(mailbox_email or str(draft_row.get("sender_email", "")))
    if not mailbox_email_norm:
        raise GmailDraftConfigError(
            f"A target @{allowed_gmail_workspace_domain()} Gmail mailbox is required. "
            "Set Sender Email in the sidebar or `UI_GMAIL_DEFAULT_MAILBOX`."
        )

    service = _gmail_service(mailbox_email_norm)
    raw_message = _encode_gmail_message(
        recipient=str(draft_row.get("utility_contact_email", "")).strip(),
        subject=str(draft_row.get("draft_subject", "")).strip(),
        body=str(draft_row.get("draft_body", "")).strip(),
        sender_name=str(draft_row.get("sender_name", "")).strip(),
        sender_email=str(draft_row.get("sender_email", "")).strip(),
    )
    try:
        response = (
            service.users()
            .drafts()
            .create(
                userId="me",
                body={"message": {"raw": raw_message}},
            )
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        raise GmailDraftError(_format_gmail_api_error(exc, mailbox_email_norm)) from exc

    message_payload = response.get("message", {}) if isinstance(response, Mapping) else {}
    return {
        "mailbox_email": mailbox_email_norm,
        "draft_id": str(response.get("id", "") if isinstance(response, Mapping) else ""),
        "message_id": str(message_payload.get("id", "")),
        "thread_id": str(message_payload.get("threadId", "")),
        "recipient": str(draft_row.get("utility_contact_email", "")).strip(),
        "subject": str(draft_row.get("draft_subject", "")).strip(),
    }


def create_gmail_drafts(
    draft_rows: Iterable[Mapping[str, Any]],
    *,
    mailbox_email: str = "",
) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for draft_row in draft_rows:
        results.append(create_gmail_draft(draft_row, mailbox_email=mailbox_email))
    return results


def _gmail_service(mailbox_email: str) -> Resource:
    if Credentials is None or build is None:
        raise GmailDraftConfigError(
            "Google API dependencies are unavailable in this runtime."
        )
    service_account_info = _service_account_info()
    if service_account_info is None:
        raise GmailDraftConfigError(
            "Gmail draft creation credentials are missing. "
            "Set `UI_GMAIL_SERVICE_ACCOUNT_JSON_B64`, `UI_GMAIL_SERVICE_ACCOUNT_JSON`, or `UI_GMAIL_SERVICE_ACCOUNT_FILE`."
        )
    try:
        credentials = Credentials.from_service_account_info(
            service_account_info,
            scopes=list(GMAIL_COMPOSE_SCOPE),
            subject=mailbox_email,
        )
    except TypeError:
        credentials = Credentials.from_service_account_info(
            service_account_info,
            scopes=list(GMAIL_COMPOSE_SCOPE),
        ).with_subject(mailbox_email)
    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


def _encode_gmail_message(
    *,
    recipient: str,
    subject: str,
    body: str,
    sender_name: str = "",
    sender_email: str = "",
) -> str:
    message = EmailMessage()
    if recipient:
        message["To"] = recipient
    if subject:
        message["Subject"] = subject
    sender_email_norm = str(sender_email or "").strip()
    sender_name_norm = str(sender_name or "").strip()
    if sender_email_norm:
        message["From"] = formataddr((sender_name_norm, sender_email_norm)) if sender_name_norm else sender_email_norm
    message.set_content(body or "")
    return base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")


def _service_account_info() -> dict[str, Any] | None:
    for env_name in ("UI_GMAIL_SERVICE_ACCOUNT_JSON_B64", "UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON_B64"):
        raw_b64 = str(os.getenv(env_name, "")).strip()
        if not raw_b64:
            continue
        try:
            decoded = base64.b64decode(raw_b64).decode("utf-8")
            return json.loads(decoded)
        except Exception as exc:  # noqa: BLE001
            raise GmailDraftConfigError(
                f"Invalid base64 JSON in `{env_name}`."
            ) from exc

    for env_name in ("UI_GMAIL_SERVICE_ACCOUNT_JSON", "UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON"):
        raw_json = str(os.getenv(env_name, "")).strip()
        if not raw_json:
            continue
        try:
            return json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise GmailDraftConfigError(f"Invalid JSON in `{env_name}`.") from exc

    for env_name in (
        "UI_GMAIL_SERVICE_ACCOUNT_FILE",
        "UI_GOOGLE_SHEETS_SERVICE_ACCOUNT_FILE",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ):
        raw_path = str(os.getenv(env_name, "")).strip()
        if not raw_path:
            continue
        path = Path(raw_path).expanduser()
        if not path.exists():
            raise GmailDraftConfigError(f"Credentials file pointed by `{env_name}` was not found: {path}")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise GmailDraftConfigError(f"Credentials file pointed by `{env_name}` is not valid JSON: {path}") from exc
    return None


def _format_gmail_api_error(exc: Exception, mailbox_email: str) -> str:
    exc_text = str(exc).strip()
    lower_text = exc_text.lower()
    if "delegation denied" in lower_text or "unauthorized_client" in lower_text:
        return (
            f"Gmail API delegation is not authorized for `{mailbox_email}`. "
            "Enable domain-wide delegation on the service account and authorize the "
            "`https://www.googleapis.com/auth/gmail.compose` scope in Google Workspace Admin."
        )
    if "mail service not enabled" in lower_text or "gmail" in lower_text and "not been used" in lower_text:
        return (
            "Gmail API is not enabled for this Google Cloud project. "
            "Enable the Gmail API in the project before creating drafts."
        )
    if exc_text:
        return f"Gmail draft creation failed for `{mailbox_email}`: {exc_text}"
    return f"Gmail draft creation failed for `{mailbox_email}`."
