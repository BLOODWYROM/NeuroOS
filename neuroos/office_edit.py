"""Bounded structural editing of real Office artifacts in a separate process.

The original file is never modified. Edits affect existing text or literal
cells only; macros, embedded objects, external relationships and formulas are
rejected. The saved binary is reopened and the changed fields are verified.
"""
from __future__ import annotations
import base64
import json
import os
import subprocess
import sys

FORMATS={".docx",".xlsx",".pptx"}
CHILD=r'''
import base64,io,json,math,re,resource,sys,zipfile,xml.etree.ElementTree as ET
resource.setrlimit(resource.RLIMIT_CPU,(8,9))
resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
resource.setrlimit(resource.RLIMIT_FSIZE,(3000000,3000000))
request=json.loads(sys.stdin.buffer.read(3500001))
raw=base64.b64decode(request["data"],validate=True);kind=request["format"];changes=request["changes"]
if not 1<=len(raw)<=2000000 or kind not in (".docx",".xlsx",".pptx"):raise ValueError("Invalid source")
def preflight(data):
 with zipfile.ZipFile(io.BytesIO(data)) as z:
  infos=z.infolist()
  if len(infos)>500 or sum(x.file_size for x in infos)>12000000 or len({x.filename for x in infos})!=len(infos):raise ValueError("Archive bounds")
  for info in infos:
   name=info.filename
   if info.flag_bits&1 or info.file_size>4000000 or name.startswith("/") or "\\" in name or ".." in name.split("/") or re.search(r"(vbaProject|/activeX/|/embeddings/|/externalLinks/)",name,re.I):raise ValueError("Unsupported active package part")
   if name.endswith((".xml",".rels")):
    data=z.read(info)
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():raise ValueError("XML entities")
    if name.endswith(".rels") and any(n.get("TargetMode","").lower()=="external" for n in ET.fromstring(data).iter()):raise ValueError("External relationships")
preflight(raw)
def load(data):
 if kind==".docx":
  from docx import Document
  return Document(io.BytesIO(data))
 if kind==".pptx":
  from pptx import Presentation
  return Presentation(io.BytesIO(data))
 from openpyxl import load_workbook
 return load_workbook(io.BytesIO(data),keep_links=False,data_only=False)
def fields(doc):
 results=[];refs={};size=0;truncated=False
 def add(identifier,label,value,ref,group):
  nonlocal size,truncated
  n=len(str(value)) if value is not None else 0
  if len(results)>=1200 or n>6000 or size+n>100000:
   truncated=True;return
  if type(value) not in (str,int,float,bool,type(None)) or type(value) in (float,int) and (not math.isfinite(value) or abs(value)>1e15):
   truncated=True;return
  size+=n;results.append({"id":identifier,"label":label,"value":value,"group":group});refs[identifier]=ref
 if kind==".docx":
  for i,p in enumerate(doc.paragraphs):
   if i>=160:truncated=True;break
   add("p"+str(i),p.style.name+" · paragraph "+str(i+1),p.text,p,"Document")
  for i,table in enumerate(doc.tables):
   if i>=30:truncated=True;break
   for r,row in enumerate(table.rows):
    for c,cell in enumerate(row.cells):
     props=cell._tc.tcPr
     if props is not None and (props.gridSpan is not None or props.vMerge is not None):truncated=True;continue
     for k,p in enumerate(cell.paragraphs):
      add(f"t{i}r{r}c{c}p{k}",f"Row {r+1} · column {c+1} · text {k+1}",p.text,p,f"Table {i+1}")
 elif kind==".pptx":
  for i,slide in enumerate(doc.slides):
   if i>=60:truncated=True;break
   for j,shape in enumerate(slide.shapes):
    if shape.has_text_frame:
     for k,p in enumerate(shape.text_frame.paragraphs):
      add(f"s{i}h{j}p{k}",shape.name+" · paragraph "+str(k+1),p.text,p,"Slide "+str(i+1))
    if shape.has_table:
     for r in range(len(shape.table.rows)):
      for c in range(len(shape.table.columns)):
       cell=shape.table.cell(r,c)
       if cell.is_spanned or cell.is_merge_origin:truncated=True;continue
       for k,p in enumerate(cell.text_frame.paragraphs):
        add(f"s{i}h{j}r{r}c{c}p{k}",f"Table {j+1} · row {r+1} · column {c+1}",p.text,p,"Slide "+str(i+1))
 else:
  if len(doc.worksheets)>12:raise ValueError("Too many sheets")
  for i,sheet in enumerate(doc.worksheets):
   if sheet.max_row>500 or sheet.max_column>40:raise ValueError("Sheet bounds")
   for row in sheet.iter_rows():
    for cell in row:
     if cell.data_type=="f":raise ValueError("Executable formulas not supported")
     if type(cell).__name__=="MergedCell":continue
     add(f"s{i}c{cell.coordinate}",cell.coordinate,cell.value,cell,sheet.title)
 return results,refs,truncated
doc=load(raw)
items,refs,truncated=fields(doc)
if changes is None:
 print(json.dumps({"format":kind,"fields":items,"truncated":truncated},ensure_ascii=False,allow_nan=False));sys.exit(0)
if not isinstance(changes,list) or not 1<=len(changes)<=100:raise ValueError("Edit count")
seen=set();values={}
for edit in changes:
 if not isinstance(edit,dict) or set(edit)!={"id","value"}:raise ValueError("Invalid edit")
 key,val=edit["id"],edit["value"]
 if not isinstance(key,str) or key not in refs or key in seen:raise ValueError("Unknown or duplicate field")
 seen.add(key);ref=refs[key]
 if kind==".xlsx":
  if type(val) not in (str,int,float,bool,type(None)) or isinstance(val,str) and len(val)>2000 or type(val) in (int,float) and (not math.isfinite(val) or abs(val)>1e15):raise ValueError("Invalid cell value")
  ref.value=val
  if isinstance(val,str):ref.data_type="s"
 else:
  if not isinstance(val,str) or len(val)>6000:raise ValueError("Invalid paragraph")
  # Preserve paragraph/shape style and the first run; mixed inline
  # formatting within a changed field becomes the first run's style.
  if ref.runs:
   ref.runs[0].text=val
   for run in ref.runs[1:]:run.text=""
  else:ref.add_run().text=val
 values[key]=val
buf=io.BytesIO();doc.save(buf);out=buf.getvalue()
if len(out)>2000000:raise ValueError("Edited artifact too large")
preflight(out)
reopened=load(out)
checked,_,_=fields(reopened);actual={f["id"]:f["value"] for f in checked}
if any(key not in actual or actual[key]!=value for key,value in values.items()):raise ValueError("Edited field verification failed")
print(json.dumps({"data":base64.b64encode(out).decode("ascii"),"edited":len(values)}))
'''


