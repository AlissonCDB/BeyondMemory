"""Gera o PDF do guia de QA de uma funcionalidade (anexo do ticket)."""
from __future__ import annotations

import os
import re
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFontFamily, stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageTemplate, Paragraph, Spacer,
                                Table, TableStyle)

# ---------- Fontes: usa as da marca quando existem; senão, as do sistema; senão, Helvetica ----------
_FONT_DIRS = [os.path.join(os.path.dirname(__file__), "fonts"),
              "/usr/share/fonts/truetype/google-fonts", "/usr/share/fonts/truetype/liberation",
              "/usr/share/fonts/truetype/dejavu",
              os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"),
              "/Library/Fonts", "/System/Library/Fonts/Supplemental"]


def _find(name: str) -> str | None:
    for d in _FONT_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


def _register(alias: str, *candidates: str) -> bool:
    for c in candidates:
        p = _find(c)
        if p:
            pdfmetrics.registerFont(TTFont(alias, p))
            return True
    return False


HEAD = "PTT-Head" if _register("PTT-Head", "Poppins-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf") else "Helvetica-Bold"
if _register("PTT-Body", "LiberationSans-Regular.ttf", "DejaVuSans.ttf", "arial.ttf", "Arial.ttf"):
    _register("PTT-Body-Bold", "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf")
    registerFontFamily("PTT-Body", normal="PTT-Body", bold="PTT-Body-Bold", italic="PTT-Body", boldItalic="PTT-Body-Bold")
    BODY, BODY_B = "PTT-Body", "PTT-Body-Bold"
else:
    BODY, BODY_B = "Helvetica", "Helvetica-Bold"
MONO = "PTT-Mono" if _register("PTT-Mono", "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf", "consola.ttf", "Courier New.ttf") else "Courier"
HAS_SYM = _register("PTT-Sym", "DejaVuSans.ttf", "seguisym.ttf")
BOX = "<font name='PTT-Sym'>☐</font>" if HAS_SYM else "[ ]"

# ---------- Cores (Tachyonix Design System) ----------
INDIGO = colors.HexColor("#2D185D"); TEAL = colors.HexColor("#05B0C1"); TEAL7 = colors.HexColor("#068494")
LIME = colors.HexColor("#C8D51E"); GRAY7 = colors.HexColor("#3A3A45"); GRAY5 = colors.HexColor("#767683")
GRAY2 = colors.HexColor("#E5E5EA"); GRAY1 = colors.HexColor("#F1F1F3"); WHITE = colors.white
WARN = colors.HexColor("#FBEFD9"); WARN_LINE = colors.HexColor("#E5A13A"); WARN7 = colors.HexColor("#8A5A12")

ST = {
    "title": ParagraphStyle("title", fontName=HEAD, fontSize=20, leading=26, textColor=INDIGO),
    "eyebrow": ParagraphStyle("eyebrow", fontName=HEAD, fontSize=8.5, leading=12, textColor=TEAL7),
    "h1": ParagraphStyle("h1", fontName=HEAD, fontSize=13, leading=18, textColor=INDIGO, spaceBefore=12, spaceAfter=5),
    "body": ParagraphStyle("body", fontName=BODY, fontSize=10.5, leading=15, textColor=GRAY7, spaceAfter=4),
    "cell": ParagraphStyle("cell", fontName=BODY, fontSize=9.5, leading=13, textColor=GRAY7),
    "cellb": ParagraphStyle("cellb", fontName=BODY_B, fontSize=9.5, leading=13, textColor=INDIGO),
    "cellm": ParagraphStyle("cellm", fontName=MONO, fontSize=8.5, leading=12, textColor=GRAY7),
    "th": ParagraphStyle("th", fontName=HEAD, fontSize=9, leading=12, textColor=WHITE),
    "bullet": ParagraphStyle("bullet", fontName=BODY, fontSize=10.5, leading=15, textColor=GRAY7,
                             leftIndent=12, bulletIndent=2, spaceAfter=2),
    "note": ParagraphStyle("note", fontName=BODY, fontSize=9.5, leading=13.5, textColor=WARN7),
    "meta": ParagraphStyle("meta", fontName=BODY, fontSize=9, leading=12, textColor=GRAY5),
}
W = A4[0] - 40 * mm


def t(s: str) -> str:
    """Escapa texto vindo da IA e destaca 'A CONFIRMAR'."""
    s = escape(str(s or ""))
    return re.sub(r"(A CONFIRMAR:?)", r"<b>\1</b>", s)


def P(s: str, style: str = "body", raw: bool = False) -> Paragraph:
    return Paragraph(s if raw else t(s), ST[style])


