"""
omeka/omeka_client.py

Upload biography HTML and associated images to an Omeka Classic instance
using the Omeka REST API.

Omeka Classic API docs:
  https://omeka.readthedocs.io/en/latest/Reference/api/

Each person biography becomes one Omeka Item with:
  - Dublin Core metadata (title, description, subject, date, identifier)
  - The HTML biography attached as a File
  - Each portrait/photo attached as additional Files

Usage:
    from omeka.omeka_client import OmekaClient

    client = OmekaClient()
    item_id = client.upload_biography(
        bio_html_path=Path("output/John_Smith.html"),
        person=person_record,
        bio_context=context,
        image_records=[...],
    )
    print(f"Uploaded to Omeka item #{item_id}")
"""

from __future__ import annotations
import json
import mimetypes
from pathlib import Path
from typing import Optional

import requests

try:
    from config import (
        OMEKA_BASE_URL, OMEKA_API_KEY, OMEKA_KEY_IDENTITY,
        OMEKA_COLLECTION_ID, OMEKA_ITEM_TYPE,
    )
except ImportError:
    import os
    OMEKA_BASE_URL      = os.getenv("OMEKA_BASE_URL", "http://localhost")
    OMEKA_API_KEY       = os.getenv("OMEKA_API_KEY", "")
    OMEKA_KEY_IDENTITY  = os.getenv("OMEKA_KEY_IDENTITY", "")
    OMEKA_COLLECTION_ID = int(os.getenv("OMEKA_COLLECTION_ID", "0"))
    OMEKA_ITEM_TYPE     = "Text"

from ingestion.gedcom_parser import PersonRecord


# Dublin Core element IDs (standard Omeka Classic defaults)
DC = {
    "title":       50,
    "subject":     49,
    "description": 41,
    "creator":     39,
    "source":      37,
    "publisher":   38,
    "date":        40,
    "rights":      47,
    "identifier":  43,
    "format":      44,
}


