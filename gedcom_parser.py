"""
ingestion/gedcom_parser.py

Parse a GEDCOM file (.ged) exported from Ancestry, FamilySearch, Gramps,
or Family Tree Maker and return structured PersonRecord objects.

Usage:
    from ingestion.gedcom_parser import GedcomParser

    parser = GedcomParser("data/gedcom_samples/my_tree.ged")
    people = parser.get_all_people()           # list of PersonRecord dicts
    person = parser.find_person("Smith, John") # search by name
    person = parser.get_person_by_id("I0001")  # by GEDCOM individual ID
"""

from __future__ import annotations
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional
import re

try:
    import ged4py.parser as ged4
    GED4PY_AVAILABLE = True
except ImportError:
    GED4PY_AVAILABLE = False


# ── Data structures ────────────────────────────────────────────────────────────

@dataclass
class EventRecord:
    """A single life event (birth, death, marriage, etc.)."""
    event_type: str          # e.g. "BIRT", "DEAT", "MARR", "RESI"
    date_str:   str  = ""    # raw GEDCOM date string, e.g. "15 JUN 1923"
    place:      str  = ""
    notes:      str  = ""

    @property
    def label(self) -> str:
        labels = {
            "BIRT": "Birth", "DEAT": "Death", "MARR": "Marriage",
            "DIV":  "Divorce", "BURI": "Burial", "RESI": "Residence",
            "EMIG": "Emigration", "IMMI": "Immigration", "NATU": "Naturalization",
            "OCCU": "Occupation", "EDUC": "Education", "MILI": "Military service",
            "RETI": "Retirement", "EVEN": "Event",
        }
        return labels.get(self.event_type, self.event_type.title())


@dataclass
class PersonRecord:
    """
    Unified person record — source-agnostic.
    Populated by the GEDCOM parser, FamilySearch API client, or both.
    """
    source_id:    str  = ""   # GEDCOM @I0001@ or FS person ID
    source:       str  = ""   # "gedcom", "familysearch", "ancestry", etc.
    given_name:   str  = ""
    surname:      str  = ""
    suffix:       str  = ""   # Jr., Sr., III, etc.
    sex:          str  = ""   # M / F / U
    events:       list[EventRecord] = field(default_factory=list)
    father_id:    str  = ""
    mother_id:    str  = ""
    spouse_ids:   list[str]   = field(default_factory=list)
    child_ids:    list[str]   = field(default_factory=list)
    notes:        list[str]   = field(default_factory=list)
    image_urls:   list[str]   = field(default_factory=list)
    raw:          dict        = field(default_factory=dict)  # original parsed data

    @property
    def full_name(self) -> str:
        parts = [p for p in [self.given_name, self.surname, self.suffix] if p]
        return " ".join(parts) or "Unknown"

    @property
    def birth(self) -> Optional[EventRecord]:
        for e in self.events:
            if e.event_type == "BIRT":
                return e
        return None

    @property
    def death(self) -> Optional[EventRecord]:
        for e in self.events:
            if e.event_type == "DEAT":
                return e
        return None

    @property
    def marriages(self) -> list[EventRecord]:
        return [e for e in self.events if e.event_type == "MARR"]

    def birth_year(self) -> str:
        if self.birth and self.birth.date_str:
            m = re.search(r'\b(\d{4})\b', self.birth.date_str)
            return m.group(1) if m else ""
        return ""

    def death_year(self) -> str:
        if self.death and self.death.date_str:
            m = re.search(r'\b(\d{4})\b', self.death.date_str)
            return m.group(1) if m else ""
        return ""

    def life_span(self) -> str:
        b, d = self.birth_year(), self.death_year()
        if b and d:
            return f"{b}–{d}"
        if b:
            return f"b. {b}"
        if d:
            return f"d. {d}"
        return ""


# ── Parser ─────────────────────────────────────────────────────────────────────

