"""Build the export PDF: cover page, ranked summary, then for each shortlisted candidate a summary page
followed by their original resume (PDF as-is; Word/text as a plain-text rendition, because an exact
.docx to PDF conversion needs LibreOffice or Word). Also an optional ZIP of the original files."""
from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .reader import read_resume
from .schemas import CandidateResult, JobRequirements
from .session import Workspace

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=_ss["Heading1"], fontSize=18, spaceAfter=6)
H2 = ParagraphStyle("h2", parent=_ss["Heading2"], fontSize=13, spaceAfter=4)
BODY = ParagraphStyle("body", parent=_ss["BodyText"], fontSize=9.5, leading=13)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8.5, textColor=colors.HexColor("#555555"))
MONO = ParagraphStyle("mono", parent=BODY, fontName="Courier", fontSize=8.5, leading=11)


def _p(text: str, style=BODY) -> Paragraph:
    return Paragraph(escape(text), style)


def _render(story: list) -> bytes:
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                      topMargin=16 * mm, bottomMargin=16 * mm).build(story)
    return buf.getvalue()


def _cover(job: JobRequirements, shortlisted: list[CandidateResult]) -> bytes:
    rows = [["Rank", "ID", "Name", "Score", "Missing must-haves"]]
    for r in shortlisted:
        rows.append([str(r.rank), r.candidate_id, r.display_name, f"{r.score:g}",
                     ", ".join(r.missing_must) or "none"])
    t = Table(rows, colWidths=[14 * mm, 20 * mm, 55 * mm, 18 * mm, 65 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6F1FB")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B4B2A9")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story = [
        _p(f"Shortlist: {job.title}", H1),
        _p(f"Generated {date.today().isoformat()} · {len(shortlisted)} candidate(s) shortlisted", SMALL),
        Spacer(1, 6),
        _p("Must-have skills: " + ", ".join(job.must_have)),
        _p("Nice-to-have skills: " + (", ".join(job.nice_to_have) or "none")),
        _p(f"Minimum experience: {job.min_years:g} years"),
        Spacer(1, 8), t, Spacer(1, 10),
        _p("Scores are produced by fixed scoring rules and are an aid to a human decision, "
           "not a decision. Contains personal data: handle and store it accordingly.", SMALL),
    ]
    return _render(story)


def _summary(r: CandidateResult) -> bytes:
    comp = [["Part of the score", "Points", "Out of", "Detail"]] + [
        [c.name, f"{c.points:g}", f"{c.max_points:g}", c.detail] for c in r.components]
    t = Table(comp, colWidths=[55 * mm, 18 * mm, 18 * mm, 78 * mm])
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E1F5EE")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#B4B2A9")),
    ]))
    story = [_p(f"#{r.rank}  {r.display_name}  ({r.candidate_id})", H1),
             _p(f"Score {r.score:g} / 100", H2), t, Spacer(1, 8), _p("Why this candidate matches", H2)]
    for reason in r.reasons:
        story.append(_p("• " + reason.text))
        if reason.evidence:
            story.append(_p("   Resume: “" + reason.evidence + "”", SMALL))
    if not r.reasons:
        story.append(_p("No supported matches found."))
    if r.flags:
        story += [Spacer(1, 6), _p("Things to check", H2)] + [_p("• " + f) for f in r.flags]
    return _render(story)


def _text_pages(title: str, text: str) -> bytes:
    story = [_p(title, H2), Spacer(1, 4)]
    for line in text.splitlines():
        story.append(Paragraph(escape(line) or "&nbsp;", MONO))
    return _render(story)


def build_export_pdf(ws: Workspace, out_path: Path) -> int:
    """Write the PDF to out_path. Returns the number of candidates included. Nothing is wiped here."""
    job = ws.job
    if job is None:
        raise ValueError("No analysis to export yet")
    chosen = [r for r in ws.results if r.shortlisted]
    writer = PdfWriter()

    def add(pdf_bytes: bytes) -> None:
        for page in PdfReader(io.BytesIO(pdf_bytes)).pages:
            writer.add_page(page)

    add(_cover(job, chosen))
    for r in chosen:
        add(_summary(r))
        f = ws.files.get(r.candidate_id)
        if not f:
            continue
        if f.path.suffix.lower() == ".pdf":
            try:
                reader = PdfReader(str(f.path))
                if reader.is_encrypted:
                    reader.decrypt("")
                for page in reader.pages:
                    writer.add_page(page)
                continue
            except Exception:  # noqa: BLE001  unreadable PDF: say so instead of failing the export
                add(_text_pages("Original resume could not be attached", "The original PDF could not be "
                                "opened for merging. Use the original file."))
                continue
        rr = read_resume(f.path)
        add(_text_pages(f"Resume text of {r.display_name} ({r.candidate_id}), plain-text rendition. "
                        "Original formatting is in the ZIP.", rr.text))
    with open(out_path, "wb") as fh:
        writer.write(fh)
    return len(chosen)


def build_zip(ws: Workspace, out_path: Path) -> None:
    """Original files of the shortlisted candidates, named with their rank and id."""
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for r in ws.results:
            f = ws.files.get(r.candidate_id)
            if r.shortlisted and f:
                z.write(f.path, arcname=f"{r.rank:03d}_{r.candidate_id}_{f.original_name}")