def _run(data, suffix, changes):
    if suffix not in FORMATS or not isinstance(data, bytes) or not 1<=len(data)<=2_000_000 or os.name!="posix":
        raise ValueError("Unsupported or oversized editable Office artifact")
    payload=json.dumps({"data":base64.b64encode(data).decode("ascii"),"format":suffix,"changes":changes},ensure_ascii=False,allow_nan=False).encode()
    if len(payload)>3_500_000:
        raise ValueError("Office edit payload exceeds limit")
    try:
        result=subprocess.run([sys.executable,"-I","-c",CHILD],input=payload,capture_output=True,timeout=15,
                              env={"PATH":os.defpath,"PYTHONIOENCODING":"utf-8","HOME":"/nonexistent"})
        if result.returncode or len(result.stdout)>3_000_000:
            raise ValueError("Office artifact could not be safely edited or inspected")
        return json.loads(result.stdout)
    except (OSError,subprocess.SubprocessError,UnicodeError) as exc:
        raise ValueError("Office editing unavailable or exceeded limits") from exc


def inspect_artifact(data,suffix):
    return _run(data,suffix,None)


def edit_artifact(data,suffix,changes):
    if not isinstance(changes,list) or not 1<=len(changes)<=100:
        raise ValueError("Provide 1–100 changed fields")
    result=_run(data,suffix,changes)
    edited=base64.b64decode(result["data"],validate=True)
    if not 1<=len(edited)<=2_000_000 or result["edited"]!=len(changes):
        raise ValueError("Edited artifact verification failed")
    return edited
