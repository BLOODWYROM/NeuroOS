"""Small, real tool registry: bounded calculation and immutable job-scoped files."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from .backends import evaluate

MAX_FILE = 2_000_000
MAX_FILES = 24
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".sql", ".yaml", ".xml"}
OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx", ".pdf"}


def name_check(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,99}", name):
        raise ValueError("Use a simple filename, not a path")
    if Path(name).suffix.lower() not in TEXT_EXTENSIONS | OFFICE_EXTENSIONS:
        raise ValueError("Unsupported artifact extension")
    return name


class Workspace:
    def __init__(self, directory: Path):
        self.directory = directory

    def read(self, name: str) -> bytes:
        name_check(name)
        fd = os.open(self.directory / name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
                raise ValueError("Not a bounded regular artifact")
            data = stream.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError("Artifact exceeds size limit")
        return data

    def info(self, name: str) -> dict:
        data = self.read(name)
        return {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    def list(self) -> list[dict]:
        result = []
        for path in sorted(self.directory.iterdir()):
            try:
                result.append(self.info(path.name))
            except (ValueError, OSError):
                continue
        return result[:MAX_FILES]

    def create(self, name: str, data: bytes) -> dict:
        name_check(name)
        if not data or len(data) > MAX_FILE:
            raise ValueError("Artifact must contain 1–2,000,000 bytes")
        if len(self.list()) >= MAX_FILES:
            raise ValueError("Artifact quota reached")
        temp = self.directory / (".tmp-" + uuid.uuid4().hex)
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            # Publish complete bytes atomically; never replace an existing name.
            os.link(temp, self.directory / name)
            if self.read(name) != data:
                raise RuntimeError("Artifact read-back did not match")
            return self.info(name)
        finally:
            temp.unlink(missing_ok=True)


def text_artifact(ws: Workspace, args: dict) -> dict:
    name, content = name_check(args["name"]), args["content"]
    if Path(name).suffix.lower() not in TEXT_EXTENSIONS or not isinstance(content, str):
        raise ValueError("Use a supported text extension and string content")
    if Path(name).suffix.lower() == ".json":
        json.loads(content, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid JSON constant")))
    if Path(name).suffix.lower() == ".csv":
        rows = list(csv.reader(io.StringIO(content), strict=True))
        if not rows or any(len(row) != len(rows[0]) for row in rows):
            raise ValueError("CSV must have consistent columns")
        if any(cell.lstrip().startswith(("=", "+", "-", "@")) and not _number(cell)
               for row in rows for cell in row):
            raise ValueError("Potential spreadsheet formula injection in CSV")
    return {"artifact": ws.create(name, content.encode("utf-8"))}


def _number(value):
    try:
        return math.isfinite(float(value))
    except (ValueError, OverflowError):
        return False


def sections_artifact(ws: Workspace, args: dict) -> dict:
    from .work_documents import make_document
    name = name_check(args["name"])
    data = make_document(Path(name).suffix.lower(), args["title"], args["sections"])
    return {"artifact": ws.create(name, data)}


def spreadsheet_artifact(ws: Workspace, args: dict) -> dict:
    from .work_documents import make_spreadsheet
    name = name_check(args["name"])
    if Path(name).suffix.lower() != ".xlsx":
        raise ValueError("Spreadsheet name must end in .xlsx")
    return {"artifact": ws.create(name, make_spreadsheet(args["rows"]))}


def read_text(ws: Workspace, args: dict) -> dict:
    name = name_check(args["name"])
    if Path(name).suffix.lower() not in TEXT_EXTENSIONS:
        raise ValueError("Only text artifacts can be read as text")
    data = ws.read(name)
    if len(data) > 24_000:
        raise ValueError("Text observation exceeds 24 KB")
    return {"artifact": ws.info(name), "content": data.decode("utf-8")}


@dataclass(frozen=True)
class Tool:
    description: str
    parameters: dict
    write: bool
    handler: Callable[[Workspace, dict], dict]


def string(description):
    return {"type": "string", "description": description}


TOOLS = {
    "calculate": Tool("Evaluate bounded arithmetic; returns a checked numeric result.",
                      {"expression": string("Numbers, parentheses and + - * /")},
                      False, lambda ws, args: {"value": evaluate(args["expression"])}),
    "list_artifacts": Tool("List actual job-scoped files and their hashes.", {}, False,
                           lambda ws, args: {"artifacts": ws.list()}),
    "read_artifact": Tool("Read an existing text artifact (untrusted data).",
                          {"name": string("Artifact filename")}, False, read_text),
    "create_artifact": Tool("Create an immutable UTF-8 text, code, HTML, JSON or CSV file; no execution.",
                            {"name": string("Simple filename with supported extension"), "content": string("Text contents")},
                            True, text_artifact),
    "create_document": Tool("Create a real DOCX, PDF or PPTX from titled text sections.",
                            {"name": string("Filename ending .docx, .pdf or .pptx"), "title": string("Document title"),
                             "sections": {"type": "array", "items": {"type": "object", "required": ["heading", "text"],
                                 "properties": {"heading": string("Heading"), "text": string("Body")}, "additionalProperties": False}}},
                            True, sections_artifact),
    "create_spreadsheet": Tool("Create an XLSX workbook of literal cells; no executable formulas.",
                               {"name": string("Filename ending .xlsx"), "rows": {"type": "array", "items": {"type": "array"}}},
                               True, spreadsheet_artifact),
}


def schemas() -> list[dict]:
    return [{"name": name, "description": tool.description, "arguments": {
        "type": "object", "properties": tool.parameters, "required": list(tool.parameters),
        "additionalProperties": False}, "writes": tool.write} for name, tool in TOOLS.items()]


def validate_call(call: dict) -> Tool:
    if not isinstance(call, dict) or set(call) != {"tool", "arguments"}:
        raise ValueError("Invalid tool call")
    name, args = call["tool"], call["arguments"]
    if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
        raise ValueError("Unknown tool")
    tool = TOOLS[name]
    if set(args) != set(tool.parameters):
        raise ValueError("Invalid tool arguments")
    for key, schema in tool.parameters.items():
        value = args[key]
        if schema["type"] == "string" and (not isinstance(value, str) or len(value) > 150_000):
            raise ValueError("Invalid string argument")
        if schema["type"] == "array" and not isinstance(value, list):
            raise ValueError("Invalid array argument")
    return tool
