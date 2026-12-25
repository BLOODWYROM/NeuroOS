"""Bounded, job-scoped input attachments. Never execute or extract archives."""
import base64
import hashlib
import io
import re
from pathlib import Path
from PIL import Image, ImageOps
from .document_read import FORMATS,extract_document

MAX_INPUT_BYTES=750_000
TEXT_EXT={".txt",".md",".csv",".json",".py",".js",".ts",".html",".css",".yaml",".yml",".sql",".xml"}

def normalize_image(data):
    with Image.open(io.BytesIO(data)) as image:
        if image.format not in ("PNG","JPEG") or image.width*image.height>4_000_000:
            raise ValueError("Only PNG/JPEG images up to four megapixels")
        image.load()
        image=ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((1280,1280))
        buffer=io.BytesIO()
        image.save(buffer,format="JPEG",quality=82)
        return buffer.getvalue()

def validate_inputs(items):
    if not isinstance(items,list) or len(items)>3:
        raise ValueError("Attach up to three files")
    result=[];total=0
    for item in items:
        if not isinstance(item,dict) or set(item)!={"name","base64"}:
            raise ValueError("Invalid input attachment")
        name=item["name"]
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,99}",name) or any(x[0]==name for x in result):
            raise ValueError("Use unique simple attachment filenames")
        encoded=item["base64"]
        if not isinstance(encoded,str) or len(encoded)>MAX_INPUT_BYTES*4//3+4:
            raise ValueError("Attachment exceeds size limit")
        try:
            raw=base64.b64decode(encoded,validate=True)
        except (ValueError,TypeError):
            raise ValueError("Invalid attachment encoding")
        total+=len(raw)
        if not raw or total>MAX_INPUT_BYTES:
            raise ValueError("Attachments must total at most 750 KB")
        suffix=Path(name).suffix.lower()
        if suffix in (".png",".jpg",".jpeg"):
            try:
                raw=normalize_image(raw)
            except (OSError,ValueError,Image.DecompressionBombError):
                raise ValueError("Invalid or oversized PNG/JPEG")
            kind="image"
        elif suffix in FORMATS:
            raw=extract_document(raw,suffix)["text"].encode("utf-8")
            kind="text"
        elif suffix in TEXT_EXT:
            if len(raw)>24000:
                raise ValueError("Text attachment exceeds 24 KB")
            raw.decode("utf-8")
            kind="text"
        else:
            raise ValueError("Unsupported attachment type")
        result.append((name,kind,raw,hashlib.sha256(raw).hexdigest()))
    if sum(len(x[2]) for x in result)>MAX_INPUT_BYTES:
        raise ValueError("Normalized attachments exceed limit")
    return result