def bullets(items: list[str]) -> list[Paragraph]:
    return [Paragraph(t(i), ST["bullet"], bulletText="•") for i in items] or [P("Nenhum item identificado.")]


def grid(rows: list[list[str]], widths: list[float], first_bold: bool = True, mono_col: int | None = None) -> Table:
    data = [[P(c, "th") for c in rows[0]]]
    for r in rows[1:]:
        data.append([P(c, "cellm" if i == mono_col else ("cellb" if i == 0 and first_bold else "cell"))
                     for i, c in enumerate(r)])
    tbl = Table(data, colWidths=widths, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INDIGO), ("LINEBELOW", (0, 1), (-1, -1), 0.5, GRAY2),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return tbl


def note_box(html: str) -> Table:
    tbl = Table([[Paragraph(html, ST["note"])]], colWidths=[W])
    tbl.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), WARN), ("LINEBEFORE", (0, 0), (0, 0), 3, WARN_LINE),
                             ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                             ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    return tbl


def _fit(text: str, font: str, size: float, width: float) -> str:
    if stringWidth(text, font, size) <= width:
        return text
    while text and stringWidth(text + "…", font, size) > width:
        text = text[:-1]
    return text + "…"


def flow_drawing(steps: list[str], highlight: int | None, note: str) -> Drawing:
    d = Drawing(W, 62)
    n = len(steps); gap = 14; bw = (W - gap * (n - 1)) / n; bh = 34; y = 18
    for i, s in enumerate(steps):
        x = i * (bw + gap)
        hl = highlight == i
        d.add(Rect(x, y, bw, bh, rx=7, ry=7, fillColor=INDIGO if hl else WHITE,
                   strokeColor=INDIGO if hl else GRAY2, strokeWidth=0.8))
        d.add(String(x + bw / 2, y + bh / 2 - 3.5, _fit(s, BODY_B, 9.5, bw - 10), fontName=BODY_B, fontSize=9.5,
                     fillColor=WHITE if hl else INDIGO, textAnchor="middle"))
        if i < n - 1:
            ax = x + bw + 2; ay = y + bh / 2
            d.add(Line(ax, ay, ax + gap - 6, ay, strokeColor=TEAL, strokeWidth=1.4))
            d.add(Polygon([ax + gap - 6, ay + 3, ax + gap - 2, ay, ax + gap - 6, ay - 3], fillColor=TEAL, strokeColor=TEAL))
    if highlight is not None and 0 <= highlight < n and note:
        cx = highlight * (bw + gap) + bw / 2
        cx = min(max(cx, 110), W - 110)
        d.add(String(cx, 4, _fit(note, BODY, 8, 220), fontName=BODY, fontSize=8, fillColor=WARN7, textAnchor="middle"))
    return d


