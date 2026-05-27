"""
main.py — Genealogy Biography App CLI

Usage examples:
  # List all people in a GEDCOM file
  python main.py --gedcom data/gedcom_samples/tree.ged --list

  # Generate a biography (HTML only, no upload)
  python main.py --gedcom data/gedcom_samples/tree.ged --person "Smith, John"

  # Preview in browser before upload
  python main.py --gedcom data/gedcom_samples/tree.ged --person "Smith, John" --preview

  # Upload to Omeka
  python main.py --gedcom data/gedcom_samples/tree.ged --person "Smith, John" --upload

  # Use FamilySearch API by person ID
  python main.py --fs-id KWZM-ZHQ --upload

  # Merge GEDCOM record with FamilySearch live data
  python main.py --gedcom tree.ged --person "Smith, John" --enrich-fs --upload
"""

import sys
import webbrowser
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table
from rich.progress import track

console = Console()


@click.command()
# ── Input sources ──────────────────────────────────────────────────────────────
@click.option("--gedcom",    "-g", type=click.Path(exists=True),
              help="Path to a GEDCOM (.ged) file.")
@click.option("--person",    "-p", type=str,
              help="Name to search for, e.g. 'Smith, John' or 'John Smith'.")
@click.option("--person-id", "-i", type=str,
              help="GEDCOM individual ID (e.g. I0042) or FamilySearch ID.")
@click.option("--fs-id",     type=str,
              help="FamilySearch person ID (e.g. KWZM-ZHQ). Uses live API.")
# ── Options ────────────────────────────────────────────────────────────────────
@click.option("--list",      "list_people", is_flag=True,
              help="List all people found in the GEDCOM file and exit.")
@click.option("--enrich-fs", is_flag=True,
              help="Merge GEDCOM data with live FamilySearch API data.")
@click.option("--preview",   is_flag=True,
              help="Open the generated biography in your browser.")
@click.option("--upload",    is_flag=True,
              help="Upload the biography and images to Omeka Classic.")
@click.option("--output-dir", type=click.Path(), default="output",
              help="Directory for generated HTML files. Default: output/")
