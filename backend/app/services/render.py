"""Render resume content to DOCX (editable) and PDF.

ATS-safe by construction: single column, real text, standard headings, contact
details in the body (not header/footer), no tables, text boxes, images or icons.
Templates only vary typography, colour and spacing.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

FONT_DIR = Path(r"C:\Windows\Fonts")


@dataclass(frozen=True)
class Template:
    key: str
    label: str
    description: str
    font: str            # DOCX font name
    pdf_font: str        # base name of TTF family (regular/bold/italic files)
    body_pt: float
    name_pt: float
    heading_pt: float
    accent: str          # hex
    heading_caps: bool
    rule: bool           # line under headings
    space_after_pt: float
    margin_in: float


TEMPLATES = {
    "modern": Template("modern", "Modern", "Clean sans-serif, navy accents - tech, product, startups",
                       "Calibri", "calibri", 10.5, 22, 11.5, "1F3A8A", False, True, 3, 0.7),
    "classic": Template("classic", "Classic", "Serif, black, conservative - corporate, finance, public sector",
                        "Georgia", "georgia", 10, 20, 11, "111111", True, True, 3, 0.8),
    "compact": Template("compact", "Compact", "Dense one-page layout for experienced profiles",
                        "Calibri", "calibri", 9.5, 18, 10.5, "334155", True, False, 1.5, 0.55),
}
_TTF = {"calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf"),
        "georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf")}


# ---------------------------------------------------------------- shared text helpers
def contact_line(h: dict[str, str]) -> str:
    return "  |  ".join(v for k, v in h.items() if k in ("location", "email", "phone", "linkedin", "github", "website") and v)


def exp_subline(e: dict) -> str:
    left = " · ".join(x for x in (e.get("employer"), e.get("location")) if x)
    return f"{left}  |  {e['dates']}" if e.get("dates") else left


def edu_line(x: dict) -> tuple[str, str]:
    title = x["degree"] + (f", {x['field']}" if x.get("field") and x["field"] not in x["degree"] else "")
    sub = " · ".join(v for v in (x.get("institution"), x.get("dates"), x.get("grade")) if v)
    return title, sub


def skill_lines(c: dict) -> list[tuple[str, str]]:
    hd = c["headings"]
    return [(hd.get(k, k.title()), ", ".join(s["name"] for s in v)) for k, v in c.get("skills", {}).items() if v]


# ---------------------------------------------------------------- DOCX
def render_docx(c: dict[str, Any], tpl: Template, path: Path) -> None:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    d = docx.Document()
    sec = d.sections[0]
    sec.left_margin = sec.right_margin = Inches(tpl.margin_in)
    sec.top_margin = sec.bottom_margin = Inches(tpl.margin_in * 0.85)
    st = d.styles["Normal"]
    st.font.name, st.font.size = tpl.font, Pt(tpl.body_pt)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), tpl.font)
    st.paragraph_format.space_after = Pt(tpl.space_after_pt * 0.6)
    st.paragraph_format.line_spacing = 1.08
    accent = RGBColor.from_string(tpl.accent)

    def para(text="", bold=False, italic=False, size=None, color=None, align=None, after=None, before=None):
        p = d.add_paragraph()
        if text:
            r = p.add_run(text)
            r.bold, r.italic = bold, italic
            if size:
                r.font.size = Pt(size)
            if color:
                r.font.color.rgb = color
        if align is not None:
            p.alignment = align
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        if before is not None:
            p.paragraph_format.space_before = Pt(before)
        return p

    def heading(text):
        p = para(text.upper() if tpl.heading_caps else text, bold=True, size=tpl.heading_pt, color=accent,
                 before=tpl.space_after_pt * 2.6, after=tpl.space_after_pt)
        p.paragraph_format.keep_with_next = True
        if tpl.rule:
            pPr = p._p.get_or_add_pPr()
            bdr = OxmlElement("w:pBdr")
            b = OxmlElement("w:bottom")
            for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", tpl.accent)):
                b.set(qn(k), v)
            bdr.append(b)
            pPr.append(bdr)

    def bullet(text):
        p = d.add_paragraph(style="List Bullet")
        p.add_run(text)
        p.paragraph_format.space_after = Pt(tpl.space_after_pt * 0.5)

    h, hd = c["header"], c["headings"]
    para(h.get("name", ""), bold=True, size=tpl.name_pt, color=accent, after=1)
    if h.get("headline"):
        para(h["headline"], size=tpl.body_pt + 1, after=1)
    para(contact_line(h), size=tpl.body_pt - 0.5, after=tpl.space_after_pt)

    if c.get("summary"):
        heading(hd["summary"])
        para(c["summary"]["text"])
    if c.get("experience"):
        heading(hd["experience"])
        for e in c["experience"]:
            para(e["title"], bold=True, before=tpl.space_after_pt, after=0).paragraph_format.keep_with_next = True
            para(exp_subline(e), italic=True, after=tpl.space_after_pt * 0.6).paragraph_format.keep_with_next = True
            for b in e["bullets"]:
                bullet(b["text"])
    if c.get("achievements"):
        heading(hd["achievements"])
        for a in c["achievements"]:
            bullet(a["text"])
    if c.get("projects"):
        heading(hd["projects"])
        for p in c["projects"]:
            para(p["name"] + (f" — {p['role']}" if p.get("role") else ""), bold=True, after=0,
                 before=tpl.space_after_pt * 0.6).paragraph_format.keep_with_next = True
            for b in p["bullets"]:
                bullet(b["text"])
            if p.get("technologies"):
                para(", ".join(p["technologies"]), italic=True, size=tpl.body_pt - 0.5)
    if c.get("education"):
        heading(hd["education"])
        for x in c["education"]:
            t, s = edu_line(x)
            para(t, bold=True, after=0)
            if s:
                para(s, italic=True)
    if c.get("skills"):
        heading(hd["skills"])
        for label, vals in skill_lines(c):
            p = para(after=tpl.space_after_pt * 0.6)
            p.add_run(f"{label}: ").bold = True
            p.add_run(vals)
    if c.get("certifications"):
        heading(hd["certifications"])
        for x in c["certifications"]:
            bullet(" · ".join(v for v in (x["name"], x.get("issuer"), x.get("date")) if v))
    if c.get("languages"):
        heading(hd["languages"])
        para(", ".join(f"{x['name']} ({x['proficiency']})" if x.get("proficiency") else x["name"] for x in c["languages"]))
    d.core_properties.title = f"Resume - {h.get('name', '')}"
    d.core_properties.author = h.get("name", "")
    d.core_properties.comments = ""
    _ = WD_ALIGN_PARAGRAPH  # alignment kept left for ATS
    d.save(str(path))


# ---------------------------------------------------------------- PDF
_registered: dict[str, tuple[str, str, str]] = {}


def _pdf_fonts(tpl: Template) -> tuple[str, str, str]:
    if tpl.pdf_font in _registered:
        return _registered[tpl.pdf_font]
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    files = _TTF.get(tpl.pdf_font)
    names = ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique")
    if files and all((FONT_DIR / f).exists() for f in files):
        base = tpl.pdf_font.title()
        names = (base, base + "-Bold", base + "-Italic")
        for n, f in zip(names, files):
            pdfmetrics.registerFont(TTFont(n, str(FONT_DIR / f)))
        addMapping(base, 0, 0, names[0])
        addMapping(base, 1, 0, names[1])
        addMapping(base, 0, 1, names[2])
        addMapping(base, 1, 1, names[1])
    _registered[tpl.pdf_font] = names
    return names


def render_pdf(c: dict[str, Any], tpl: Template, path: Path) -> None:
    from xml.sax.saxutils import escape

    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import HRFlowable, KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

    reg, bold, ital = _pdf_fonts(tpl)
    acc = HexColor("#" + tpl.accent)
    lead = tpl.body_pt * 1.28
    S = {
        "name": ParagraphStyle("name", fontName=bold, fontSize=tpl.name_pt, leading=tpl.name_pt * 1.15, textColor=acc),
        "headline": ParagraphStyle("hl", fontName=reg, fontSize=tpl.body_pt + 1, leading=lead + 2),
        "contact": ParagraphStyle("ct", fontName=reg, fontSize=tpl.body_pt - 0.5, leading=lead, spaceAfter=tpl.space_after_pt * 2),
        "h": ParagraphStyle("h", fontName=bold, fontSize=tpl.heading_pt, leading=tpl.heading_pt * 1.3, textColor=acc,
                            spaceBefore=tpl.space_after_pt * 2.6, spaceAfter=tpl.space_after_pt * 0.6),
        "body": ParagraphStyle("b", fontName=reg, fontSize=tpl.body_pt, leading=lead, spaceAfter=tpl.space_after_pt * 0.6),
        "title": ParagraphStyle("t", fontName=bold, fontSize=tpl.body_pt + 0.5, leading=lead, spaceBefore=tpl.space_after_pt),
        "sub": ParagraphStyle("s", fontName=ital, fontSize=tpl.body_pt, leading=lead, spaceAfter=tpl.space_after_pt * 0.5),
        "bullet": ParagraphStyle("bl", fontName=reg, fontSize=tpl.body_pt, leading=lead),
    }
    E = lambda s: escape(str(s or ""))  # noqa: E731
    story: list = []

    def heading(t):
        story.append(Paragraph(E(t.upper() if tpl.heading_caps else t), S["h"]))
        if tpl.rule:
            story.append(HRFlowable(width="100%", thickness=0.6, color=acc, spaceBefore=0, spaceAfter=tpl.space_after_pt))

    def bullets(items):
        return ListFlowable([ListItem(Paragraph(E(b), S["bullet"]), leftIndent=12, value="•") for b in items],
                            bulletType="bullet", start="•", leftIndent=12, bulletFontName=reg,
                            bulletFontSize=tpl.body_pt, spaceAfter=tpl.space_after_pt)

    h, hd = c["header"], c["headings"]
    story.append(Paragraph(E(h.get("name", "")), S["name"]))
    if h.get("headline"):
        story.append(Paragraph(E(h["headline"]), S["headline"]))
    story.append(Paragraph(E(contact_line(h)), S["contact"]))
    if c.get("summary"):
        heading(hd["summary"])
        story.append(Paragraph(E(c["summary"]["text"]), S["body"]))
    if c.get("experience"):
        heading(hd["experience"])
        for e in c["experience"]:
            block = [Paragraph(E(e["title"]), S["title"]), Paragraph(E(exp_subline(e)), S["sub"])]
            if e["bullets"]:
                block.append(bullets([b["text"] for b in e["bullets"]]))
            # keep a role together on one page unless it is very long
            if sum(len(b["text"]) for b in e["bullets"]) < 900:
                story.append(KeepTogether(block))
            else:
                story.extend([KeepTogether(block[:2]), *block[2:]])
    if c.get("achievements"):
        heading(hd["achievements"])
        story.append(bullets([a["text"] for a in c["achievements"]]))
    if c.get("projects"):
        heading(hd["projects"])
        for p in c["projects"]:
            story.append(Paragraph(E(p["name"] + (f" — {p['role']}" if p.get("role") else "")), S["title"]))
            if p["bullets"]:
                story.append(bullets([b["text"] for b in p["bullets"]]))
            if p.get("technologies"):
                story.append(Paragraph(E(", ".join(p["technologies"])), S["sub"]))
    if c.get("education"):
        heading(hd["education"])
        for x in c["education"]:
            t, s = edu_line(x)
            story.append(KeepTogether([Paragraph(E(t), S["title"])] + ([Paragraph(E(s), S["sub"])] if s else [])))
    if c.get("skills"):
        heading(hd["skills"])
        for label, vals in skill_lines(c):
            story.append(Paragraph(f"<b>{E(label)}:</b> {E(vals)}", S["body"]))
    if c.get("certifications"):
        heading(hd["certifications"])
        story.append(bullets([" · ".join(v for v in (x["name"], x.get("issuer"), x.get("date")) if v)
                              for x in c["certifications"]]))
    if c.get("languages"):
        heading(hd["languages"])
        story.append(Paragraph(E(", ".join(f"{x['name']} ({x['proficiency']})" if x.get("proficiency") else x["name"]
                                           for x in c["languages"])), S["body"]))
    story.append(Spacer(1, 1))
    m = tpl.margin_in * inch
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=m, rightMargin=m, topMargin=m * 0.85,
                            bottomMargin=m * 0.85, title=f"Resume - {h.get('name', '')}", author=h.get("name", ""),
                            subject="Resume", creator="JobHunter AI")
    doc.build(story)
