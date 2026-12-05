"""Shared python-docx helpers for the three deliverables (house style matches the slides)."""

from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

NAVY = RGBColor(0x14, 0x28, 0x3D)
TEAL = RGBColor(0x09, 0x6E, 0x68)
INK = RGBColor(0x20, 0x32, 0x46)
MUTED = RGBColor(0x52, 0x64, 0x76)
AUTHORS = ("Med Yassine Jemli", "Mouldi Bziou", "Rayen Ben Abdallah")
FIGURES = Path(__file__).resolve().parent / "figures"
CHARTS = Path(__file__).resolve().parents[1] / "evidence-custody" / "results" / "charts"


def shade(cell, color):
    properties = cell._tc.get_or_add_tcPr()
    fill = OxmlElement("w:shd")
    fill.set(qn("w:val"), "clear")
    fill.set(qn("w:color"), "auto")
    fill.set(qn("w:fill"), color)
    properties.append(fill)


def borders(table, color="CFD8E2"):
    properties = table._tbl.tblPr
    edges = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), "4")
        element.set(qn("w:color"), color)
        edges.append(element)
    properties.append(edges)


class Report:
    def __init__(self, title, subtitle):
        self.doc = Document()
        self.doc.core_properties.author = ", ".join(AUTHORS)
        self.doc.core_properties.title = title
        self.figures = 0
        self.tables = 0
        section = self.doc.sections[0]
        section.page_width, section.page_height = Cm(21), Cm(29.7)
        for side in ("left_margin", "right_margin"):
            setattr(section, side, Cm(2.3))
        section.top_margin = section.bottom_margin = Cm(2.2)
        styles = self.doc.styles
        normal = styles["Normal"]
        normal.font.name = "Calibri"
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")
        normal.font.size = Pt(10.5)
        normal.font.color.rgb = INK
        normal.paragraph_format.space_after = Pt(6)
        normal.paragraph_format.line_spacing = 1.12
        for name, size, color in (("Title", 26, NAVY), ("Subtitle", 13, TEAL), ("Heading 1", 15, NAVY),
                                  ("Heading 2", 12, TEAL), ("Heading 3", 10.5, NAVY)):
            style = styles[name]
            style.font.name = "Calibri"
            rfonts = style.element.rPr.find(qn("w:rFonts"))
            if rfonts is not None:
                for attribute in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
                    rfonts.attrib.pop(qn(attribute), None)
            style.font.size = Pt(size)
            style.font.color.rgb = color
            style.font.bold = name != "Subtitle"
            style.paragraph_format.space_before = Pt({"Heading 1": 16, "Heading 2": 10, "Heading 3": 8}.get(name, 0))
            style.paragraph_format.space_after = Pt(4)
        styles["Title"].paragraph_format.space_after = Pt(2)
        self.doc.add_paragraph(title, style="Title")
        self.doc.add_paragraph(subtitle, style="Subtitle")
        authors = self.doc.add_paragraph()
        authors.paragraph_format.space_after = Pt(10)
        run = authors.add_run("Prepared by: " + ", ".join(AUTHORS))
        run.font.size = Pt(10.5)
        run.font.color.rgb = MUTED
        footer = section.footer.paragraphs[0]
        footer.text = f"{title} | {subtitle.split('|')[0].strip()}"
        footer.runs[0].font.size = Pt(8)
        footer.runs[0].font.color.rgb = MUTED

    def h1(self, text):
        self.doc.add_heading(text, level=1)

    def h2(self, text):
        self.doc.add_heading(text, level=2)

    def h3(self, text):
        self.doc.add_heading(text, level=3)

    def p(self, text, *, italic=False, size=None, color=None, align=None, after=None):
        paragraph = self.doc.add_paragraph()
        self._runs(paragraph, text)
        for run in paragraph.runs:
            run.italic = italic or run.italic
            if size:
                run.font.size = Pt(size)
            if color:
                run.font.color.rgb = color
        if align == "center":
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if after is not None:
            paragraph.paragraph_format.space_after = Pt(after)
        return paragraph

    @staticmethod
    def _runs(paragraph, text):
        """**bold** and `code` spans."""
        import re
        for part in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text):
            if not part:
                continue
            if part.startswith("**"):
                paragraph.add_run(part[2:-2]).bold = True
            elif part.startswith("`"):
                run = paragraph.add_run(part[1:-1])
                run.font.name = "Consolas"
                run.font.size = Pt(9)
            else:
                paragraph.add_run(part)

    def bullets(self, items, style="List Bullet"):
        for item in items:
            paragraph = self.doc.add_paragraph(style=style)
            self._runs(paragraph, item)
            paragraph.paragraph_format.space_after = Pt(2)

    def numbered(self, items):
        self.bullets(items, "List Number")

    def table(self, header, rows, widths=None, caption=None, size=9, first_bold=False):
        if caption:
            self.tables += 1
            label = self.doc.add_paragraph()
            run = label.add_run(f"Table {self.tables}. ")
            run.bold = True
            label.add_run(caption)
            label.paragraph_format.keep_with_next = True
            label.paragraph_format.space_after = Pt(3)
            for r in label.runs:
                r.font.size = Pt(9)
                r.font.color.rgb = MUTED
        table = self.doc.add_table(rows=1, cols=len(header))
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        borders(table)
        for cell, text in zip(table.rows[0].cells, header):
            cell.text = ""
            run = cell.paragraphs[0].add_run(text)
            run.bold = True
            run.font.size = Pt(size)
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            shade(cell, "14283D")
        for index, row in enumerate(rows):
            cells = table.add_row().cells
            for column, (cell, text) in enumerate(zip(cells, row)):
                cell.text = ""
                self._runs(cell.paragraphs[0], str(text))
                for run in cell.paragraphs[0].runs:
                    run.font.size = Pt(size)
                    if first_bold and column == 0:
                        run.bold = True
                cell.paragraphs[0].paragraph_format.space_after = Pt(0)
                if index % 2:
                    shade(cell, "F3F6F9")
        if widths:
            for row in table.rows:
                for cell, width in zip(row.cells, widths):
                    cell.width = Cm(width)
        self.doc.add_paragraph().paragraph_format.space_after = Pt(2)
        return table

    def figure(self, path, caption, width=16):
        self.figures += 1
        paragraph = self.doc.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.keep_with_next = True
        paragraph.add_run().add_picture(str(path), width=Cm(width))
        label = self.doc.add_paragraph()
        label.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = label.add_run(f"Figure {self.figures}. ")
        run.bold = True
        label.add_run(caption)
        for r in label.runs:
            r.font.size = Pt(9)
            r.font.color.rgb = MUTED

    def finding(self, fields):
        """Course audit-lab finding format: a two-column block per finding."""
        table = self.doc.add_table(rows=0, cols=2)
        borders(table)
        for key, value in fields:
            cells = table.add_row().cells
            cells[0].text = ""
            run = cells[0].paragraphs[0].add_run(key)
            run.bold = True
            run.font.size = Pt(9)
            shade(cells[0], "DDF1EE")
            cells[1].text = ""
            self._runs(cells[1].paragraphs[0], value)
            for r in cells[1].paragraphs[0].runs:
                r.font.size = Pt(9)
            for cell in cells:
                cell.paragraphs[0].paragraph_format.space_after = Pt(0)
        for row in table.rows:
            row.cells[0].width, row.cells[1].width = Cm(3.4), Cm(13.0)
        self.doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def page_break(self):
        self.doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    def save(self, path):
        self.doc.save(path)