def main(gedcom, person, person_id, fs_id, list_people, enrich_fs,
         preview, upload, output_dir):
    """Generate genealogy biographies and publish to Omeka Classic."""

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    # ── Lazy imports (keeps startup fast) ────────────────────────────────────
    from ingestion.gedcom_parser  import GedcomParser
    from ingestion.familysearch_client import FamilySearchClient
    from ingestion.image_handler  import ImageHandler
    from biography.normaliser     import Normaliser
    from biography.bio_builder    import BioBuilder
    from omeka.omeka_client       import OmekaClient

    normaliser = Normaliser()
    builder    = BioBuilder(output_dir=output_path)
    img_handler = ImageHandler(output_dir=output_path / "images")

    # ── Mode 1: list all people in a GEDCOM ──────────────────────────────────
    if list_people:
        if not gedcom:
            console.print("[red]--list requires --gedcom[/red]")
            sys.exit(1)
        _list_people(gedcom)
        return

    # ── Collect person records from requested sources ─────────────────────────
    records = []

    # From GEDCOM
    if gedcom:
        console.print(f"\n[bold]Parsing GEDCOM:[/bold] {gedcom}")
        parser = GedcomParser(gedcom)

        if person_id:
            rec = parser.get_person_by_id(person_id)
            if rec:
                records.append(rec)
                console.print(f"  ✓ Found by ID: {rec.full_name}")
            else:
                console.print(f"  [red]✗ No person found with ID {person_id}[/red]")
        elif person:
            matches = parser.find_person(person)
            if not matches:
                console.print(f"  [red]✗ No match for '{person}' in GEDCOM[/red]")
            elif len(matches) == 1:
                records.append(matches[0])
                console.print(f"  ✓ Found: {matches[0].full_name}")
            else:
                console.print(f"  Found {len(matches)} matches:")
                rec = _prompt_person_choice(matches)
                records.append(rec)
        else:
            console.print("[red]--gedcom requires --person or --person-id[/red]")
            sys.exit(1)

    # From FamilySearch API
    if fs_id:
        console.print(f"\n[bold]Fetching from FamilySearch:[/bold] {fs_id}")
        fs_client = FamilySearchClient()
        if not fs_client.authenticate():
            console.print("[red]FamilySearch authentication failed.[/red]")
            sys.exit(1)
        rec = fs_client.get_person(fs_id)
        if rec:
            records.append(rec)
            console.print(f"  ✓ Found: {rec.full_name}")
        else:
            console.print(f"  [red]✗ Person {fs_id} not found[/red]")

    # Enrich GEDCOM record with FamilySearch live data
    if enrich_fs and records and not fs_id:
        console.print(f"\n[bold]Enriching with FamilySearch...[/bold]")
        fs_client = FamilySearchClient()
        if fs_client.authenticate():
            gedcom_person = records[0]
            fs_matches = fs_client.search_persons(
                given_name=gedcom_person.given_name,
                surname=gedcom_person.surname,
                birth_year=gedcom_person.birth_year(),
            )
            if fs_matches:
                records.append(fs_matches[0])
                console.print(f"  ✓ Matched on FamilySearch: {fs_matches[0].full_name}")
            else:
                console.print(f"  [yellow]⚠ No FamilySearch match found[/yellow]")

    if not records:
        console.print("[red]No person records found. Check your arguments.[/red]")
        sys.exit(1)

    # ── Merge records ────────────────────────────────────────────────────────
    person_rec = normaliser.merge(records)
    console.print(f"\n[bold green]Generating biography for:[/bold green] {person_rec.full_name}")

    # ── Get relatives ─────────────────────────────────────────────────────────
    relatives = {}
    if gedcom:
        relatives = parser.get_relatives(person_rec)
    elif fs_id:
        relatives = fs_client.get_relatives(fs_id)

    # ── Download images ───────────────────────────────────────────────────────
    image_records = []
    if person_rec.image_urls:
        console.print(f"\n  Downloading {len(person_rec.image_urls)} image(s)...")
        image_records = img_handler.process_person_images(
            person_rec.image_urls,
            person_name=person_rec.full_name,
        )

    # Also try FamilySearch portrait
    if fs_id and 'fs_client' in dir():
        portrait_url = fs_client.get_portrait(fs_id)
        if portrait_url:
            rec = img_handler.download(portrait_url,
                                        person_name=person_rec.full_name,
                                        caption="Portrait from FamilySearch")
            if rec:
                image_records.insert(0, rec)

    # ── Build biography context ───────────────────────────────────────────────
    bio_context = normaliser.build_bio_context(person_rec, relatives, image_records)

    # ── Render HTML ───────────────────────────────────────────────────────────
    html_path = builder.render(bio_context)
    console.print(f"\n  ✓ Biography written to: [bold]{html_path}[/bold]")

    # ── Preview ───────────────────────────────────────────────────────────────
    if preview:
        webbrowser.open(html_path.as_uri())
        console.print("  ↗ Opened in browser for preview.")

    # ── Upload to Omeka ───────────────────────────────────────────────────────
    if upload:
        omeka = OmekaClient()
        if not omeka.test_connection():
            console.print("[red]✗ Cannot reach Omeka. Check config.py (OMEKA_BASE_URL, OMEKA_API_KEY).[/red]")
            sys.exit(1)
        item_id = omeka.upload_biography(
            bio_html_path=html_path,
            person=person_rec,
            bio_context=bio_context,
            image_records=image_records,
        )
        if item_id:
            from config import OMEKA_BASE_URL
            omeka_url = f"{OMEKA_BASE_URL}/items/show/{item_id}"
            console.print(f"\n  [bold green]✓ Published to Omeka![/bold green]")
            console.print(f"  View at: {omeka_url}")
        else:
            console.print("[red]✗ Omeka upload failed.[/red]")
            sys.exit(1)

    console.print("\n[green]Done.[/green]")


# ── Helper: list all people ────────────────────────────────────────────────────

def _list_people(gedcom_path: str):
    from ingestion.gedcom_parser import GedcomParser
    parser = GedcomParser(gedcom_path)
    people = parser.get_all_people()

    table = Table(title=f"People in {Path(gedcom_path).name}", show_lines=False)
    table.add_column("ID",          style="dim",  width=10)
    table.add_column("Full name",   style="bold", width=30)
    table.add_column("Born",        width=12)
    table.add_column("Died",        width=12)
    table.add_column("Sex",         width=5)

    for p in sorted(people, key=lambda x: (x.surname, x.given_name)):
        table.add_row(
            p.source_id,
            p.full_name,
            p.birth.date_str if p.birth else "",
            p.death.date_str if p.death else "",
            p.sex,
        )

    console.print(table)
    console.print(f"\n[dim]{len(people)} people total.[/dim]")


# ── Helper: prompt user to pick from multiple matches ─────────────────────────

def _prompt_person_choice(people):
    from ingestion.gedcom_parser import PersonRecord
    console.print("\nMultiple matches — choose one:")
    for i, p in enumerate(people, 1):
        console.print(f"  [{i}] {p.full_name}  {p.life_span()}  (ID: {p.source_id})")
    while True:
        try:
            choice = int(input("Enter number: ").strip())
            if 1 <= choice <= len(people):
                return people[choice - 1]
        except (ValueError, KeyboardInterrupt):
            pass
        console.print("  Invalid choice, try again.")


# ── __init__ stubs ─────────────────────────────────────────────────────────────
# Create __init__.py files so Python treats dirs as packages

if __name__ == "__main__":
    main()
