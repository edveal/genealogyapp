"""
biography/bio_builder.py

Render a PersonRecord + context into an HTML biography file
using the Jinja2 template in templates/biography.html.

Usage:
    from biography.bio_builder import BioBuilder
    builder = BioBuilder()
    output_path = builder.render(bio_context, output_dir="output")
"""

from __future__ import annotations
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

try:
    from config import TEMPLATE_DIR, OUTPUT_DIR
except ImportError:
    TEMPLATE_DIR = Path(__file__).parent.parent / "templates"
    OUTPUT_DIR   = Path(__file__).parent.parent / "output"


class BioBuilder:
    """
    Renders biography HTML files from a Jinja2 template.
    """

    def __init__(
        self,
        template_dir: Path | str | None = None,
        output_dir:   Path | str | None = None,
    ):
        self.template_dir = Path(template_dir or TEMPLATE_DIR)
        self.output_dir   = Path(output_dir   or OUTPUT_DIR)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self._env = Environment(
            loader=FileSystemLoader(str(self.template_dir)),
            autoescape=select_autoescape(["html"]),
        )

    def render(self, bio_context: dict, filename: str | None = None) -> Path:
        """
        Render bio_context (from Normaliser.build_bio_context) to HTML.
        Returns the path to the generated file.
        """
        person   = bio_context["person"]
        template = self._env.get_template("biography.html")
        html     = template.render(**bio_context)

        if not filename:
            filename = self._safe_filename(person.full_name) + ".html"

        out_path = self.output_dir / filename
        out_path.write_text(html, encoding="utf-8")
        return out_path

    def render_all(self, contexts: list[dict]) -> list[Path]:
        """Render a list of bio contexts; returns list of output paths."""
        paths = []
        for ctx in contexts:
            path = self.render(ctx)
            paths.append(path)
        return paths

    @staticmethod
    def _safe_filename(name: str) -> str:
        safe = re.sub(r'[^\w\- ]', '', name).strip().replace(" ", "_")
        return safe[:80] or "unknown"