class GedcomParser:
    """
    Parse a GEDCOM 5.5 / 5.5.1 file into PersonRecord objects.

    Works with exports from:
      - Ancestry (.ged)
      - FamilySearch (.ged)
      - Gramps (.ged or .gramps via GEDCOM export)
      - Family Tree Maker (.ged)
    """

    def __init__(self, gedcom_path: str | Path):
        self.path = Path(gedcom_path)
        if not self.path.exists():
            raise FileNotFoundError(f"GEDCOM file not found: {self.path}")
        self._people: dict[str, PersonRecord] = {}
        self._families: dict[str, dict] = {}
        self._parsed = False

    # ── Public API ─────────────────────────────────────────────────────────────

    def get_all_people(self) -> list[PersonRecord]:
        """Return every person in the GEDCOM file."""
        self._ensure_parsed()
        return list(self._people.values())

    def get_person_by_id(self, person_id: str) -> Optional[PersonRecord]:
        """Fetch by GEDCOM ID like '@I0001@' or just 'I0001'."""
        self._ensure_parsed()
        key = person_id.strip("@")
        return self._people.get(key)

    def find_person(self, name: str, fuzzy: bool = True) -> list[PersonRecord]:
        """
        Search for people by name.
        Accepts 'Surname, Given' or 'Given Surname' format.
        Returns a list (there may be multiple matches).
        """
        self._ensure_parsed()
        name_lower = name.lower()
        # Normalise "Smith, John" → "john smith" for comparison
        if "," in name_lower:
            parts = name_lower.split(",", 1)
            name_lower = f"{parts[1].strip()} {parts[0].strip()}"

        results = []
        for p in self._people.values():
            full = p.full_name.lower()
            if fuzzy:
                # Match if all query words appear somewhere in the full name
                words = name_lower.split()
                if all(w in full for w in words):
                    results.append(p)
            else:
                if full == name_lower:
                    results.append(p)
        return results

    def get_relatives(self, person: PersonRecord) -> dict:
        """
        Return a dict of relative PersonRecords for a given person:
        {father, mother, spouses: [], children: []}
        """
        self._ensure_parsed()
        return {
            "father":   self._people.get(person.father_id),
            "mother":   self._people.get(person.mother_id),
            "spouses":  [self._people[i] for i in person.spouse_ids  if i in self._people],
            "children": [self._people[i] for i in person.child_ids   if i in self._people],
        }

    # ── Internal parsing ───────────────────────────────────────────────────────

    def _ensure_parsed(self):
        if not self._parsed:
            self._parse()
            self._link_families()
            self._parsed = True

    def _parse(self):
        """
        Parse the raw GEDCOM file line-by-line.
        ged4py is used when available; falls back to a lightweight hand-rolled
        parser that handles the most common GEDCOM 5.5 constructs.
        """
        if GED4PY_AVAILABLE:
            self._parse_with_ged4py()
        else:
            self._parse_raw()

    def _parse_with_ged4py(self):
        """Parse using the ged4py library."""
        with ged4.GedcomReader(str(self.path)) as reader:
            for record in reader.records0("INDI"):
                person = self._indi_to_person(record)
                self._people[person.source_id] = person
            for record in reader.records0("FAM"):
                fam = self._fam_to_dict(record)
                self._families[fam["id"]] = fam

    def _indi_to_person(self, record) -> PersonRecord:
        """Convert a ged4py INDI record to a PersonRecord."""
        p = PersonRecord(
            source_id=record.xref_id.strip("@"),
            source="gedcom",
        )

        # Name
        name_rec = record.sub_tag("NAME")
        if name_rec:
            raw_name = name_rec.value or ""
            # GEDCOM surname is wrapped in /slashes/
            surname_match = re.search(r'/([^/]*)/', raw_name)
            p.surname    = surname_match.group(1).strip() if surname_match else ""
            p.given_name = re.sub(r'/[^/]*/', '', raw_name).strip()
            # Suffix may appear after the surname
            suffix_rec = name_rec.sub_tag("NSFX")
            if suffix_rec:
                p.suffix = suffix_rec.value or ""

        # Sex
        sex_rec = record.sub_tag("SEX")
        if sex_rec:
            p.sex = (sex_rec.value or "U").upper()

        # Events
        for tag in ["BIRT","DEAT","MARR","DIV","BURI","RESI","EMIG",
                    "IMMI","NATU","OCCU","EDUC","RETI","EVEN"]:
            for evt_rec in record.sub_tags(tag):
                event = EventRecord(event_type=tag)
                date_sub = evt_rec.sub_tag("DATE")
                if date_sub:
                    event.date_str = date_sub.value or ""
                plac_sub = evt_rec.sub_tag("PLAC")
                if plac_sub:
                    event.place = plac_sub.value or ""
                note_sub = evt_rec.sub_tag("NOTE")
                if note_sub:
                    event.notes = note_sub.value or ""
                p.events.append(event)

        # Notes
        for note_rec in record.sub_tags("NOTE"):
            if note_rec.value:
                p.notes.append(note_rec.value)

        # Object/media references (image URLs or file paths)
        for obj_rec in record.sub_tags("OBJE"):
            file_sub = obj_rec.sub_tag("FILE")
            if file_sub and file_sub.value:
                p.image_urls.append(file_sub.value)

        p.raw = {"xref_id": record.xref_id}
        return p

    def _fam_to_dict(self, record) -> dict:
        """Convert a ged4py FAM record to a plain dict."""
        fam: dict = {"id": record.xref_id.strip("@"), "husb": "", "wife": "", "children": []}
        husb = record.sub_tag("HUSB")
        if husb and husb.value:
            fam["husb"] = husb.value.strip("@")
        wife = record.sub_tag("WIFE")
        if wife and wife.value:
            fam["wife"] = wife.value.strip("@")
        for chil in record.sub_tags("CHIL"):
            if chil.value:
                fam["children"].append(chil.value.strip("@"))
        return fam

    def _parse_raw(self):
        """
        Fallback line-by-line parser (no external dependencies).
        Handles standard GEDCOM 5.5 / 5.5.1.
        """
        with open(self.path, encoding="utf-8-sig", errors="replace") as f:
            lines = f.readlines()

        current_record_type = None
        current_id          = None
        current_person      = None
        current_family      = None
        current_event       = None
        stack: list[tuple[int, str, str]] = []  # (level, tag, value)

        def peek_level():
            return stack[-1][0] if stack else -1

        for raw_line in lines:
            raw_line = raw_line.rstrip("\n\r")
            if not raw_line.strip():
                continue
            parts = raw_line.strip().split(" ", 2)
            if len(parts) < 2:
                continue
            try:
                level = int(parts[0])
            except ValueError:
                continue
            tag   = parts[1].upper() if len(parts) > 1 else ""
            value = parts[2] if len(parts) > 2 else ""

            # Level 0 — new top-level record
            if level == 0:
                current_event = None
                if tag.startswith("@") and len(parts) >= 3:
                    # Pattern: 0 @ID@ INDI  or  0 @ID@ FAM
                    rec_id   = tag.strip("@")
                    rec_type = value.upper()
                    if rec_type == "INDI":
                        current_record_type = "INDI"
                        current_id = rec_id
                        current_person = PersonRecord(source_id=rec_id, source="gedcom")
                        self._people[rec_id] = current_person
                        current_family = None
                    elif rec_type == "FAM":
                        current_record_type = "FAM"
                        current_id = rec_id
                        current_family = {"id": rec_id, "husb": "", "wife": "", "children": []}
                        self._families[rec_id] = current_family
                        current_person = None
                    else:
                        current_record_type = None
                        current_person = None
                        current_family = None
                continue

            # ── Inside an INDI record ──────────────────────────────────────────
            if current_record_type == "INDI" and current_person is not None:
                if level == 1:
                    current_event = None
                    if tag == "NAME":
                        surname_match = re.search(r'/([^/]*)/', value)
                        current_person.surname    = surname_match.group(1).strip() if surname_match else ""
                        current_person.given_name = re.sub(r'/[^/]*/', '', value).strip()
                    elif tag == "SEX":
                        current_person.sex = value.upper()
                    elif tag in ("BIRT","DEAT","MARR","DIV","BURI","RESI",
                                  "EMIG","IMMI","NATU","OCCU","EDUC","RETI","EVEN"):
                        current_event = EventRecord(event_type=tag)
                        current_person.events.append(current_event)
                    elif tag == "NOTE":
                        if value:
                            current_person.notes.append(value)
                    elif tag == "FAMS":  # family as spouse
                        current_person.spouse_ids.append(value.strip("@"))
                    elif tag == "FAMC":  # family as child
                        # store temporarily; resolved in _link_families
                        current_person.raw["famc"] = value.strip("@")
                elif level == 2 and current_event is not None:
                    if tag == "DATE":
                        current_event.date_str = value
                    elif tag == "PLAC":
                        current_event.place = value
                    elif tag == "NOTE":
                        current_event.notes = value
                elif level == 2 and tag == "CONC" and current_person.notes:
                    current_person.notes[-1] += value
                elif level == 2 and tag == "CONT" and current_person.notes:
                    current_person.notes[-1] += "\n" + value

            # ── Inside a FAM record ───────────────────────────────────────────
            elif current_record_type == "FAM" and current_family is not None:
                if level == 1:
                    if tag == "HUSB":
                        current_family["husb"] = value.strip("@")
                    elif tag == "WIFE":
                        current_family["wife"] = value.strip("@")
                    elif tag == "CHIL":
                        current_family["children"].append(value.strip("@"))

    def _link_families(self):
        """
        After parsing, resolve family relationships:
        each person's father_id, mother_id, and child_ids are filled in
        by cross-referencing FAM records.
        """
        for fam in self._families.values():
            husb_id = fam.get("husb", "")
            wife_id = fam.get("wife", "")
            children = fam.get("children", [])

            for child_id in children:
                child = self._people.get(child_id)
                if child:
                    if husb_id:
                        child.father_id = husb_id
                    if wife_id:
                        child.mother_id = wife_id

            # Add children to parent records
            if husb_id and husb_id in self._people:
                for c in children:
                    if c not in self._people[husb_id].child_ids:
                        self._people[husb_id].child_ids.append(c)
            if wife_id and wife_id in self._people:
                for c in children:
                    if c not in self._people[wife_id].child_ids:
                        self._people[wife_id].child_ids.append(c)
