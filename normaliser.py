"""
biography/normaliser.py

Merge PersonRecord objects from multiple sources (GEDCOM, FamilySearch, etc.)
into a single unified record. The normaliser resolves conflicts
(e.g. slightly different birth dates from Ancestry vs FamilySearch)
by applying a simple priority hierarchy:

    FamilySearch API  >  Ancestry API  >  GEDCOM export

Usage:
    from biography.normaliser import Normaliser
    from ingestion.gedcom_parser import PersonRecord

    norm = Normaliser()
    merged = norm.merge([gedcom_record, fs_record])
    bio_context = norm.build_bio_context(merged, relatives)
"""

from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Optional

from ingestion.gedcom_parser import PersonRecord, EventRecord


# Source priority — lower number = higher priority
SOURCE_PRIORITY = {
    "familysearch": 1,
    "ancestry":     2,
    "gedcom":       3,
    "gramps":       3,
    "ftm":          3,
}


# ── Normaliser ─────────────────────────────────────────────────────────────────

class Normaliser:
    """
    Merges one or more PersonRecord objects about the same individual
    into a single canonical record.
    """

    def merge(self, records: list[PersonRecord]) -> PersonRecord:
        """
        Merge multiple records about the same person.
        Higher-priority sources win for scalar fields (name, sex).
        Events are de-duplicated and merged.
        """
        if not records:
            raise ValueError("merge() requires at least one PersonRecord.")
        if len(records) == 1:
            return records[0]

        # Sort by source priority (best first)
        sorted_records = sorted(
            records,
            key=lambda r: SOURCE_PRIORITY.get(r.source, 99)
        )
        primary = sorted_records[0]

        merged = PersonRecord(
            source_id  = primary.source_id,
            source     = "merged",
            given_name = primary.given_name or self._first_non_empty(sorted_records, "given_name"),
            surname    = primary.surname    or self._first_non_empty(sorted_records, "surname"),
            suffix     = primary.suffix     or self._first_non_empty(sorted_records, "suffix"),
            sex        = primary.sex        or self._first_non_empty(sorted_records, "sex"),
            father_id  = primary.father_id  or self._first_non_empty(sorted_records, "father_id"),
            mother_id  = primary.mother_id  or self._first_non_empty(sorted_records, "mother_id"),
        )

        # Merge spouse and child IDs (union of all sources)
        for r in sorted_records:
            for sid in r.spouse_ids:
                if sid and sid not in merged.spouse_ids:
                    merged.spouse_ids.append(sid)
            for cid in r.child_ids:
                if cid and cid not in merged.child_ids:
                    merged.child_ids.append(cid)

        # Merge events — de-duplicate by (type, year)
        merged.events = self._merge_events(sorted_records)

        # Merge notes (deduplicate by content)
        seen_notes: set[str] = set()
        for r in sorted_records:
            for note in r.notes:
                key = note.strip()[:100]
                if key and key not in seen_notes:
                    seen_notes.add(key)
                    merged.notes.append(note)

        # Merge image URLs
        seen_images: set[str] = set()
        for r in sorted_records:
            for url in r.image_urls:
                if url and url not in seen_images:
                    seen_images.add(url)
                    merged.image_urls.append(url)

        return merged

    def build_bio_context(
        self,
        person: PersonRecord,
        relatives: dict | None = None,
        images: list | None = None,
    ) -> dict:
        """
        Build a Jinja2-ready context dictionary from a PersonRecord.

        relatives = {"father": PersonRecord, "mother": PersonRecord,
                     "spouses": [...], "children": [...]}
        images    = list of ImageRecord objects
        """
        relatives = relatives or {}
        images    = images    or []

        # Grouped events (excluding marriage — handled separately)
        event_types_to_skip = {"MARR", "DIV"}
        timeline = [
            e for e in person.events
            if e.event_type not in event_types_to_skip and (e.date_str or e.place)
        ]
        # Sort by year (events without a year go to end)
        timeline.sort(key=lambda e: self._sort_year(e.date_str))

        # Build spouse + marriage pairs
        marriages = []
        spouses   = relatives.get("spouses", []) or []
        marr_events = [e for e in person.events if e.event_type == "MARR"]
        for i, spouse in enumerate(spouses):
            marr = marr_events[i] if i < len(marr_events) else None
            marriages.append({
                "spouse": spouse,
                "event":  marr,
            })
        # If there are marriage events but no named spouses in relatives
        if not spouses and marr_events:
            for marr in marr_events:
                marriages.append({"spouse": None, "event": marr})

        # Prose summary sentence (used at top of biography)
        summary = self._build_summary(person, relatives)

        return {
            "person":    person,
            "father":    relatives.get("father"),
            "mother":    relatives.get("mother"),
            "marriages": marriages,
            "children":  relatives.get("children", []),
            "timeline":  timeline,
            "summary":   summary,
            "notes":     person.notes,
            "images":    images,
            "has_images": bool(images),
        }

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _first_non_empty(self, records: list[PersonRecord], attr: str) -> str:
        for r in records:
            val = getattr(r, attr, "")
            if val:
                return val
        return ""

    def _merge_events(self, records: list[PersonRecord]) -> list[EventRecord]:
        """
        Merge events from multiple sources.
        De-duplicate by (event_type, year) — prefer higher-priority source.
        """
        seen: dict[str, EventRecord] = {}  # key → best event so far

        for record in records:
            priority = SOURCE_PRIORITY.get(record.source, 99)
            for event in record.events:
                year = self._extract_year(event.date_str)
                key  = f"{event.event_type}:{year}"
                if key not in seen:
                    seen[key] = event
                else:
                    # Keep the one from the higher-priority source
                    existing_priority = SOURCE_PRIORITY.get(
                        getattr(seen[key], '_source', ''), 99
                    )
                    if priority < existing_priority:
                        seen[key] = event

        return list(seen.values())

    def _build_summary(self, person: PersonRecord, relatives: dict) -> str:
        """One-sentence biographical summary for the header card."""
        parts = []
        name = person.full_name

        birth = person.birth
        death = person.death

        # "John Smith was born on 15 June 1890 in Springfield, Illinois"
        intro = f"{name} was born"
        if birth:
            if birth.date_str:
                intro += f" on {self._format_date(birth.date_str)}"
            if birth.place:
                intro += f" in {birth.place}"
        parts.append(intro)

        # "…the child of James Smith and Mary Jones"
        father = relatives.get("father")
        mother = relatives.get("mother")
        if father or mother:
            parent_clause = "the child of "
            parent_names  = []
            if father:
                parent_names.append(father.full_name)
            if mother:
                parent_names.append(mother.full_name)
            parent_clause += " and ".join(parent_names)
            parts.append(parent_clause)

        # "…and died on 3 March 1954 in Chicago, Illinois"
        if death:
            death_clause = "and died"
            if death.date_str:
                death_clause += f" on {self._format_date(death.date_str)}"
            if death.place:
                death_clause += f" in {death.place}"
            parts.append(death_clause)

        if len(parts) == 1:
            return parts[0] + "."
        elif len(parts) == 2:
            return f"{parts[0]}, {parts[1]}."
        else:
            return f"{parts[0]}, {parts[1]}, {parts[2]}."

    @staticmethod
    def _extract_year(date_str: str) -> str:
        if not date_str:
            return "9999"
        m = re.search(r'\b(\d{4})\b', date_str)
        return m.group(1) if m else "9999"

    @staticmethod
    def _sort_year(date_str: str) -> int:
        if not date_str:
            return 9999
        m = re.search(r'\b(\d{4})\b', date_str)
        return int(m.group(1)) if m else 9999

    @staticmethod
    def _format_date(date_str: str) -> str:
        """Convert GEDCOM date strings like '15 JUN 1890' to '15 June 1890'."""
        month_map = {
            "JAN": "January", "FEB": "February", "MAR": "March",
            "APR": "April",   "MAY": "May",       "JUN": "June",
            "JUL": "July",    "AUG": "August",    "SEP": "September",
            "OCT": "October", "NOV": "November",  "DEC": "December",
        }
        result = date_str
        for abbr, full in month_map.items():
            result = result.replace(abbr, full)
        # Handle approximate prefixes
        result = result.replace("ABT ", "about ").replace("BEF ", "before ").replace("AFT ", "after ")
        return result.strip()
