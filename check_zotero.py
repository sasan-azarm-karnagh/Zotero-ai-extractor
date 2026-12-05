"""Run this script to verify read-only access to Zotero Desktop."""
from config import ZOTERO_BASE_URL, ZOTERO_REQUEST_TIMEOUT, ZOTERO_USER_ID
from core.zotero_connector import ZoteroConnectionError, ZoteroLocalClient


def main() -> int:
    print("Zotero AI Extractor — local connection test")
    print(f"API: {ZOTERO_BASE_URL}")
    print("Mode: READ ONLY\n")

    client = ZoteroLocalClient(
        base_url=ZOTERO_BASE_URL,
        user_id=ZOTERO_USER_ID,
        timeout=ZOTERO_REQUEST_TIMEOUT,
    )

    try:
        items = client.get_items(limit=5)
    except ZoteroConnectionError as exc:
        print("CONNECTION FAILED")
        print(exc)
        return 1

    print("CONNECTION SUCCESSFUL")
    print(f"Items returned in this test: {len(items)}")
    print("\nSample records:")
    for index, item in enumerate(items, start=1):
        data = item.get("data", {})
        item_type = data.get("itemType", "unknown")
        key = data.get("key", "unknown")
        title = client.item_title(item)
        print(f"{index}. [{item_type}] {title}  (key: {key})")

    print("\nNo changes were made to your Zotero library.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
