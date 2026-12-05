"""Project configuration loaded from environment variables."""
from pathlib import Path
import os
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

ZOTERO_BASE_URL = os.getenv(
    "ZOTERO_BASE_URL", "http://127.0.0.1:23119/api"
).rstrip("/")
ZOTERO_USER_ID = os.getenv("ZOTERO_USER_ID", "0")
ZOTERO_REQUEST_TIMEOUT = float(os.getenv("ZOTERO_REQUEST_TIMEOUT", "30"))

_workbook_value = os.getenv("WORKBOOK_PATH", "data/Main-Excel.xlsx").strip()
# Redirect the starter-template default from older .env files to the user's confirmed master.
if _workbook_value.replace("\\", "/").casefold() in {"data/review_data_template.xlsx", "review_data_template.xlsx"}:
    _workbook_value = "data/Main-Excel.xlsx"
_workbook_setting = Path(_workbook_value)
WORKBOOK_PATH = _workbook_setting if _workbook_setting.is_absolute() else PROJECT_ROOT / _workbook_setting

# AI provider selection. Keep the legacy Gemini variables available for older


GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
GAPGPT_API_KEY = os.getenv("GAPGPT_API_KEY", "").strip()
GAPGPT_BASE_URL = os.getenv("GAPGPT_BASE_URL", "https://api.gapgpt.app/v1").strip().rstrip("/")
GAPGPT_MODEL = os.getenv("GAPGPT_MODEL", GEMINI_MODEL).strip()
QWEN_API_KEY = os.getenv("QWEN_API_KEY", "").strip()
QWEN_BASE_URL = os.getenv("QWEN_BASE_URL", "").strip().rstrip("/")
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen3-14b").strip()
AI_PROVIDER = os.getenv("AI_PROVIDER", "gemini").strip().lower()
_provider_settings = {"gemini": (GEMINI_API_KEY, GEMINI_MODEL, ""), "gapgpt": (GAPGPT_API_KEY, GAPGPT_MODEL, GAPGPT_BASE_URL), "qwen": (QWEN_API_KEY, QWEN_MODEL, QWEN_BASE_URL)}
AI_API_KEY, AI_MODEL, AI_BASE_URL = _provider_settings.get(AI_PROVIDER, ("", "", ""))


BATCH_DELAY_SECONDS = float(os.getenv("BATCH_DELAY_SECONDS", "2"))
BATCH_DELAY_SECONDS = float(os.getenv("BATCH_DELAY_SECONDS", "2"))
