"""Bounded native Office/PDF reports and multi-sheet workbooks.

All inputs are data, not macros, formulas, external URLs or executable templates.
Reopen the generated binary and check its content before returning it.
"""
from __future__ import annotations

import io
import math
import re
import textwrap
from xml.sax.saxutils import escape

NAVY="143D50"

def _text(value,limit,*,empty=False):
    if (not isinstance(value,str) or len(value)>limit or (not empty and not value.strip())
            or any(ord(c)<32 and c not in "\n\t" for c in value)):
        raise ValueError("Invalid bounded text")
    return value

def _cell(value,limit=300):
    if value is None:return ""
    if type(value) is bool:return "True" if value else "False"
    if type(value) in (int,float) and abs(value)<=1e12 and math.isfinite(value):return str(value)
    return _text(value,limit,empty=True)

def _report_blocks(blocks):
    if not isinstance(blocks,list) or not 1<=len(blocks)<=20:raise ValueError("Provide 1–20 report blocks")
    result=[]
    for b in blocks:
        if not isinstance(b,dict) or "heading" not in b:raise ValueError("Invalid report block")
        heading=_text(b["heading"],70)
        if b.get("type")=="paragraph" and set(b)=={"type","heading","text"}:
            result.append({"type":"paragraph","heading":heading,"text":_text(b["text"],3000)})
        elif b.get("type")=="table" and set(b)=={"type","heading","columns","rows"}:
            columns=b["columns"];rows=b["rows"]
            if not isinstance(columns,list) or not 1<=len(columns)<=5 or not isinstance(rows,list) or not 1<=len(rows)<=30:
                raise ValueError("Table shape exceeds bounds")
            columns=[_text(c,45) for c in columns]
            if any(not isinstance(r,list) or len(r)!=len(columns) for r in rows):raise ValueError("Invalid table row")
            result.append({"type":"table","heading":heading,"columns":columns,"rows":[[_cell(v,160) for v in r] for r in rows]})
        else:raise ValueError("Use paragraph or table blocks")
    return result