class OmekaClient:
    """
    Omeka Classic REST API client.

    Authentication uses API key + key identity, passed as query params
    (Omeka Classic doesn't use Bearer tokens — keys go in the URL).
    """

    def __init__(
        self,
        base_url:     str | None = None,
        api_key:      str | None = None,
        key_identity: str | None = None,
    ):
        self.base_url     = (base_url     or OMEKA_BASE_URL).rstrip("/")
        self.api_key      = api_key       or OMEKA_API_KEY
        self.key_identity = key_identity  or OMEKA_KEY_IDENTITY
        self._session     = requests.Session()

    # ── Connectivity check ─────────────────────────────────────────────────────

    def test_connection(self) -> bool:
        """
        Verify the Omeka API is reachable and credentials are valid.
        Returns True if the API responds with a 200.
        """
        try:
            resp = self._get("items", params={"per_page": 1})
            return resp.status_code == 200
        except Exception as e:
            print(f"Omeka connection test failed: {e}")
            return False

    # ── Main upload method ─────────────────────────────────────────────────────

    def upload_biography(
        self,
        bio_html_path: Path,
        person:        PersonRecord,
        bio_context:   dict,
        image_records: list | None = None,
        collection_id: int         = OMEKA_COLLECTION_ID,
    ) -> Optional[int]:
        """
        Upload a biography to Omeka Classic.

        1. Creates an Item with Dublin Core metadata.
        2. Attaches the HTML biography as a File.
        3. Attaches each image as an additional File.

        Returns the Omeka item ID (integer) or None on failure.
        """
        image_records = image_records or []

        print(f"\nUploading biography for {person.full_name} to Omeka...")

        # 1. Build item metadata
        item_data = self._build_item_data(person, bio_context, collection_id)

        # 2. Create the item
        resp = self._post("items", json_data=item_data)
        if resp.status_code not in (200, 201):
            print(f"✗ Failed to create Omeka item: {resp.status_code}\n{resp.text}")
            return None

        item = resp.json()
        item_id = item["id"]
        print(f"  ✓ Created Omeka item #{item_id}: {person.full_name}")

        # 3. Upload biography HTML
        if bio_html_path.exists():
            ok = self._upload_file(
                item_id=item_id,
                file_path=bio_html_path,
                title=f"Biography of {person.full_name}",
                mime_type="text/html",
            )
            if ok:
                print(f"  ✓ Attached biography HTML")

        # 4. Upload images
        for i, img_rec in enumerate(image_records):
            if img_rec.local_path.exists():
                title = img_rec.caption or f"Photo {i+1} of {person.full_name}"
                ok = self._upload_file(
                    item_id=img_rec.local_path,  # see below
                    file_path=img_rec.local_path,
                    title=title,
                    mime_type=img_rec.mime_type,
                    item_id_override=item_id,
                )
                if ok:
                    print(f"  ✓ Attached image: {img_rec.local_path.name}")

        return item_id

    def get_item(self, item_id: int) -> Optional[dict]:
        """Fetch a single Omeka item by ID."""
        resp = self._get(f"items/{item_id}")
        if resp.status_code == 200:
            return resp.json()
        return None

    def search_items(self, query: str) -> list[dict]:
        """
        Search Omeka items by Dublin Core text (title, description, etc.).
        Returns a list of item dicts.
        """
        resp = self._get("items", params={"search": query})
        if resp.status_code == 200:
            return resp.json()
        return []

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _build_item_data(
        self,
        person: PersonRecord,
        bio_context: dict,
        collection_id: int,
    ) -> dict:
        """Build the Omeka item JSON payload with Dublin Core metadata."""

        # Determine the item type ID
        item_type_id = self._get_item_type_id(OMEKA_ITEM_TYPE)

        element_texts = []

        def add_dc(element_id: int, text: str, html: bool = False):
            if text:
                element_texts.append({
                    "html":    html,
                    "text":    text,
                    "element": {"id": element_id},
                    "element_set": {"id": 1},  # Dublin Core set ID
                })

        # Title — "Biography of John Smith (1890–1954)"
        title = f"Biography of {person.full_name}"
        if person.life_span():
            title += f" ({person.life_span()})"
        add_dc(DC["title"], title)

        # Description — the summary sentence
        add_dc(DC["description"], bio_context.get("summary", ""))

        # Subject — surname (useful for Omeka browsing)
        if person.surname:
            add_dc(DC["subject"], person.surname)

        # Date — birth year
        if person.birth_year():
            add_dc(DC["date"], person.birth_year())

        # Creator — "Generated by Genealogy Biography App"
        add_dc(DC["creator"], "Genealogy Biography App")

        # Identifier — source + source ID
        if person.source_id:
            add_dc(DC["identifier"], f"{person.source}:{person.source_id}")

        # Source — birth place if available
        if person.birth and person.birth.place:
            add_dc(DC["source"], person.birth.place)

        # Rights
        add_dc(DC["rights"], "Family use only — not for redistribution.")

        item_data: dict = {
            "public":      True,
            "featured":    False,
            "element_texts": element_texts,
        }
        if item_type_id:
            item_data["item_type"] = {"id": item_type_id}
        if collection_id:
            item_data["collection"] = {"id": collection_id}

        return item_data

    def _upload_file(
        self,
        file_path: Path,
        title: str,
        mime_type: str,
        item_id_override: int | None = None,
        item_id: int | Path | None = None,
    ) -> bool:
        """
        Upload a file and attach it to an Omeka item.
        Returns True on success.
        """
        real_item_id = item_id_override or (item_id if isinstance(item_id, int) else None)
        if not real_item_id:
            return False

        file_metadata = {
            "item":            {"id": real_item_id},
            "element_texts": [{
                "html":    False,
                "text":    title,
                "element": {"id": DC["title"]},
                "element_set": {"id": 1},
            }],
        }

        with open(file_path, "rb") as fh:
            resp = self._session.post(
                f"{self.base_url}/api/files",
                params=self._auth_params(),
                data={"data": json.dumps(file_metadata)},
                files={"file": (file_path.name, fh, mime_type)},
            )

        if resp.status_code in (200, 201):
            return True
        print(f"  ✗ File upload failed ({resp.status_code}): {resp.text[:200]}")
        return False

    def _get_item_type_id(self, type_name: str) -> Optional[int]:
        """Look up an Omeka item type ID by name (e.g. 'Text')."""
        resp = self._get("item_types")
        if resp.status_code != 200:
            return None
        for t in resp.json():
            if t.get("name", "").lower() == type_name.lower():
                return t["id"]
        return None

    def _auth_params(self) -> dict:
        """Return API key query params required by Omeka Classic."""
        return {
            "key":      self.api_key,
            "key_text": self.key_identity,
        }

    def _get(self, endpoint: str, params: dict | None = None) -> requests.Response:
        p = self._auth_params()
        if params:
            p.update(params)
        return self._session.get(f"{self.base_url}/api/{endpoint}", params=p, timeout=30)

    def _post(self, endpoint: str, json_data: dict | None = None) -> requests.Response:
        return self._session.post(
            f"{self.base_url}/api/{endpoint}",
            params=self._auth_params(),
            json=json_data,
            timeout=30,
        )
