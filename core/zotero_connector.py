"""Read-only client for Zotero Desktop's Local API.

This first version deliberately implements GET requests only. It cannot edit,
delete, or upload anything to the Zotero library.
"""
from __future__ import annotations

from typing import Any
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname
import requests


class ZoteroConnectionError(RuntimeError):
    """Raised when Zotero's local API cannot be reached or used."""


class ZoteroResourceNotFoundError(ZoteroConnectionError):
    """A specific Zotero item/child resource is missing; the library API is still reachable."""


class ZoteroAttachmentUnavailableError(ZoteroConnectionError):
    """A Zotero PDF attachment exists in metadata but is not locally accessible."""


class ZoteroLocalClient:
    def __init__(
        self,
        base_url: str,
        user_id: str = "0",
        timeout: float = 8.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.user_id = str(user_id)
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Zotero-API-Version": "3",
                "Accept": "application/json",
                "User-Agent": "Zotero-AI-Extractor/0.1",
            }
        )

    @property
    def items_url(self) -> str:
        return f"{self.base_url}/users/{self.user_id}/items"

    def _get(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        try:
            response = self.session.get(
                url,
                params=params,
                timeout=self.timeout,
                allow_redirects=False,
            )
        except requests.exceptions.ConnectionError as exc:
            raise ZoteroConnectionError(
                "Could not connect to Zotero at localhost:23119. "
                "Open Zotero Desktop and enable the Local API option in "
                "Settings > Advanced."
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise ZoteroConnectionError(
                f"Zotero did not respond within {self.timeout:g} seconds."
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise ZoteroConnectionError(f"Zotero request failed: {exc}") from exc

        if response.status_code == 403:
            raise ZoteroConnectionError(
                "Zotero returned 403 Forbidden. In Zotero, open "
                "Settings > Advanced and enable 'Allow other applications "
                "on this computer to communicate with Zotero'."
            )
        if response.status_code == 404:
            if "/items/" in url:
                raise ZoteroResourceNotFoundError(
                    f"Zotero item resource was not found: {url}. This study should be reviewed; "
                    "the Local API itself may still be working."
                )
            raise ZoteroConnectionError(
                f"Zotero returned 404 for API route {url}. Check the Local API base URL "
                "http://127.0.0.1:23119/api."
            )
        if not response.ok:
            raise ZoteroConnectionError(
                f"Zotero returned HTTP {response.status_code}: "
                f"{response.text[:300]}"
            )
        return response

    def get_items(
        self,
        limit: int = 10,
        start: int = 0,
        item_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return a page of library items. Attachments and notes are included by default."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if start < 0:
            raise ValueError("start must be zero or greater")

        params: dict[str, Any] = {"limit": limit, "start": start, "format": "json"}
        if item_type:
            params["itemType"] = item_type
        response = self._get(self.items_url, params=params)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ZoteroConnectionError(
                "Zotero returned a response that was not valid JSON."
            ) from exc
        if not isinstance(payload, list):
            raise ZoteroConnectionError(
                "Unexpected Zotero response: expected a JSON list of items."
            )
        return payload


    def get_all_items(
        self,
        limit: int = 100,
        item_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read all matching library items using Zotero's start/limit pagination."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        all_items: list[dict[str, Any]] = []
        start = 0
        while True:
            page = self.get_items(limit=limit, start=start, item_type=item_type)
            if not page:
                break
            all_items.extend(page)
            if len(page) < limit:
                break
            start += len(page)
        return all_items

    def get_item(self, item_key: str) -> dict[str, Any]:
        """Return one item by its Zotero key."""
        if not item_key or "/" in item_key:
            raise ValueError("A valid Zotero item key is required")
        response = self._get(f"{self.items_url}/{item_key}", params={"format": "json"})
        try:
            payload = response.json()
        except ValueError as exc:
            raise ZoteroConnectionError("Zotero returned invalid JSON.") from exc
        if not isinstance(payload, dict):
            raise ZoteroConnectionError("Unexpected single-item response from Zotero.")
        return payload


    def get_children(self, parent_key: str) -> list[dict[str, Any]]:
        """Return child items (including file attachments) for a parent item."""
        if not parent_key or "/" in parent_key:
            raise ValueError("A valid Zotero parent item key is required")
        response = self._get(
            f"{self.items_url}/{parent_key}/children",
            params={"format": "json"},
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ZoteroConnectionError("Zotero returned invalid child-item JSON.") from exc
        if not isinstance(payload, list):
            raise ZoteroConnectionError(
                "Unexpected child-item response: expected a JSON list."
            )
        return payload

    def get_attachment_path(self, attachment_key: str) -> Path:
        """Resolve a local attachment to its on-disk path without modifying it.

        Zotero Desktop's Local API responds to /file with a redirect to a
        file:// URL. The application reads that local file directly; it does
        not upload or alter the attachment.
        """
        if not attachment_key or "/" in attachment_key:
            raise ValueError("A valid Zotero attachment key is required")

        url = f"{self.items_url}/{attachment_key}/file"
        try:
            response = self.session.get(
                url, timeout=self.timeout, allow_redirects=False
            )
        except requests.exceptions.ConnectionError as exc:
            raise ZoteroConnectionError(
                "Could not connect to Zotero while resolving the attachment path."
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise ZoteroConnectionError(
                f"Zotero did not respond within {self.timeout:g} seconds."
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise ZoteroConnectionError(f"Zotero attachment request failed: {exc}") from exc

        if response.status_code == 404:
            raise ZoteroAttachmentUnavailableError(
                f"Zotero attachment {attachment_key} was not found or has no local file."
            )
        if response.status_code not in (301, 302, 303, 307, 308):
            if not response.ok:
                raise ZoteroConnectionError(
                    f"Zotero returned HTTP {response.status_code} while resolving the PDF."
                )
            raise ZoteroConnectionError(
                "Zotero did not return the expected local file redirect. "
                f"Received HTTP {response.status_code}."
            )

        location = response.headers.get("Location", "")
        parsed = urlparse(location)
        if parsed.scheme.lower() != "file":
            raise ZoteroAttachmentUnavailableError(
                "Zotero returned an unexpected attachment location. "
                "Expected a local file:// URL."
            )

        local_path = Path(url2pathname(parsed.path))
        if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
            local_path = Path(f"//{parsed.netloc}{local_path}")
        if not local_path.is_file():
            raise ZoteroAttachmentUnavailableError(
                "Zotero points to an attachment file that is not accessible on this "
                f"computer: {local_path}"
            )
        return local_path

    @staticmethod
    def item_title(item: dict[str, Any]) -> str:
        data = item.get("data", {})
        return str(data.get("title") or data.get("filename") or "[Untitled item]")
