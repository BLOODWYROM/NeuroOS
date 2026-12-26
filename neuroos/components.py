"""Strict, non-executable response components and bounded calculator programs."""
import math
import re

MAX_NUMBER = 1e12
OPS = {"+", "-", "*", "/"}

def _text(value, length=200):
    return isinstance(value,str) and len(value)<=length

def _number(value):
    return type(value) in (int,float) and abs(value)<=MAX_NUMBER and math.isfinite(value)

def _id(value):
    return isinstance(value,str) and bool(re.fullmatch(r"[a-z][a-z0-9_]{0,31}",value)) and value not in {"constructor","prototype"}

def _calculator(item):
    if set(item)!={"type","title","inputs","program","result_label"} or not _text(item["result_label"],80):
        raise ValueError("Invalid calculator keys")
    fields,tokens=item["inputs"],item["program"]
    if not isinstance(fields,list) or not 1<=len(fields)<=8 or not isinstance(tokens,list) or not 1<=len(tokens)<=40:
        raise ValueError("Invalid calculator shape")
    ids=set()
    for field in fields:
        if (not isinstance(field,dict) or set(field)!={"id","label","min","max","default"}
                or not _id(field["id"]) or field["id"] in ids or not _text(field["label"],80)
                or not all(_number(field[k]) for k in ("min","max","default"))
                or not field["min"]<=field["default"]<=field["max"] or field["min"]==field["max"]):
            raise ValueError("Invalid calculator input")
        ids.add(field["id"])
    depth=0;used=set()
    for token in tokens:
        if not isinstance(token,dict) or len(token)!=1:
            raise ValueError("Invalid calculator token")
        if "input" in token and _id(token["input"]) and token["input"] in ids:
            used.add(token["input"]);depth+=1
        elif "number" in token and _number(token["number"]):
            depth+=1
        elif "op" in token and isinstance(token["op"],str) and token["op"] in OPS and depth>=2:
            depth-=1
        else:raise ValueError("Invalid calculator operation")
    if depth!=1 or used!=ids:
        raise ValueError("Calculator must consume all inputs and return one value")

def _form(item):
    if set(item)!={"type","title","fields"} or not isinstance(item["fields"],list) or not 1<=len(item["fields"])<=12:
        raise ValueError("Invalid form")
    ids=set()
    for f in item["fields"]:
        if (not isinstance(f,dict) or not {"id","label","kind"}<=set(f)
                or not _id(f["id"]) or f["id"] in ids or not _text(f["label"],100)):
            raise ValueError("Invalid field")
        ids.add(f["id"])
        if f["kind"]=="text":
            if set(f)!={"id","label","kind","default"} or not _text(f["default"],500):
                raise ValueError("Invalid text field")
        elif f["kind"]=="check":
            if set(f)!={"id","label","kind","default"} or type(f["default"]) is not bool:
                raise ValueError("Invalid checkbox")
        elif f["kind"]=="choice":
            if (set(f)!={"id","label","kind","options","default"} or not isinstance(f["options"],list)
                    or not 2<=len(f["options"])<=12 or not all(_text(v,100) and v for v in f["options"])
                    or len(set(f["options"]))!=len(f["options"]) or f["default"] not in f["options"]):
                raise ValueError("Invalid choice")
        else:raise ValueError("Invalid form field kind")

def validate_components(items):
    if not isinstance(items,list) or len(items)>5:
        raise ValueError("Invalid components")
    for item in items:
        if not isinstance(item,dict) or not _text(item.get("title"),120):
            raise ValueError("Invalid component")
        if item.get("type")=="table":
            if set(item)!={"type","title","columns","rows"}:
                raise ValueError("Invalid table keys")
            columns,rows=item["columns"],item["rows"]
            if not isinstance(columns,list) or not 1<=len(columns)<=8 or not all(_text(x,80) for x in columns) or not isinstance(rows,list) or len(rows)>100:
                raise ValueError("Invalid table shape")
            if any(not isinstance(row,list) or len(row)!=len(columns) or any(not (_text(x) or _number(x) or x is None) for x in row) for row in rows):
                raise ValueError("Invalid table cells")
        elif item.get("type") in ("bars","line"):
            minimum=2 if item["type"]=="line" else 1
            if set(item)!={"type","title","items"} or not isinstance(item["items"],list) or not minimum<=len(item["items"])<=30:
                raise ValueError("Invalid chart")
            if any(not isinstance(x,dict) or set(x)!={"label","value"} or not _text(x["label"],100) or not _number(x["value"]) or (item["type"]=="bars" and x["value"]<0) for x in item["items"]):
                raise ValueError("Invalid chart data")
        elif item.get("type")=="map":
            if (set(item)!={"type","title","points"} or not isinstance(item["points"],list)
                    or not 1<=len(item["points"])<=60):
                raise ValueError("Use 1–60 map points")
            for point in item["points"]:
                if (not isinstance(point,dict) or set(point)!={"label","lat","lon"}
                        or not _text(point["label"],100) or not point["label"].strip()
                        or not _number(point["lat"]) or not -90<=point["lat"]<=90
                        or not _number(point["lon"]) or not -180<=point["lon"]<=180):
                    raise ValueError("Invalid map coordinates")
        elif item.get("type")=="calculator":_calculator(item)
        elif item.get("type")=="form":_form(item)
        else:raise ValueError("Unknown component")
    return items

def calculate_component(component, values):
    """Evaluate exactly the same finite arithmetic subset as the UI, no eval."""
    _calculator(component)
    if not isinstance(values,dict) or set(values)!={f["id"] for f in component["inputs"]}:
        raise ValueError("Calculator input mismatch")
    for field in component["inputs"]:
        v=values[field["id"]]
        if not _number(v) or not field["min"]<=v<=field["max"]:
            raise ValueError("Calculator input out of range")
    stack=[]
    for token in component["program"]:
        if "input" in token:stack.append(values[token["input"]])
        elif "number" in token:stack.append(token["number"])
        else:
            b,a=stack.pop(),stack.pop();op=token["op"]
            if op=="/" and b==0:raise ValueError("Division by zero")
            result=a+b if op=="+" else a-b if op=="-" else a*b if op=="*" else a/b
            if not _number(result): raise ValueError("Result out of range")
            stack.append(result)
    return stack[0]
