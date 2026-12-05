"""Application entry point for the local-first Zotero AI Extractor."""


def main() -> None:
    print("Zotero AI Extractor — Exposure_Groups batch edition")
    print("1. Test Zotero: python check_zotero.py")
    print("2. Test Gemini: python check_gemini.py")
    print("3. Extract one article draft: python extract_exposure_groups.py <PARENT_KEY>")
    print("4. Preview missing-study queue: python run_batch.py --start S0028 --limit 5")
    print("5. Auto-import only records that pass all gates:")
    print("   python run_batch.py --start S0028 --limit 5 --auto-import --retry-review")
    print("   Remove --limit 5 for the full queue; use --retry-review to retry held studies.")


if __name__ == "__main__":
    main()