def make_report(ext,title,blocks):
    title=_text(title,100)
    blocks=_report_blocks(blocks)
    buf=io.BytesIO()
    if ext==".docx":
        from docx import Document
        doc=Document()
        doc.add_heading(title,0)
        for b in blocks:
            doc.add_heading(b["heading"],1)
            if b["type"]=="paragraph":doc.add_paragraph(b["text"]);continue
            table=doc.add_table(rows=1,cols=len(b["columns"]));table.style="Light Shading Accent 1"
            for i,v in enumerate(b["columns"]):table.rows[0].cells[i].text=v
            for row in b["rows"]:
                for cell,v in zip(table.add_row().cells,row):cell.text=v
        doc.save(buf)
        reopened=Document(io.BytesIO(buf.getvalue()))
        expected=[title]+[v for b in blocks for v in ([b["heading"],b["text"]] if b["type"]=="paragraph" else [b["heading"]])]
        if [p.text for p in reopened.paragraphs]!=expected:raise ValueError("DOCX report paragraph verification failed")
        tables=[[[c.text for c in r.cells] for r in t.rows] for t in reopened.tables]
        if tables!=[[b["columns"],*b["rows"]] for b in blocks if b["type"]=="table"]:raise ValueError("DOCX report table verification failed")
    elif ext==".pdf":
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle
        from pypdf import PdfReader
        # Built-in fonts predictably render ASCII; never silently drop glyphs.
        def p(v,style):
            if not v.isascii():raise ValueError("PDF report supports ASCII; use DOCX for Unicode")
            return Paragraph(escape(v).replace("\n","<br/>"),style)
        styles=getSampleStyleSheet()
        story=[p(title,styles["Title"])]
        for b in blocks:
            story.append(p(b["heading"],styles["Heading2"]))
            if b["type"]=="paragraph":story.append(p(b["text"],styles["BodyText"]))
            else:
                rows=[b["columns"],*b["rows"]]
                table=Table([[p(v,styles["BodyText"]) for v in row] for row in rows],
                            colWidths=[450/len(b["columns"])]*len(b["columns"]),repeatRows=1)
                table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#dcefeb")),
                    ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f2f7f8")]),
                    ("GRID",(0,0),(-1,-1),.35,colors.HexColor("#aac2c7")),("VALIGN",(0,0),(-1,-1),"TOP")]))
                story.append(table)
            story.append(Spacer(1,12))
        SimpleDocTemplate(buf,title=title).build(story)
        reader=PdfReader(io.BytesIO(buf.getvalue()),strict=True)
        text=" ".join(" ".join((p.extract_text() or "").split()) for p in reader.pages)
        # Verify every heading and all nonempty cell/paragraph words survived.
        # PDF line breaks are layout-dependent, so compare normalized whitespace.
        norm=lambda s:" ".join(s.split())
        expected=[title]+[b["heading"] for b in blocks]
        for b in blocks:
            if b["type"]=="paragraph":expected.append(b["text"])
            else:expected.extend(v for r in [b["columns"],*b["rows"]] for v in r)
        if not reader.pages or any(norm(v) and norm(v) not in text for v in expected):
            raise ValueError("PDF report text verification failed; reduce long cells or words")
    elif ext==".pptx":
        from pptx import Presentation
        from pptx.util import Inches,Pt
        from pptx.dml.color import RGBColor
        deck=Presentation();deck.slide_width=Inches(13.333);deck.slide_height=Inches(7.5)
        def textbox(slide,x,y,w,h,text,size,bold=False,color=NAVY):
            shape=slide.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h))
            frame=shape.text_frame;frame.word_wrap=True;frame.text=text
            for p in frame.paragraphs:
                for run in p.runs:
                    run.font.size=Pt(size);run.font.bold=bold;run.font.color.rgb=RGBColor.from_string(color)
            return shape
        cover=deck.slides.add_slide(deck.slide_layouts[6])
        textbox(cover,.65,2.2,12,2.1,title,34,True)
        plan=[]
        for b in blocks:
            if b["type"]=="paragraph":
                lines=[line for para in b["text"].splitlines() for line in (textwrap.wrap(para,95) or [""])]
                for start in range(0,len(lines),8):
                    header=b["heading"]+(" (continued)" if start else "")
                    body="\n".join(lines[start:start+8]);slide=deck.slides.add_slide(deck.slide_layouts[6])
                    textbox(slide,.6,.45,12,.8,header,27,True)
                    textbox(slide,.7,1.5,11.9,5.4,body,21)
                    plan.append((header,body,None))
            else:
                for start in range(0,len(b["rows"]),6):
                    rows=[b["columns"],*b["rows"][start:start+6]]
                    # Bound row height by refusing verbose cells in slide tables.
                    if any(len(v)>80 or "\n" in v or "\t" in v for row in rows for v in row):
                        raise ValueError("Slide table cells must be short single-line text")
                    header=b["heading"]+(" (continued)" if start else "");slide=deck.slides.add_slide(deck.slide_layouts[6])
                    textbox(slide,.6,.45,12,.8,header,27,True)
                    table=slide.shapes.add_table(len(rows),len(rows[0]),Inches(.65),Inches(1.5),Inches(12),Inches(min(5.4,.73*len(rows)))).table
                    for i,row in enumerate(rows):
                        for j,v in enumerate(row):
                            cell=table.cell(i,j);cell.text=v;cell.fill.solid();cell.fill.fore_color.rgb=RGBColor.from_string(NAVY if i==0 else ("EFF5F6" if i%2 else "FFFFFF"))
                            for p in cell.text_frame.paragraphs:
                                for run in p.runs:run.font.size=Pt(14);run.font.bold=i==0;run.font.color.rgb=RGBColor.from_string("FFFFFF" if i==0 else NAVY)
                    plan.append((header,None,rows))
            if len(plan)>40:raise ValueError("Presentation exceeds 40 content slides")
        deck.save(buf);reopened=Presentation(io.BytesIO(buf.getvalue()))
        if len(reopened.slides)!=len(plan)+1 or reopened.slides[0].shapes[0].text!=title:raise ValueError("Slide verification failed")
        for slide,(heading,body,rows) in zip(list(reopened.slides)[1:],plan):
            if slide.shapes[0].text!=heading:raise ValueError("Slide heading verification failed")
            if rows is None:
                if slide.shapes[1].text!=body:raise ValueError("Slide text verification failed")
            else:
                table=slide.shapes[1].table
                if [[table.cell(i,j).text for j in range(len(rows[0]))] for i in range(len(rows))]!=rows:raise ValueError("Slide table verification failed")
    else:raise ValueError("Report requires .docx, .pptx or .pdf")
    return buf.getvalue()


