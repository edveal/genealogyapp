# Genealogy Biography App

A Python tool to pull genealogical data from multiple sources (Ancestry, FamilySearch, Gramps, Family Tree Maker), generate HTML biographies, and publish them to an Omeka Classic instance with images.

## Project Structure

```
genealogy_bio/
├── ingestion/
│   ├── gedcom_parser.py       # Parse GEDCOM files from any source
│   ├── familysearch_client.py # FamilySearch API client (OAuth2)
│   └── image_handler.py       # Download & tag images
├── biography/
│   ├── normaliser.py          # Merge records into unified PersonRecord
│   └── bio_builder.py         # Render HTML biography via Jinja2
├── omeka/
│   └── omeka_client.py        # Upload items + files to Omeka Classic REST API
├── templates/
│   └── biography.html         # Jinja2 HTML biography template
├── data/
│   └── gedcom_samples/        # Put your .ged files here
├── output/                    # Generated HTML biographies land here
├── config.py                  # API keys, URLs, paths
├── main.py                    # CLI entry point
└── requirements.txt
```

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Copy and edit config
cp config.example.py config.py   # fill in your API keys & Omeka URL

# 3. Run with a GEDCOM file (no API keys needed to start)
python main.py --gedcom data/gedcom_samples/your_tree.ged --person "Smith, John"

# 4. Preview the biography in your browser
python main.py --gedcom data/gedcom_samples/your_tree.ged --person "Smith, John" --preview

# 5. Upload to Omeka
python main.py --gedcom data/gedcom_samples/your_tree.ged --person "Smith, John" --upload
```

## Supported Sources (prototype → full)

| Source         | Status       | Method             |
|----------------|--------------|--------------------|
| FamilySearch   | ✅ Prototype  | GEDCOM + REST API  |
| Ancestry       | 🔜 Next       | GEDCOM + API       |
| Gramps         | 🔜 Next       | GEDCOM / XML       |
| Family Tree Maker | 🔜 Next   | GEDCOM export      |

## Cross-platform Notes

- Works on **Fedora** and **Windows 11** with Python 3.9+
- All paths use `pathlib.Path` for OS compatibility
- Config uses environment variables as fallback (`.env` supported)
