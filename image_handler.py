"""
ingestion/image_handler.py

Download images from URLs or local GEDCOM file references,
preserve/add metadata (caption, date, person name), and
prepare them for upload to Omeka.

Usage:
    from ingestion.image_handler import ImageHandler
    handler = ImageHandler(output_dir="data/images")
    saved_path = handler.download("https://...", person_name="John Smith", caption="Portrait c.1920")
    local_path = handler.prepare_local("path/from/gedcom.jpg", person_name="John Smith")
"""

from __future__ import annotations
import re
import hashlib
import shutil
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

import requests

try:
    from PIL import Image
    from PIL.ExifTags import TAGS
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# ── Data structure ─────────────────────────────────────────────────────────────

@dataclass
class ImageRecord:
    """Metadata + local path for a downloaded/prepared image."""
    local_path:  Path
    original_url: str = ""
    caption:     str  = ""
    date_str:    str  = ""
    person_name: str  = ""
    source:      str  = ""    # "gedcom", "familysearch", "ancestry", etc.
    width:       int  = 0
    height:      int  = 0
    mime_type:   str  = "image/jpeg"


# ── Handler ────────────────────────────────────────────────────────────────────

class ImageHandler:
    """
    Download remote images or copy/convert local images.
    Stores them in a structured directory:

        output_dir/
            {safe_person_name}/
                {hash}_{original_filename}.jpg
    """

    SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff", ".bmp", ".webp"}

    def __init__(self, output_dir: str | Path = "data/images"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    # ── Public methods ─────────────────────────────────────────────────────────

    def download(
        self,
        url: str,
        person_name: str = "",
        caption:     str = "",
        date_str:    str = "",
        source:      str = "",
        headers:     dict | None = None,
    ) -> Optional[ImageRecord]:
        """
        Download an image from a URL and save it locally.
        Returns an ImageRecord or None if download fails.
        """
        person_dir = self._person_dir(person_name)
        filename   = self._url_to_filename(url)
        dest       = person_dir / filename

        if dest.exists():
            print(f"  ↩ Image already downloaded: {dest.name}")
            return self._make_record(dest, url, caption, date_str, person_name, source)

        try:
            req_headers = {"User-Agent": "GenealogyBioApp/1.0"}
            if headers:
                req_headers.update(headers)
            resp = requests.get(url, headers=req_headers, timeout=20, stream=True)
            resp.raise_for_status()

            with open(dest, "wb") as f:
                for chunk in resp.iter_content(8192):
                    f.write(chunk)

            print(f"  ↓ Downloaded: {dest.name}")
            return self._make_record(dest, url, caption, date_str, person_name, source)

        except Exception as e:
            print(f"  ✗ Failed to download {url}: {e}")
            return None

    def prepare_local(
        self,
        source_path: str | Path,
        person_name: str = "",
        caption:     str = "",
        date_str:    str = "",
        source:      str = "gedcom",
    ) -> Optional[ImageRecord]:
        """
        Copy a locally-referenced image (e.g. from a GEDCOM FILE tag)
        into the managed output directory.
        """
        src = Path(source_path)
        if not src.exists():
            print(f"  ✗ Local image not found: {src}")
            return None

        if src.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
            print(f"  ✗ Unsupported image format: {src.suffix}")
            return None

        person_dir = self._person_dir(person_name)
        dest = person_dir / src.name
        if not dest.exists():
            shutil.copy2(src, dest)
            print(f"  ✓ Copied: {dest.name}")

        return self._make_record(dest, "", caption, date_str, person_name, source)

    def process_person_images(
        self,
        image_urls: list[str],
        person_name: str = "",
        auth_headers: dict | None = None,
    ) -> list[ImageRecord]:
        """
        Process all image references for a person.
        URLs starting with http are downloaded; others treated as local paths.
        """
        records = []
        for url_or_path in image_urls:
            if url_or_path.startswith("http://") or url_or_path.startswith("https://"):
                rec = self.download(url_or_path, person_name=person_name,
                                    headers=auth_headers)
            else:
                rec = self.prepare_local(url_or_path, person_name=person_name)
            if rec:
                records.append(rec)
        return records

    def get_dimensions(self, image_path: Path) -> tuple[int, int]:
        """Return (width, height) of an image, or (0,0) if unreadable."""
        if not PIL_AVAILABLE:
            return (0, 0)
        try:
            with Image.open(image_path) as img:
                return img.size
        except Exception:
            return (0, 0)

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _person_dir(self, person_name: str) -> Path:
        safe = re.sub(r'[^\w\-]', '_', person_name or "unknown")[:40]
        d = self.output_dir / safe
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _url_to_filename(self, url: str) -> str:
        """Derive a safe local filename from a URL."""
        url_hash = hashlib.md5(url.encode()).hexdigest()[:8]
        # Try to extract a sensible extension from the URL
        path_part = url.split("?")[0].split("/")[-1]
        ext = Path(path_part).suffix.lower()
        if ext not in self.SUPPORTED_EXTENSIONS:
            ext = ".jpg"
        base = re.sub(r'[^\w\-]', '_', Path(path_part).stem)[:30]
        return f"{url_hash}_{base}{ext}"

    def _make_record(
        self,
        path: Path,
        url: str,
        caption: str,
        date_str: str,
        person_name: str,
        source: str,
    ) -> ImageRecord:
        """Build an ImageRecord, including image dimensions if Pillow is available."""
        w, h = self.get_dimensions(path)
        mime = self._mime_from_path(path)
        return ImageRecord(
            local_path=path,
            original_url=url,
            caption=caption,
            date_str=date_str,
            person_name=person_name,
            source=source,
            width=w,
            height=h,
            mime_type=mime,
        )

    @staticmethod
    def _mime_from_path(path: Path) -> str:
        ext_map = {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".png": "image/png",  ".gif": "image/gif",
            ".tif": "image/tiff", ".tiff": "image/tiff",
            ".webp": "image/webp",
        }
        return ext_map.get(path.suffix.lower(), "image/jpeg")
