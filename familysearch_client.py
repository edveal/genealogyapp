"""
ingestion/familysearch_client.py

FamilySearch REST API client.
Handles OAuth2 authentication and fetches person records, relationships,
and media items in the FamilySearch Gedcomx JSON format.

Usage:
    from ingestion.familysearch_client import FamilySearchClient
    from ingestion.gedcom_parser import PersonRecord

    client = FamilySearchClient()
    client.authenticate()                      # opens browser for login
    person = client.get_person("XXXX-XXXX")   # fetch by FS person ID
    relatives = client.get_relatives("XXXX-XXXX")
"""

from __future__ import annotations
import os
import json
import webbrowser
import threading
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlencode, urlparse, parse_qs
from pathlib import Path
from typing import Optional

import requests

from ingestion.gedcom_parser import PersonRecord, EventRecord

try:
    from config import FS_CLIENT_ID, FS_CLIENT_SECRET, FS_REDIRECT_URI, FS_API_BASE
except ImportError:
    FS_CLIENT_ID     = os.getenv("FS_CLIENT_ID", "")
    FS_CLIENT_SECRET = os.getenv("FS_CLIENT_SECRET", "")
    FS_REDIRECT_URI  = os.getenv("FS_REDIRECT_URI", "http://localhost:8080/callback")
    FS_API_BASE      = os.getenv("FS_API_BASE", "https://api.familysearch.org")

# Token cache file — stored locally so you don't re-auth every run
TOKEN_CACHE = Path(__file__).parent.parent / "data" / ".fs_token.json"


# ── OAuth2 callback handler ────────────────────────────────────────────────────