def make_workbook(sheets):
    """Native multi-sheet literal cells and charts with verified data references."""
    from openpyxl import Workbook,load_workbook
    from openpyxl.chart import BarChart,LineChart,Reference
    from openpyxl.styles import Font,PatternFill
    from openpyxl.utils import get_column_letter
    if not isinstance(sheets,list) or not 1<=len(sheets)<=8:raise ValueError("Provide 1–8 sheets")
    book=Workbook();book.remove(book.active);seen=set();expected=[];cells=0
    for spec in sheets:
        if not isinstance(spec,dict) or set(spec)!={"name","rows","chart"}:raise ValueError("Invalid sheet")
        name=_text(spec["name"],31)
        if not re.fullmatch(r"[A-Za-z0-9 _-]{1,31}",name) or name.casefold() in seen:raise ValueError("Invalid or repeated sheet name")
        seen.add(name.casefold());rows=spec["rows"]
        if not isinstance(rows,list) or not 1<=len(rows)<=500 or not isinstance(rows[0],list) or not 1<=len(rows[0])<=20:raise ValueError("Invalid sheet bounds")
        width=len(rows[0]);cells+=len(rows)*width
        if cells>20000:raise ValueError("Workbook cell quota exceeded")
        sheet=book.create_sheet(name)
        for i,row in enumerate(rows,1):
            if not isinstance(row,list) or len(row)!=width:raise ValueError("Ragged workbook")
            for j,v in enumerate(row,1):
                if type(v) not in (str,int,float,bool,type(None)):raise ValueError("Invalid workbook value")
                if isinstance(v,str):_text(v,1000,empty=True)
                elif type(v) in (int,float) and (abs(v)>1e12 or not math.isfinite(v)):raise ValueError("Invalid numeric cell")
                c=sheet.cell(i,j,v)
                if isinstance(v,str):c.data_type="s"
                if i==1:c.font=Font(bold=True,color="FFFFFF");c.fill=PatternFill("solid",fgColor=NAVY)
        sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
        for j in range(1,width+1):
            sheet.column_dimensions[get_column_letter(j)].width=min(45,max(12,max(len(str(r[j-1] or "")) for r in rows)+2))
        chart=spec["chart"]
        if chart is not None:
            if (not isinstance(chart,dict) or set(chart)!={"type","title","category_column","value_columns"}
                or chart["type"] not in ("bar","line") or type(chart["category_column"]) is not int
                or not 1<=chart["category_column"]<=width or not isinstance(chart["value_columns"],list)
                or not 1<=len(chart["value_columns"])<=4 or not all(type(c) is int and 1<=c<=width and c!=chart["category_column"] for c in chart["value_columns"])
                or len(set(chart["value_columns"]))!=len(chart["value_columns"]) or not 2<=len(rows)<=101):
                raise ValueError("Invalid chart references")
            chart_title=_text(chart["title"],100);cc=chart["category_column"]
            for c in chart["value_columns"]:
                if not isinstance(rows[0][c-1],str) or not rows[0][c-1] or any(type(r[c-1]) not in (int,float) for r in rows[1:]):raise ValueError("Chart series requires heading and numeric cells")
            graph=BarChart() if chart["type"]=="bar" else LineChart()
            graph.title=chart_title;graph.width=18;graph.height=10
            for c in chart["value_columns"]:graph.add_data(Reference(sheet,min_col=c,min_row=1,max_row=len(rows)),titles_from_data=True)
            graph.set_categories(Reference(sheet,min_col=cc,min_row=2,max_row=len(rows)))
            sheet.add_chart(graph,get_column_letter(width+2)+"2")
        expected.append((name,rows,chart))
    buf=io.BytesIO();book.save(buf)
    reopened=load_workbook(io.BytesIO(buf.getvalue()),keep_links=False)
    try:
        if reopened.sheetnames!=[s[0] for s in expected]:raise ValueError("Sheet verification failed")
        for name,rows,chart in expected:
            sheet=reopened[name]
            for i,row in enumerate(rows,1):
                for j,v in enumerate(row,1):
                    cell=sheet.cell(i,j)
                    if cell.data_type=="f" or cell.value!=(None if v=="" else v):raise ValueError("Cell verification failed")
            if len(sheet._charts)!=(1 if chart else 0):raise ValueError("Chart verification failed")
            if chart:
                graph=sheet._charts[0]
                if len(graph.series)!=len(chart["value_columns"]):raise ValueError("Chart series verification failed")
                quoted="'"+name+"'!"
                for series,col in zip(graph.series,chart["value_columns"]):
                    letter=get_column_letter(col);category=get_column_letter(chart["category_column"])
                    if series.val.numRef.f!=f"{quoted}${letter}$2:${letter}${len(rows)}":raise ValueError("Chart values verification failed")
                    ref=series.cat.numRef or series.cat.strRef
                    if ref.f!=f"{quoted}${category}$2:${category}${len(rows)}":raise ValueError("Chart categories verification failed")
    finally:reopened.close()
    return buf.getvalue()
