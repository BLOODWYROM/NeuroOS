"""Bounded passive text extraction from PDF and Office Open XML files.

No macros, links, archives on disk, OCR or external document fetching. Parsing
runs in a separate process with hard resource limits on POSIX.
"""
from __future__ import annotations
import json
import os
import subprocess
import sys
from pathlib import Path

FORMATS={".pdf",".docx",".xlsx",".pptx"}
CHILD=r'''
import resource,sys,io,json,re,zipfile,xml.etree.ElementTree as ET
resource.setrlimit(resource.RLIMIT_CPU,(4,5))
resource.setrlimit(resource.RLIMIT_AS,(384*1024*1024,384*1024*1024))
resource.setrlimit(resource.RLIMIT_FSIZE,(1000000,1000000))
raw=sys.stdin.buffer.read(2000001)
if len(raw)>2000000:raise ValueError("Document too large")
kind=sys.argv[1];parts=[];title=""
def tag(node):return node.tag.rsplit("}",1)[-1]
if kind==".pdf":
 from pypdf import PdfReader
 reader=PdfReader(io.BytesIO(raw),strict=True)
 if reader.is_encrypted:raise ValueError("Encrypted PDF")
 title=str((reader.metadata or {}).get("/Title",""))[:300]
 for i,page in enumerate(reader.pages):
  if i>=30:break
  text=page.extract_text() or ""
  if text.strip():parts.append(f"[Page {i+1}]\n"+text[:12000])
  if sum(map(len,parts))>48000:break
else:
 with zipfile.ZipFile(io.BytesIO(raw)) as z:
  infos=z.infolist()
  if len(infos)>500 or sum(x.file_size for x in infos)>12000000 or any(x.flag_bits&1 or x.file_size>4000000 for x in infos):raise ValueError("Archive exceeds safe bounds")
  names=set(z.namelist())
  if len(names)!=len(infos):raise ValueError("Duplicate archive entries")
  def xml(name):
   data=z.read(name)
   if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():raise ValueError("XML entities not allowed")
   return ET.fromstring(data)
  if kind==".docx":
   root=xml("word/document.xml")
   for p in root.iter():
    if tag(p)=="p":
     text="".join(n.text or "" for n in p.iter() if tag(n)=="t")
     if text:parts.append(text)
  elif kind==".pptx":
   slides=sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml",n)),key=lambda n:int(re.search(r"(\d+)\.xml",n).group(1)))
   for name in slides[:40]:
    parts.append("[Slide "+re.search(r"(\d+)\.xml",name).group(1)+"]")
    parts.extend(n.text or "" for n in xml(name).iter() if tag(n)=="t")
  elif kind==".xlsx":
   shared=[]
   if "xl/sharedStrings.xml" in names:
    for node in xml("xl/sharedStrings.xml"):
     if tag(node)=="si":shared.append("".join(n.text or "" for n in node.iter() if tag(n)=="t"))
   sheets=sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml",n)),key=lambda n:int(re.search(r"(\d+)\.xml",n).group(1)))
   for name in sheets[:12]:
    parts.append("[Sheet "+re.search(r"(\d+)\.xml",name).group(1)+"]")
    for row in (n for n in xml(name).iter() if tag(n)=="row"):
     cells=[]
     for c in row:
      if tag(c)!="c":continue
      val=next((n.text or "" for n in c if tag(n)=="v"),"")
      if c.get("t")=="s" and val.isdigit() and int(val)<len(shared):val=shared[int(val)]
      elif c.get("t")=="inlineStr":val="".join(n.text or "" for n in c.iter() if tag(n)=="t")
      # Display cached values only; never evaluate formulas.
      cells.append(c.get("r","")+": "+val[:500])
     if cells:parts.append(" | ".join(cells))
     if sum(map(len,parts))>48000:break
  else:raise ValueError("Unsupported format")
text="\n".join(parts)[:48000]
if not text.strip():raise ValueError("No extractable text")
print(json.dumps({"title":title,"text":text},ensure_ascii=False))
'''
def extract_document(data,suffix):
    if suffix not in FORMATS or not isinstance(data,bytes) or not 1<=len(data)<=2_000_000 or os.name!="posix":
        raise ValueError("Unsupported or oversized document")
    try:
        result=subprocess.run([sys.executable,"-I","-c",CHILD,suffix],input=data,capture_output=True,timeout=12,
                              env={"PATH":os.defpath,"PYTHONIOENCODING":"utf-8","HOME":"/nonexistent"})
        if result.returncode or len(result.stdout)>350_000:raise ValueError("Document could not be safely parsed")
        parsed=json.loads(result.stdout)
        if not isinstance(parsed,dict) or not isinstance(parsed.get("text"),str) or not parsed["text"].strip():raise ValueError("No extractable text")
        return parsed
    except (OSError,subprocess.SubprocessError,UnicodeError):
        raise ValueError("Document parsing unavailable or exceeded limits")
