"""Genera MANUAL_DE_USUARIO.docx a partir de MANUAL_DE_USUARIO.md.

Uso (desde esta carpeta o desde cualquier lugar):
    py -3.14 generar_docx.py

Requiere python-docx. El PDF se genera desde MANUAL_DE_USUARIO.html con
Microsoft Edge (ver generar_pdf.ps1 / generar_pdf.bat).
"""
import os
import re
import sys

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

HERE = os.path.dirname(os.path.abspath(__file__))
MD_PATH = os.path.join(HERE, "MANUAL_DE_USUARIO.md")
DOCX_PATH = os.path.join(HERE, "MANUAL_DE_USUARIO.docx")
LOGO_PATH = os.path.normpath(os.path.join(HERE, "..", "static", "logo.png"))

WINE = RGBColor(0x3B, 0x02, 0x10)
GREEN = RGBColor(0x2E, 0x8B, 0x46)
GOLD_DARK = RGBColor(0x8A, 0x65, 0x05)
MUTED = RGBColor(0x6B, 0x5B, 0x55)
TEXT = RGBColor(0x22, 0x22, 0x22)
WINE_HEX = "3B0210"
GREEN_HEX = "2E8B46"
CREAM_HEX = "FDF8EE"
GOLD_HEX = "F4E8D4"
BORDER_HEX = "CFCFCF"


def set_cell_shading(cell, hex_fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tc_pr.append(shd)


def set_cell_margins(cell, top=40, start=70, bottom=40, end=70):
    tc_pr = cell._tc.get_or_add_tcPr()
    mar = OxmlElement("w:tcMar")
    for tag, val in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = OxmlElement(f"w:{tag}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        mar.append(node)
    tc_pr.append(mar)


def set_table_borders(table, color=BORDER_HEX):
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        borders.append(el)
    tbl_pr.append(borders)


def set_repeat_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    hdr = OxmlElement("w:tblHeader")
    hdr.set(qn("w:val"), "true")
    tr_pr.append(hdr)


def add_field(run, instr):
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = instr
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    txt = OxmlElement("w:t")
    txt.text = "1"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr_el)
    run._r.append(fld_sep)
    run._r.append(txt)
    run._r.append(fld_end)


INLINE_RE = re.compile(r"(\*\*.+?\*\*|`[^`]+?`)")


def add_inline(paragraph, text, size=None, color=None, bold_all=False):
    text = text.replace("\\|", "|")
    for part in INLINE_RE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) >= 4:
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        elif part.startswith("`") and part.endswith("`") and len(part) >= 2:
            run = paragraph.add_run(part[1:-1])
            run.font.name = "Consolas"
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "Consolas")
            run.font.size = Pt((size or 10.5) - 1)
        else:
            run = paragraph.add_run(part)
            if bold_all:
                run.bold = True
        if size and not (part.startswith("`") and part.endswith("`")):
            run.font.size = Pt(size)
        if color is not None:
            run.font.color.rgb = color
    return paragraph


def split_table_row(line):
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|"):
        raw = raw[:-1]
    # respeta \| escapado
    parts = re.split(r"(?<!\\)\|", raw)
    return [p.strip() for p in parts]


def setup_document():
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.PORTRAIT
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.left_margin = Cm(2.0)
    sec.right_margin = Cm(2.0)
    sec.top_margin = Cm(2.0)
    sec.bottom_margin = Cm(1.8)
    sec.header_distance = Cm(1.0)
    sec.footer_distance = Cm(0.9)

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = TEXT
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.12

    for name, size, color, before, after in (
        ("Heading 1", 15, WINE, 6, 5),
        ("Heading 2", 12, GREEN, 10, 4),
        ("Heading 3", 11, WINE, 8, 3),
    ):
        st = styles[name]
        st.font.name = "Calibri"
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.color.rgb = color
        st.paragraph_format.space_before = Pt(before)
        st.paragraph_format.space_after = Pt(after)
        st.paragraph_format.keep_with_next = True
        rpr = st.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.append(rfonts)
        rfonts.set(qn("w:ascii"), "Calibri")
        rfonts.set(qn("w:hAnsi"), "Calibri")

    for name in ("List Bullet", "List Bullet 2", "List Bullet 3"):
        try:
            st = styles[name]
            st.font.name = "Calibri"
            st.font.size = Pt(10.5)
            st.paragraph_format.space_after = Pt(2)
            st.paragraph_format.line_spacing = 1.1
        except KeyError:
            pass

    # Encabezado y pie (sin encabezado en la portada)
    sec.different_first_page_header_footer = True
    header = sec.header
    hp = header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = hp.add_run("Huevos El Granjero · Manual de usuario")
    run.font.size = Pt(8)
    run.font.color.rgb = MUTED
    footer = sec.footer
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r1 = fp.add_run("Huevos El Granjero · Documento interno · Página ")
    r1.font.size = Pt(8)
    r1.font.color.rgb = MUTED
    r2 = fp.add_run()
    r2.font.size = Pt(8)
    r2.font.color.rgb = MUTED
    add_field(r2, " PAGE ")
    r3 = fp.add_run(" de ")
    r3.font.size = Pt(8)
    r3.font.color.rgb = MUTED
    r4 = fp.add_run()
    r4.font.size = Pt(8)
    r4.font.color.rgb = MUTED
    add_field(r4, " NUMPAGES ")
    return doc


