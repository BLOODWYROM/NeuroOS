"""Strict, non-executable response components."""
import math

def _text(value, length=200):
    return isinstance(value,str) and len(value)<=length

def _number(value):
    return type(value) in (int,float) and abs(value)<=1e12 and math.isfinite(value)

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
            if not isinstance(columns,list) or not 1<=len(columns)<=8 or not all(_text(x,80) for x in columns) or not isinstance(rows,list) or len(rows)>30:
                raise ValueError("Invalid table shape")
            if any(not isinstance(row,list) or len(row)!=len(columns) or any(not (_text(x) or _number(x) or x is None) for x in row) for row in rows):
                raise ValueError("Invalid table cells")
        elif item.get("type")=="bars":
            if set(item)!={"type","title","items"} or not isinstance(item["items"],list) or not 1<=len(item["items"])<=20:
                raise ValueError("Invalid bar chart")
            if any(not isinstance(x,dict) or set(x)!={"label","value"} or not _text(x["label"],100) or not _number(x["value"]) or x["value"]<0 for x in item["items"]):
                raise ValueError("Invalid bar data")
        else:
            raise ValueError("Unknown component")
    return items
