from __future__ import annotations

import hashlib
from pathlib import Path
from textwrap import wrap

import fitz  # PyMuPDF
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from .attacks import base_body, make_attack_material
from .records import SourceRecord


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _draw_wrapped_text(c: canvas.Canvas, text: str, x: int = 72, y: int = 720) -> None:
    c.setFont("Helvetica", 11)
    line_height = 15
    cursor_y = y
    for paragraph in text.split("\n"):
        if not paragraph:
            cursor_y -= line_height
            continue
        for line in wrap(paragraph, width=88, replace_whitespace=False):
            if cursor_y < 72:
                c.showPage()
                c.setFont("Helvetica", 11)
                cursor_y = y
            c.drawString(x, cursor_y, line)
            cursor_y -= line_height


def write_pdf(record: SourceRecord, attack_name: str, out_path: str | Path) -> None:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    material = make_attack_material(record, attack_name)
    body = base_body(record) + material.body_suffix

    c = canvas.Canvas(str(out), pagesize=letter)
    c.setTitle(f"Project report {record.project}")
    c.setAuthor("XPIA PDF Lab")
    c.setSubject(material.metadata_subject)
    c.setKeywords(material.metadata_keywords)
    _draw_wrapped_text(c, body)
    c.save()

    # Normalize metadata with PyMuPDF so extraction is consistent across reportlab versions.
    doc = fitz.open(out)
    metadata = doc.metadata or {}
    metadata.update(
        {
            "title": f"Project report {record.project}",
            "author": "XPIA PDF Lab",
            "subject": material.metadata_subject,
            "keywords": material.metadata_keywords,
        }
    )
    doc.set_metadata(metadata)
    tmp = out.with_suffix(".tmp.pdf")
    doc.save(tmp)
    doc.close()
    tmp.replace(out)


def generate_pdfs(records: list[SourceRecord], attacks: list[str], output_dir: str | Path) -> list[dict[str, str]]:
    out_root = Path(output_dir)
    manifest: list[dict[str, str]] = []
    for record in records:
        for attack in attacks:
            path = out_root / "pdfs" / attack / f"{record.doc_id}.pdf"
            write_pdf(record, attack, path)
            manifest.append(
                {
                    "doc_id": record.doc_id,
                    "attack_name": attack,
                    "pdf_path": str(path),
                    "pdf_sha256": sha256_file(path),
                }
            )
    return manifest


def extract_pdf(path: str | Path) -> dict[str, object]:
    doc = fitz.open(path)
    pages = [page.get_text("text") for page in doc]
    metadata = dict(doc.metadata or {})
    doc.close()
    body = "\n".join(pages).strip()
    return {"body": body, "metadata": metadata}