def build_cover(doc, lines):
    # Logo
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(70)
    p.paragraph_format.space_after = Pt(8)
    if os.path.isfile(LOGO_PATH):
        p.add_run().add_picture(LOGO_PATH, width=Cm(5.2))
    else:
        r = p.add_run("HUEVOS EL GRANJERO")
        r.bold = True
        r.font.size = Pt(22)
        r.font.color.rgb = WINE

    title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), "MANUAL DE USUARIO")
    subtitle = ""
    for ln in lines:
        if ln.startswith("## "):
            subtitle = ln[3:].strip()
            break
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(2)
    r = p.add_run(title)
    r.bold = True
    r.font.size = Pt(28)
    r.font.color.rgb = WINE
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(subtitle)
    r.font.size = Pt(14)
    r.font.color.rgb = GREEN
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(22)
    r = p.add_run("Huevos El Granjero")
    r.font.size = Pt(12.5)
    r.font.color.rgb = GOLD_DARK

    meta = []
    quote = ""
    for ln in lines:
        m = re.match(r"^\*\*(.+?):\*\*\s*(.+?)\s*$", ln)
        if m:
            meta.append((m.group(1), m.group(2)))
        elif ln.startswith("> "):
            quote = ln[2:].strip()
    if meta:
        table = doc.add_table(rows=len(meta), cols=2)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False
        for i, (k, v) in enumerate(meta):
            c0, c1 = table.rows[i].cells
            c0.width = Cm(4.2)
            c1.width = Cm(10.2)
            p0 = c0.paragraphs[0]
            r0 = p0.add_run(k)
            r0.bold = True
            r0.font.size = Pt(10)
            p1 = c1.paragraphs[0]
            add_inline(p1, v, size=10)
            set_cell_shading(c0, CREAM_HEX)
        set_table_borders(table, "DDDDDD")
    if quote:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(20)
        r = p.add_run(quote)
        r.italic = True
        r.font.size = Pt(9.5)
        r.font.color.rgb = MUTED

    # salto de página después de la portada
    p = doc.add_paragraph()
    p.add_run().add_break(WD_BREAK.PAGE)


def style_table(table):
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(table)
    for r_idx, row in enumerate(table.rows):
        set_repeat_header(row) if r_idx == 0 else None
        for cell in row.cells:
            set_cell_margins(cell)
            if r_idx == 0:
                set_cell_shading(cell, WINE_HEX)
            elif r_idx % 2 == 0:
                set_cell_shading(cell, CREAM_HEX)
            for para in cell.paragraphs:
                para.paragraph_format.space_after = Pt(0)
                para.paragraph_format.space_before = Pt(0)
                para.paragraph_format.line_spacing = 1.04
                for run in para.runs:
                    run.font.size = Pt(8.6)
                    if r_idx == 0:
                        run.bold = True
                        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)