class _CallbackHandler(BaseHTTPRequestHandler):
    """Tiny HTTP server that catches the OAuth2 redirect."""
    auth_code = None

    def do_GET(self):
        params = parse_qs(urlparse(self.path).query)
        if "code" in params:
            _CallbackHandler.auth_code = params["code"][0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<h2>Authentication successful! You can close this tab.</h2>")

    def log_message(self, format, *args):
        pass  # suppress server log noise


# ── Client ─────────────────────────────────────────────────────────────────────

class FamilySearchClient:
    """
    FamilySearch REST API v2 client.

    Authentication flow:
      1. Calls authenticate() which opens a browser to FamilySearch login.
      2. After login, FamilySearch redirects to localhost:8080/callback.
      3. The embedded server captures the auth code and exchanges it for tokens.
      4. Tokens are cached locally. Subsequent runs use the cached token.

    API reference: https://www.familysearch.org/developers/docs/api/
    """

    AUTHORIZE_URL = f"{FS_API_BASE}/cis-web/oauth2/v3/authorization"
    TOKEN_URL     = f"{FS_API_BASE}/cis-web/oauth2/v3/token"
    PERSONS_URL   = f"{FS_API_BASE}/platform/tree/persons"

    def __init__(self):
        self._access_token:  Optional[str] = None
        self._refresh_token: Optional[str] = None
        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/x-gedcomx-v1+json",
            "User-Agent": "GenealogyBioApp/1.0",
        })
        self._load_cached_token()

    # ── Authentication ─────────────────────────────────────────────────────────

    def authenticate(self) -> bool:
        """
        Full OAuth2 PKCE flow. Opens a browser window for the user to log in.
        Returns True if authentication succeeded.
        """
        if self._access_token and self._test_token():
            print("✓ Using cached FamilySearch token.")
            return True

        # Build authorization URL
        params = {
            "response_type": "code",
            "client_id":     FS_CLIENT_ID,
            "redirect_uri":  FS_REDIRECT_URI,
            "scope":         "openid profile email",
        }
        auth_url = f"{self.AUTHORIZE_URL}?{urlencode(params)}"

        # Start local callback server
        port = int(urlparse(FS_REDIRECT_URI).port or 8080)
        server = HTTPServer(("localhost", port), _CallbackHandler)
        server_thread = threading.Thread(target=server.handle_request)
        server_thread.start()

        print(f"\nOpening FamilySearch login in your browser...")
        print(f"If it doesn't open automatically, visit:\n  {auth_url}\n")
        webbrowser.open(auth_url)

        # Wait for callback (max 120s)
        server_thread.join(timeout=120)
        auth_code = _CallbackHandler.auth_code

        if not auth_code:
            print("✗ Authentication timed out.")
            return False

        # Exchange code for tokens
        resp = requests.post(self.TOKEN_URL, data={
            "grant_type":    "authorization_code",
            "code":          auth_code,
            "redirect_uri":  FS_REDIRECT_URI,
            "client_id":     FS_CLIENT_ID,
            "client_secret": FS_CLIENT_SECRET,
        })
        if resp.status_code != 200:
            print(f"✗ Token exchange failed: {resp.status_code} {resp.text}")
            return False

        data = resp.json()
        self._access_token  = data.get("access_token")
        self._refresh_token = data.get("refresh_token")
        self._save_token(data)
        self._session.headers["Authorization"] = f"Bearer {self._access_token}"
        print("✓ FamilySearch authentication successful.")
        return True

    def _test_token(self) -> bool:
        """Quick check: does the cached token still work?"""
        try:
            r = self._session.get(f"{FS_API_BASE}/platform/tree/current-person")
            return r.status_code == 200
        except Exception:
            return False

    def _load_cached_token(self):
        if TOKEN_CACHE.exists():
            try:
                data = json.loads(TOKEN_CACHE.read_text())
                self._access_token  = data.get("access_token")
                self._refresh_token = data.get("refresh_token")
                if self._access_token:
                    self._session.headers["Authorization"] = f"Bearer {self._access_token}"
            except Exception:
                pass

    def _save_token(self, data: dict):
        TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_CACHE.write_text(json.dumps(data, indent=2))

    # ── Person fetching ────────────────────────────────────────────────────────

    def get_person(self, person_id: str) -> Optional[PersonRecord]:
        """
        Fetch a single person by FamilySearch person ID (e.g. 'KWZM-ZHQ').
        Returns a PersonRecord or None if not found.
        """
        url  = f"{self.PERSONS_URL}/{person_id}"
        resp = self._session.get(url)
        if resp.status_code == 404:
            print(f"Person {person_id} not found in FamilySearch.")
            return None
        resp.raise_for_status()
        data = resp.json()
        persons = data.get("persons", [])
        if not persons:
            return None
        return self._gedcomx_person_to_record(persons[0])

    def search_persons(self, given_name: str = "", surname: str = "",
                       birth_year: str = "", birth_place: str = "") -> list[PersonRecord]:
        """
        Search FamilySearch tree by name and/or birth details.
        Returns up to 20 matches.
        """
        params: dict = {}
        q_parts = []
        if given_name:
            q_parts.append(f'givenName:"{given_name}"')
        if surname:
            q_parts.append(f'familyName:"{surname}"')
        if birth_year:
            q_parts.append(f'birthLikeDate:"{birth_year}"')
        if birth_place:
            q_parts.append(f'birthLikePlace:"{birth_place}"')
        if not q_parts:
            raise ValueError("At least one search parameter required.")
        params["q"] = " ".join(q_parts)

        url  = f"{FS_API_BASE}/platform/tree/search"
        resp = self._session.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()

        results = []
        for entry in data.get("entries", [])[:20]:
            content = entry.get("content", {}).get("gedcomx", {})
            for person_data in content.get("persons", []):
                results.append(self._gedcomx_person_to_record(person_data))
        return results

    def get_relatives(self, person_id: str) -> dict:
        """
        Fetch parents, spouses, and children for a person.
        Returns {'father': PersonRecord|None, 'mother': ..., 'spouses': [...], 'children': [...]}
        """
        url  = f"{self.PERSONS_URL}/{person_id}/relatives"
        resp = self._session.get(url)
        resp.raise_for_status()
        data = resp.json()

        person_map: dict[str, PersonRecord] = {}
        for p in data.get("persons", []):
            rec = self._gedcomx_person_to_record(p)
            person_map[rec.source_id] = rec

        relationships = data.get("relationships", [])
        father: Optional[PersonRecord] = None
        mother: Optional[PersonRecord] = None
        spouses: list[PersonRecord]    = []
        children: list[PersonRecord]   = []

        for rel in relationships:
            rel_type = rel.get("type", "")
            p1_id = (rel.get("person1") or {}).get("resourceId", "")
            p2_id = (rel.get("person2") or {}).get("resourceId", "")

            if "ParentChild" in rel_type:
                if p1_id == person_id:
                    # Subject is parent
                    if p2_id in person_map:
                        children.append(person_map[p2_id])
                else:
                    # Subject is child; determine parent sex
                    parent = person_map.get(p1_id)
                    if parent:
                        if parent.sex == "M":
                            father = parent
                        elif parent.sex == "F":
                            mother = parent
            elif "Couple" in rel_type:
                spouse_id = p2_id if p1_id == person_id else p1_id
                if spouse_id in person_map:
                    spouses.append(person_map[spouse_id])

        return {
            "father": father, "mother": mother,
            "spouses": spouses, "children": children,
        }

    def get_portrait(self, person_id: str) -> Optional[str]:
        """
        Return the URL of the primary portrait for a person, or None.
        """
        url  = f"{self.PERSONS_URL}/{person_id}/portrait"
        resp = self._session.get(url, allow_redirects=False)
        if resp.status_code in (301, 302, 303, 307):
            return resp.headers.get("Location")
        return None

    # ── GedcomX → PersonRecord ─────────────────────────────────────────────────

    def _gedcomx_person_to_record(self, data: dict) -> PersonRecord:
        """Convert a GedcomX JSON person object to a PersonRecord."""
        p = PersonRecord(
            source_id=data.get("id", ""),
            source="familysearch",
        )

        # Name
        for name in data.get("names", []):
            for part in name.get("nameForms", [{}])[0].get("parts", []):
                ptype = part.get("type", "")
                if "Given" in ptype:
                    p.given_name = part.get("value", "")
                elif "Surname" in ptype:
                    p.surname    = part.get("value", "")
                elif "Suffix" in ptype:
                    p.suffix     = part.get("value", "")

        # Sex
        gender = data.get("gender", {}).get("type", "")
        if "Male" in gender:
            p.sex = "M"
        elif "Female" in gender:
            p.sex = "F"
        else:
            p.sex = "U"

        # Facts → Events
        for fact in data.get("facts", []):
            ftype = fact.get("type", "")
            tag   = self._fact_type_to_gedcom_tag(ftype)
            event = EventRecord(event_type=tag)
            event.date_str = (fact.get("date") or {}).get("original", "")
            event.place    = (fact.get("place") or {}).get("original", "")
            p.events.append(event)

        # Notes
        for note in data.get("notes", []):
            text = note.get("text", "")
            if text:
                p.notes.append(text)

        p.raw = data
        return p

    @staticmethod
    def _fact_type_to_gedcom_tag(fact_type: str) -> str:
        """Map a GedcomX fact type URI to a GEDCOM event tag."""
        mapping = {
            "Birth":         "BIRT",
            "Death":         "DEAT",
            "Marriage":      "MARR",
            "Divorce":       "DIV",
            "Burial":        "BURI",
            "Residence":     "RESI",
            "Emigration":    "EMIG",
            "Immigration":   "IMMI",
            "Naturalization":"NATU",
            "Occupation":    "OCCU",
            "Education":     "EDUC",
            "MilitaryService":"MILI",
            "Retirement":    "RETI",
        }
        for key, tag in mapping.items():
            if key in fact_type:
                return tag
        return "EVEN"
