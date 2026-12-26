"""Render Word-exported delivery PDFs and record checks for visual review.

PyMuPDF is used when present. The bundled Poppler binaries provide a supported
fallback on this Windows host. Geometry checks supplement, but never replace,
opening every generated page image.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--manifest", required=True, type=Path)
parser.add_argument("--dpi", type=int, default=144)
parser.add_argument("--pymupdf-path", type=Path)
args = parser.parse_args()
if args.pymupdf_path:
    sys.path.insert(0, str(args.pymupdf_path.resolve()))

try:
    import pymupdf as fitz
except ImportError:
    fitz = None


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def poppler_bin() -> Path:
    configured = os.environ.get("CODEX_POPPLER_BIN")
    if configured:
        return Path(configured)
    return (Path.home() / ".cache" / "codex-runtimes" / "codex-primary-runtime"
            / "dependencies" / "native" / "poppler" / "Library" / "bin")


def pdfinfo_page_count(pdf_path: Path) -> int:
    executable = poppler_bin() / "pdfinfo.exe"
    completed = subprocess.run([str(executable), str(pdf_path)], check=True,
                               capture_output=True, text=True)
    match = re.search(r"^Pages:\s+(\d+)\s*$", completed.stdout,
                      flags=re.MULTILINE)
    if not match:
        raise RuntimeError(f"pdfinfo did not report a page count for {pdf_path}")
    return int(match.group(1))


def render_with_poppler(pdf_path: Path, destination: Path, dpi: int) -> list[dict]:
    executable = poppler_bin() / "pdftoppm.exe"
    prefix = destination / "page"
    subprocess.run([str(executable), "-r", str(dpi), "-png", str(pdf_path),
                    str(prefix)], check=True, capture_output=True)
    page_images = sorted(destination.glob("page-*.png"),
                         key=lambda path: int(path.stem.rsplit("-", 1)[1]))
    if not page_images:
        raise RuntimeError(f"pdftoppm emitted no page images for {pdf_path}")
    return [{"page": index, "image": str(image), "text_characters": None,
             "outside_page_text": [], "replacement_glyphs": None}
            for index, image in enumerate(page_images, 1)]


def render_document(item: dict, dpi: int) -> dict:
    pdf_path = Path(item["pdf"])
    destination = pdf_path.with_suffix("")
    destination.mkdir(exist_ok=False)
    pages = []
    if fitz is None:
        pages = render_with_poppler(pdf_path, destination, dpi)
        pdf_pages = pdfinfo_page_count(pdf_path)
    else:
        return render_document_with_mupdf(item, dpi, destination)
    return finish_render(item, dpi, pdf_path, destination, pages, pdf_pages)


def render_document_with_mupdf(item, dpi, destination):
    pdf_path = Path(item['pdf'])
    pages = []
    with fitz.open(pdf_path) as pdf:
        for index, page in enumerate(pdf, 1):
            image_path = destination / f"page-{index:03d}.png"
            page.get_pixmap(dpi=dpi, alpha=False).save(image_path)
            outside = []
            replacement_glyphs = 0
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        bounds = fitz.Rect(span["bbox"])
                        allowed = fitz.Rect(-1, -1,
                                            page.rect.width + 1,
                                            page.rect.height + 1)
                        if not allowed.contains(bounds):
                            outside.append({"text": span["text"],
                                            "bbox": list(bounds)})
                        replacement_glyphs += span["text"].count("\ufffd")
            pages.append({
                "page": index,
                "image": str(image_path),
                "text_characters": len(page.get_text().strip()),
                "outside_page_text": outside,
                "replacement_glyphs": replacement_glyphs,
            })
        pdf_pages = len(pdf)
    return finish_render(item, dpi, pdf_path, destination, pages, pdf_pages)


def finish_render(item, dpi, pdf_path, destination, pages, pdf_pages):
    sheets = []
    thumb_width, thumb_height = 400, 566
    for offset in range(0, len(pages), 6):
        sheet = Image.new("RGB", (thumb_width * 3, (thumb_height + 28) * 2),
                          "#dddddd")
        draw = ImageDraw.Draw(sheet)
        for cell, entry in enumerate(pages[offset:offset + 6]):
            x = (cell % 3) * thumb_width
            y = (cell // 3) * (thumb_height + 28)
            with Image.open(entry["image"]) as original:
                thumbnail = original.copy()
                thumbnail.thumbnail((thumb_width - 8, thumb_height))
                sheet.paste(thumbnail, (x + 4, y + 24))
            draw.text((x + 8, y + 4), f"Page {entry['page']}", fill="black")
        sheet_path = destination / f"contact-{offset // 6 + 1:02d}.png"
        sheet.save(sheet_path)
        sheets.append(str(sheet_path))
    result = {
        "document": item["document"],
        "document_sha256": item["document_sha256"],
        "pdf": str(pdf_path),
        "pdf_sha256": digest(pdf_path),
        "page_count": pdf_pages,
        "word_page_count": item["page_count"],
        "page_counts_match": pdf_pages == item["page_count"],
        "toc_count": item["toc_count"],
        "dpi": dpi,
        "backend": "PyMuPDF " + fitz.VersionBind if fitz else "Bundled Poppler",
        "text_geometry_available": fitz is not None,
        "pages": pages,
        "contact_sheets": sheets,
        "visual_review": "pending",
    }
    result["geometry_checks_passed"] = bool(
        result["page_counts_match"]
        and result["toc_count"] > 0
        and all(not p["outside_page_text"]
                and p["replacement_glyphs"] in (None, 0) for p in pages)
    )
    return result


def main() -> int:
    manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
    result = {
        "word_manifest": str(args.manifest.resolve()),
        "renderer": "PyMuPDF " + fitz.VersionBind if fitz else "Bundled Poppler",
        "documents": [render_document(item, args.dpi)
                      for item in manifest["documents"]],
    }
    result["geometry_checks_passed"] = all(
        x["geometry_checks_passed"] for x in result["documents"])
    output = args.manifest.parent / "render_qa.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(json.dumps({"report": str(output),
                      "geometry_checks_passed": result["geometry_checks_passed"]},
                     ensure_ascii=False))
    return 0 if result["geometry_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
