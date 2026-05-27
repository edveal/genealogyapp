"""
config.py — Central configuration for Genealogy Biography App.

Copy this file to config.py and fill in your values.
All settings can also be set as environment variables (e.g. in a .env file).
"""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()  # reads .env file if present

# ── Project paths ──────────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).parent
DATA_DIR    = BASE_DIR / "data"
OUTPUT_DIR  = BASE_DIR / "output"
TEMPLATE_DIR = BASE_DIR / "templates"

# ── FamilySearch API ───────────────────────────────────────────────────────────
# Register a free developer app at https://www.familysearch.org/developers/
FS_CLIENT_ID     = os.getenv("FS_CLIENT_ID",     "YOUR_FAMILYSEARCH_CLIENT_ID")
FS_CLIENT_SECRET = os.getenv("FS_CLIENT_SECRET", "YOUR_FAMILYSEARCH_CLIENT_SECRET")
FS_REDIRECT_URI  = os.getenv("FS_REDIRECT_URI",  "http://localhost:8080/callback")
# Use "https://api.familysearch.org" for production,
# "https://api-intg.familysearch.org" for sandbox testing
FS_API_BASE      = os.getenv("FS_API_BASE",      "https://api.familysearch.org")

# ── Omeka Classic ──────────────────────────────────────────────────────────────
# Your Omeka instance URL (no trailing slash)
OMEKA_BASE_URL   = os.getenv("OMEKA_BASE_URL",   "http://your-omeka-site.org")
OMEKA_API_KEY    = os.getenv("OMEKA_API_KEY",    "YOUR_OMEKA_API_KEY")
# Key identity = the user the API key belongs to (visible in Omeka admin → API Keys)
OMEKA_KEY_IDENTITY = os.getenv("OMEKA_KEY_IDENTITY", "YOUR_KEY_IDENTITY")

# Dublin Core collection ID to add items to (0 = no collection)
OMEKA_COLLECTION_ID = int(os.getenv("OMEKA_COLLECTION_ID", "0"))

# ── Biography settings ─────────────────────────────────────────────────────────
# Item type name in Omeka that biographies will be filed under
OMEKA_ITEM_TYPE  = "Text"

# Default image to use when no portrait is available
DEFAULT_PORTRAIT = BASE_DIR / "data" / "no_portrait.png"