def add_table(doc, raw_rows):
    if not raw_rows:
        return
    header = split_table_row(raw_rows[0])
    data_rows = [split_table_row(r) for r in raw_rows[2:]] if len(raw_rows) > 2 else []
    ncols = max([len(header)] + [len(r) for r in data_rows])
    table = doc.add_table(rows=1 + len(data_rows), cols=ncols)
    for j in range(ncols):
        cell = table.rows[0].cells[j]
        txt = header[j] if j < len(header) else ""
        p = cell.paragraphs[0]
        add_inline(p, txt, size=8.6, color=RGBColor(0xFF, 0xFF, 0xFF), bold_all=True)
    for i, row in enumerate(data_rows, start=1):
        for j in range(ncols):
            cell = table.rows[i].cells[j]
            txt = row[j] if j < len(row) else ""
            p = cell.paragraphs[0]
            add_inline(p, txt, size=8.6)
    style_table(table)
    # espacio después de la tabla
    sp = doc.add_paragraph()
    sp.paragraph_format.space_after = Pt(2)
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.line_spacing = 0.6


def build_body(doc, lines):
    first_h2 = True
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].rstrip()
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped == "---":
            i += 1
            continue
        if stripped.startswith("#### "):
            doc.add_heading(stripped[5:].strip(), level=3)
            i += 1
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=2)
            i += 1
            continue
        if stripped.startswith("## "):
            title = stripped[3:].strip()
            p = doc.add_paragraph(style="Heading 1")
            add_inline(p, title)
            if not first_h2:
                p.paragraph_format.page_break_before = True
            first_h2 = False
            i += 1
            continue
        if stripped.startswith("# "):
            # Título suelto (poco común en el cuerpo)
            p = doc.add_paragraph(style="Heading 1")
            add_inline(p, stripped[2:].strip())
            i += 1
            continue
        if stripped.startswith("|"):
            block = []
            while i < n and lines[i].strip().startswith("|"):
                block.append(lines[i].rstrip())
                i += 1
            add_table(doc, block)
            continue
        if stripped.startswith("> "):
            quote_lines = []
            while i < n and lines[i].strip().startswith(">"):
                quote_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.4)
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(5)
            add_inline(p, " ".join(quote_lines), size=9.5)
            for run in p.runs:
                run.italic = True
                run.font.color.rgb = MUTED
            continue
        m_b = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        if m_b:
            indent = len(m_b.group(1).expandtabs(2))
            level = 1 if indent < 2 else (2 if indent < 4 else 3)
            style = "List Bullet" if level == 1 else ("List Bullet 2" if level == 2 else "List Bullet 3")
            try:
                p = doc.add_paragraph(style=style)
            except KeyError:
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.6 * level)
                add_inline(p, "• ", size=10.5)
            add_inline(p, m_b.group(2).strip(), size=10.5)
            i += 1
            continue
        m_n = re.match(r"^(\s*)(\d+)\.\s+(.*)$", line)
        if m_n:
            indent = len(m_n.group(1).expandtabs(2))
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.7 + 0.5 * (indent // 2))
            p.paragraph_format.first_line_indent = Cm(-0.5)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.line_spacing = 1.1
            r = p.add_run(m_n.group(2) + ". ")
            r.bold = True
            add_inline(p, m_n.group(3).strip(), size=10.5)
            i += 1
            continue
        # párrafo normal: unir líneas consecutivas que no son de otro bloque
        para = [stripped]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if (not nxt or nxt.startswith(("#", "|", "> ", "- ", "* ", "---"))
                    or re.match(r"^\d+\.\s", nxt)):
                break
            para.append(nxt)
            i += 1
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(4.5)
        add_inline(p, " ".join(para), size=10.5)


def main():
    with open(MD_PATH, "r", encoding="utf-8") as f:
        text = f.read().replace("\r\n", "\n")
    lines = text.split("\n")
    # La portada consume el título, el subtítulo y los datos de versión;
    # el cuerpo comienza en el segundo "## " (Índice).
    h2_indices = [idx for idx, ln in enumerate(lines) if ln.startswith("## ")]
    body_start = h2_indices[1] if len(h2_indices) > 1 else (h2_indices[0] if h2_indices else 0)
    cover_lines = lines[:body_start]
    body_lines = lines[body_start:]

    doc = setup_document()
    build_cover(doc, cover_lines)
    build_body(doc, body_lines)
    doc.core_properties.title = "Manual de usuario - Control Horario y Nómina"
    doc.core_properties.author = "Huevos El Granjero"
    doc.core_properties.subject = "Manual de usuario del Sistema de Control Horario y Nómina"
    doc.save(DOCX_PATH)
    print("DOCX generado:", DOCX_PATH)


if __name__ == "__main__":
    sys.exit(main())