def render(func: dict, files_info: list[dict], meta: dict, out_path: str) -> str:
    """func: uma funcionalidade do JSON da IA. files_info: [{path,status,added,removed}]. meta: commit/branch/autor/..."""
    sha7 = meta.get("commit", "")[:7]
    ticket = meta.get("ticket") or "Ainda não criado (modo teste)"
    footer = f"Guia de QA gerado por IA · commit {sha7} · Rascunho IA, sujeito a revisão"

    def on_page(c, doc):
        c.saveState()
        c.setFillColor(LIME); c.rect(20 * mm, A4[1] - 14 * mm, 18 * mm, 1.6 * mm, stroke=0, fill=1)
        c.setFont(BODY, 8); c.setFillColor(GRAY5)
        c.drawString(20 * mm, 12 * mm, footer)
        c.drawRightString(A4[0] - 20 * mm, 12 * mm, str(doc.page))
        c.restoreState()

    doc = BaseDocTemplate(out_path, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=22 * mm,
                          bottomMargin=20 * mm, title=f"Guia de QA - {func['titulo']}", author="Push-to-Ticket")
    doc.addPageTemplates([PageTemplate(id="p", onPage=on_page, frames=[Frame(
        doc.leftMargin, doc.bottomMargin, doc.width, doc.height, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)])])

    added = sum(f["added"] for f in files_info); removed = sum(f["removed"] for f in files_info)
    story = [P("GUIA DE QA · GERADO AUTOMATICAMENTE A PARTIR DO PUSH", "eyebrow"), Spacer(1, 3),
             P(func["titulo"], "title"), Spacer(1, 8)]

    meta_rows = [["Ticket", ticket, "Status", "Rascunho IA, aguardando revisão"],
                 ["Commit", sha7, "Branch", meta.get("branch", "")],
                 ["Autor", meta.get("author", ""), "Gerado em", meta.get("generated_at", "")],
                 ["Arquivos", f"{len(files_info)} alterados (+{added} / −{removed})", "Confiança da IA", func["confianca"]]]
    mt = Table([[P(a, "meta"), P(b, "cellb"), P(c, "meta"), P(d, "cellb")] for a, b, c, d in meta_rows],
               colWidths=[22 * mm, W / 2 - 22 * mm, 28 * mm, W / 2 - 28 * mm])
    mt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), GRAY1), ("LINEBELOW", (0, 0), (-1, -2), 0.5, GRAY2),
                            ("LEFTPADDING", (0, 0), (-1, -1), 7), ("TOPPADDING", (0, 0), (-1, -1), 4),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story += [mt, Spacer(1, 8)]

    warn = ("Documento gerado por IA a partir do código. Itens marcados como <b>A CONFIRMAR</b> não puderam ser "
            "deduzidos e devem ser validados com o dev antes do teste.")
    if meta.get("partial"):
        warn += " <b>O diff deste push foi cortado por tamanho:</b> a análise pode estar incompleta."
    story.append(note_box(warn))

    # 1. Resumo
    story += [P("1. Resumo da funcionalidade", "h1"), P(func["resumo"]),
              P(f"<b>Quem usa:</b> {t(func.get('quem_usa') or 'A CONFIRMAR')}. <b>Onde:</b> {t(func['onde'])}.", raw=True)]

    # 2. Requisitos
    if func["requisitos"]:
        rows = [["ID", "Requisito identificado no código", "Origem"]] + \
               [[r["id"], r["texto"], r["origem"]] for r in func["requisitos"]]
        story += [P("2. Requisitos funcionais", "h1"), grid(rows, [12 * mm, W - 12 * mm - 32 * mm, 32 * mm])]
    else:
        story += [P("2. Requisitos funcionais", "h1"), P("Nenhum requisito de negócio identificado (ajuste técnico).")]

    # 3. Fluxo
    story.append(KeepTogether([P("3. Fluxo da funcionalidade", "h1"),
                               flow_drawing(func["fluxo"], func.get("fluxo_destaque"), func.get("fluxo_nota", ""))]))

    # 4. Arquivos
    frows = [["Arquivo", "Alteração", "Linhas"]] + [
        [f["path"], f["status"], f"+{f['added']}" + (f" / −{f['removed']}" if f["removed"] else "")] for f in files_info]
    story.append(KeepTogether([P("4. Arquivos alterados", "h1"),
                               grid(frows, [W - 60 * mm, 32 * mm, 28 * mm], first_bold=False, mono_col=0)]))

    # 5. Pré-condições
    story += [KeepTogether([P("5. Pré-condições e dados de teste", "h1")] + bullets(func["pre_condicoes"]))]

    # 6. Cenários
    crow = [["ID", "Cenário", "Passos", "Resultado esperado", "Tipo"]] + [
        [c["id"], c["cenario"], c["passos"], c["resultado"], c["tipo"]] for c in func["cenarios"]]
    story += [P("6. Cenários de teste sugeridos", "h1"),
              grid(crow, [14 * mm, 34 * mm, 44 * mm, W - 14 * mm - 34 * mm - 44 * mm - 19 * mm, 19 * mm])]

    # 7-9
    story.append(KeepTogether([P("7. Impacto e regressão", "h1")] + bullets(func["regressao"])))
    story.append(KeepTogether([P("8. Riscos", "h1")] + bullets(func["riscos"])))
    story.append(KeepTogether([P("9. Pontos a confirmar com o dev", "h1")] + bullets(func["a_confirmar"])))

    # 10. Checklist
    ids = [c["id"] for c in func["cenarios"]]
    rng = f"{ids[0]} a {ids[-1]}" if len(ids) > 1 else ids[0]
    items = [f"Cenários {rng} executados", "Regressão da seção 7", "Pontos da seção 9 respondidos"]
    sym = ParagraphStyle("sym", parent=ST["cell"])
    ct = Table([[P(c, "th") for c in ["Item", "Resultado", "Observação"]]] +
               [[P(i, "cellb"), Paragraph(f"{BOX} OK   {BOX} Falhou", sym), P("", "cell")] for i in items],
               colWidths=[70 * mm, 38 * mm, W - 108 * mm])
    ct.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), INDIGO), ("GRID", (0, 1), (-1, -1), 0.5, GRAY2),
                            ("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 7),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 9)]))
    story.append(KeepTogether([P("10. Checklist do QA", "h1"), ct, Spacer(1, 10), Paragraph(
        f"Responsável QA: ______________________    Data: ___/___/______    Veredito: {BOX} Aprovado  {BOX} Reprovado",
        ST["cell"])]))

    doc.build(story)
    return out_path
