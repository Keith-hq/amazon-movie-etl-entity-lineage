"""Record the completed visual review of the current Word delivery."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from docx import Document


ROOT = Path(__file__).resolve().parents[1]
PAGE_MANIFEST = ROOT / "reports/internal/docx-qa/20261108-184659-193/word_pages.json"
CLOSURE = ROOT / "reports/closure_20261107"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    pages = load_json(PAGE_MANIFEST)
    documents = []
    output_items = []
    for item in pages["documents"]:
        path = Path(item["document"])
        doc = Document(path)
        digest = sha256(path)
        if digest != item["document_sha256"]:
            raise ValueError(f"Document changed since rendering: {path}")
        if len(item["images"]) != item["page_count"]:
            raise ValueError(f"Rendered page count mismatch: {path}")
        rendered_pages = []
        for image_name in item["images"]:
            image = Path(image_name)
            rendered_pages.append({
                "path": str(image),
                "sha256": sha256(image),
                "bytes": image.stat().st_size,
            })
        record = {
            "path": str(path),
            "sha256": digest,
            "paragraphs": len(doc.paragraphs),
            "tables": len(doc.tables),
            "pages": item["page_count"],
            "toc_count": item["toc_count"],
            "visual_review": "passed",
            "rendered_pages": rendered_pages,
        }
        documents.append(record)
        output_items.append({key: record[key] for key in ("path", "sha256", "paragraphs", "tables")})
        item["visual_review"] = "passed"

    pages["visual_review"] = "passed"
    pages["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    pages["review_checks"] = [
        "All rendered pages visually inspected",
        "Updated pages checked for clipping and text overlap",
        "Tables checked for legibility across page breaks",
        "Table of contents and page references checked after repagination",
    ]
    save_json(PAGE_MANIFEST, pages)

    qa = {
        "status": "passed",
        "reviewed_at": pages["reviewed_at"],
        "renderer": pages["renderer"],
        "source_manifest": str(PAGE_MANIFEST),
        "review_scope": "Every rendered page of both current V1.4.0 Word documents",
        "review_checks": pages["review_checks"],
        "documents": documents,
    }
    qa_path = CLOSURE / "word_visual_qa.json"
    save_json(qa_path, qa)

    inventory = {
        "version": "V1.4.0",
        "outputs": output_items,
        "visual_qa": "passed",
        "visual_qa_manifest": str(qa_path),
        "renderer": pages["renderer"],
        "page_counts": {item["path"]: item["pages"] for item in documents},
    }
    save_json(CLOSURE / "documents.json", inventory)
    print(json.dumps({
        "visual_qa": "passed",
        "page_counts": [item["pages"] for item in documents],
        "document_sha256": [item["sha256"] for item in documents],
        "page_images_hashed": sum(len(item["rendered_pages"]) for item in documents),
        "qa_manifest": str(qa_path),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
