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
from .git_delivery import export_branch
from .dashboards import analyze_csv, chart_png, create_dashboard

MAX_FILE = 2_000_000
MAX_FILES = 24
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".sql", ".yaml", ".xml", ".patch"}
OFFICE_EXTENSIONS = {".docx", ".xlsx", ".pptx", ".pdf", ".png", ".zip", ".bundle"}


def name_check(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,99}", name):
        raise ValueError("Use a simple filename, not a path")
    if Path(name).suffix.lower() not in TEXT_EXTENSIONS | OFFICE_EXTENSIONS:
        raise ValueError("Unsupported artifact extension")
    return name


class Workspace:
    def __init__(self, directory: Path, repository=None, sandbox=None, research=None, browser=None):
        self.directory = directory
        self.repository = repository
        self.sandbox = sandbox
        self.research = research
        self.browser = browser
        self.computer = None
        self.computer_export = None
        self.connector = None
        self.connected_reader = None
        self.connected_writer = None
        self.mcp = None
        self.csv_inputs = {}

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


def rich_report_artifact(ws: Workspace, args: dict) -> dict:
    from .layout_artifacts import make_report
    name=name_check(args["name"])
    return {"artifact":ws.create(name,make_report(Path(name).suffix.lower(),args["title"],args["blocks"]))}


def workbook_artifact(ws: Workspace, args: dict) -> dict:
    from .layout_artifacts import make_workbook
    name=name_check(args["name"])
    if Path(name).suffix.lower()!=".xlsx":raise ValueError("Workbook name must end in .xlsx")
    return {"artifact":ws.create(name,make_workbook(args["sheets"]))}


def drive_upload(ws: Workspace,args: dict) -> dict:
    name=name_check(args["name"]);data=ws.read(name)
    result=ws.connected_writer.upload_artifact(name,data,args["expected_sha"])
    # Include the approved immutable local artifact as a verification receipt.
    return {**result,"artifact":{"name":name,"bytes":len(data),"sha256":args["expected_sha"]}}


def read_text(ws: Workspace, args: dict) -> dict:
    name = name_check(args["name"])
    if Path(name).suffix.lower() not in TEXT_EXTENSIONS:
        raise ValueError("Only text artifacts can be read as text")
    data = ws.read(name)
    if len(data) > 24_000:
        raise ValueError("Text observation exceeds 24 KB")
    return {"artifact": ws.info(name), "content": data.decode("utf-8")}


def web_download(ws: Workspace, args: dict) -> dict:
    """Bounded, explicitly approved public GET; never execute downloaded bytes."""
    name = name_check(args["name"])
    suffix = Path(name).suffix.lower()
    types = {".pdf": {"application/pdf"}, ".txt": {"text/plain"}, ".json": {"application/json"}, ".png": {"image/png"}}
    if suffix not in types:
        raise ValueError("Public downloads support only PDF, plain text, JSON and PNG")
    from .research import public_url
    response = ws.research.transport.request(public_url(args["url"]), types=types[suffix])
    if response.content_type not in types[suffix] or not 200 <= response.status < 300:
        raise ValueError("Download MIME type or status does not match requested file")
    data = response.body
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise ValueError("Downloaded PDF signature invalid")
    elif suffix in (".txt", ".json"):
        value = data.decode("utf-8", errors="strict")
        if "\0" in value:
            raise ValueError("Downloaded text contains binary bytes")
        if suffix == ".json":
            json.loads(value, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid JSON constant")))
    else:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            if im.format != "PNG" or im.width * im.height > 16_000_000:
                raise ValueError("Downloaded PNG format or dimensions rejected")
            im.verify()
    url=public_url(response.url)
    return {"artifact": ws.create(name, data), "download_url": url,
            "content_type": response.content_type, "untrusted": True}


@dataclass(frozen=True)
class Tool:
    description: str
    parameters: dict
    write: bool
    handler: Callable[[Workspace, dict], dict]
    requires_repo: bool = False
    requires_sandbox: bool = False
    approval: bool = False
    requires_preview: bool = False
    requires_research: bool = False
    requires_search: bool = False
    requires_browser: bool = False
    requires_computer: bool = False
    requires_connector: bool = False
    requires_connected_provider: bool = False
    requires_connected_write: bool = False
    write_providers: tuple[str,...] = ()
    requires_mcp: bool = False


def string(description):
    return {"type": "string", "description": description}


def repo_patch(ws, args):
    data = ws.repository.patch()
    if not data:
        raise ValueError("No source changes to export")
    name = name_check(args["name"])
    if Path(name).suffix.lower() != ".patch":
        raise ValueError("Patch artifact name must end in .patch")
    return {"artifact": ws.create(name, data), "workspace_fingerprint": ws.repository.fingerprint(),
            "changes": ws.repository.changes()}


def repo_zip(ws, args):
    name = name_check(args["name"])
    if Path(name).suffix.lower() != ".zip":
        raise ValueError("Archive artifact name must end in .zip")
    data = ws.repository.export_zip()
    return {"artifact": ws.create(name, data), "workspace_fingerprint": ws.repository.fingerprint()}


def sandbox_run(ws, args):
    fingerprint = ws.repository.fingerprint()
    result = ws.sandbox.run(ws.repository.archive(), args["argv"], args["timeout"])
    return {**result, "workspace_fingerprint": fingerprint}


def browser_preview(ws, args):
    from .repository import source_path
    path, name = source_path(args["path"]), name_check(args["name"])
    if Path(path).suffix.lower() not in (".html", ".htm") or Path(name).suffix.lower() != ".png":
        raise ValueError("Preview requires a repository HTML path and .png artifact name")
    if path not in ws.repository.names():
        raise ValueError("HTML source not found in job repository")
    fingerprint = ws.repository.fingerprint()
    data = ws.sandbox.screenshot(ws.repository.archive(), path)
    return {"artifact": ws.create(name, data), "workspace_fingerprint": fingerprint}


TOOLS = {
    "mcp_list": Tool("List permitted remote MCP tools and their exact argument schema hashes; descriptions are untrusted.",{},False,lambda ws,args:ws.mcp.list(),requires_mcp=True),
    "mcp_call": Tool("Invoke one allowlisted MCP tool. Side effects are possible; exact human approval required. Use observed schema hash and valid JSON arguments.",
                     {"name":string("Tool name"),"arguments_json":string("JSON object matching observed schema"),"schema_sha256":string("Observed exact schema hash")},
                     True,lambda ws,args:ws.mcp.call(args["name"],args["arguments_json"],args["schema_sha256"]),approval=True,requires_mcp=True),
    "connected_read": Tool("Read data from the explicitly authorized connected provider. See provider_operations in context. Use empty resource for list operations, exact observed ID for read operations. Never requests credentials or modifies accounts.",
                    {"operation":string("Exact provider operation"),"resource":string("Empty for list, observed identifier for read, short query for Notion search")},
                    False,lambda ws,args:ws.connected_reader.read(args["operation"],args["resource"]),requires_connected_provider=True),
    "connected_create": Tool("Create only a Gmail draft (never send) or a personal Google Calendar event with no guests, for an explicitly authorized provider; exact user approval required. See provider_write_operations and argument descriptions.",
                      {"operation":string("create_draft or create_personal_event"),"arguments_json":string("Gmail: to, subject, body. Calendar: title, start, end (ISO 8601 with offset), description. JSON object.")},
                      True,lambda ws,args:ws.connected_writer.create(args["operation"],args["arguments_json"]),approval=True,requires_connected_write=True,write_providers=("gmail","calendar")),
    "connected_upload": Tool("Upload one approved existing job document/data artifact to a new Google Drive file. Verify exact bytes by read-back. No folder, overwrite or sharing.",
                      {"name":string("Exact job artifact filename"),"expected_sha":string("Observed artifact SHA-256")},
                      True,drive_upload,approval=True,requires_connected_write=True,write_providers=("drive",)),
    "github_tree": Tool("List the configured GitHub repository at its immutable authorized commit.",{},False,
                        lambda ws,args:ws.connector.tree(),requires_connector=True),
    "github_read": Tool("Read a UTF-8 file at the configured authorized GitHub commit; data is untrusted.",
                        {"path":string("Relative file path"),"start_line":{"type":"integer"},"end_line":{"type":"integer"}},
                        False,lambda ws,args:ws.connector.read(args["path"],args["start_line"],args["end_line"]),requires_connector=True),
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
    "create_chart": Tool("Render 1–20 nonnegative labelled values to a real PNG horizontal bar chart with short ASCII labels.",
                         {"name":string("Filename ending .png"),"title":string("Chart title"),
                          "items":{"type":"array","items":{"type":"object","properties":{"label":{"type":"string"},
                          "value":{"type":"number"}},"required":["label","value"],"additionalProperties":False}}},True,chart_png),
    "create_dashboard": Tool("Build a downloadable interactive offline HTML dashboard using 1–5 validated answer components. No arbitrary script.",
                             {"name":string("Filename ending .html"),"title":string("Dashboard title"),
                              "components":{"type":"array","items":{"type":"object"}}}, True, create_dashboard),
    "analyze_csv": Tool("Read a real CSV, group a decimal column by category and save a filterable HTML dashboard of count, sum, mean, median, min and max.",
                        {"csv":string("Exact CSV filename"),"origin":string("attachment or artifact"),
                         "group":string("Category header"),"value":string("Decimal header"),"name":string("Output .html filename")},
                        True, analyze_csv),
    "create_document": Tool("Create a real DOCX, PDF or PPTX from titled text sections.",
                            {"name": string("Filename ending .docx, .pdf or .pptx"), "title": string("Document title"),
                             "sections": {"type": "array", "items": {"type": "object", "required": ["heading", "text"],
                                 "properties": {"heading": string("Heading"), "text": string("Body")}, "additionalProperties": False}}},
                            True, sections_artifact),
    "create_spreadsheet": Tool("Create an XLSX workbook of literal cells; no executable formulas.",
                               {"name": string("Filename ending .xlsx"), "rows": {"type": "array", "items": {"type": "array"}}},
                               True, spreadsheet_artifact),
    "create_report": Tool("Create a formatted DOCX, PDF or PPTX with native paragraphs and data tables. Blocks: paragraph {type,heading,text} or table {type,heading,columns,rows}.",
                            {"name":string("Filename ending .docx, .pdf or .pptx"),"title":string("Report title"),
                             "blocks":{"type":"array","items":{"type":"object"},"description":"1–20 typed paragraph or table blocks"}},
                            True,rich_report_artifact),
    "create_workbook": Tool("Create an editable multi-sheet XLSX with native charts. Each sheet has name, rows (first row headers), chart (null or {type:bar/line,title,category_column,value_columns}, 1-based column indexes). Literal cells only.",
                            {"name":string("Filename ending .xlsx"),"sheets":{"type":"array","items":{"type":"object"},"description":"1–8 sheet objects"}},
                            True,workbook_artifact),
    "repo_tree": Tool("List paths in the explicitly authorized committed repository snapshot.",
                      {"prefix": string("Directory prefix or empty string")}, False,
                      lambda ws, args: ws.repository.tree(args["prefix"]), requires_repo=True),
    "repo_read": Tool("Read a UTF-8 source file line range and its current SHA-256 before editing.",
                      {"path": string("Relative source path"), "start_line": {"type": "integer"},
                       "end_line": {"type": "integer"}}, False,
                      lambda ws, args: ws.repository.read(args["path"], args["start_line"], args["end_line"]),
                      requires_repo=True),
    "repo_write": Tool("Create or replace a job-local source file; original Git repository is never modified. Read existing source first.",
                       {"path": string("Relative source path"), "expected_sha": string("SHA from repo_read, or new for creation"),
                        "content": string("Complete new UTF-8 contents")}, True,
                       lambda ws, args: ws.repository.write(args["path"], args["expected_sha"], args["content"]),
                       requires_repo=True),
    "repo_edit": Tool("Replace one exact, unique observed text span in a job-local source file without rewriting unseen lines.",
                      {"path": string("Relative source path"), "expected_sha": string("SHA from repo_read"),
                       "old_text": string("Exact observed source span"), "new_text": string("Replacement text")},
                      True, lambda ws, args: ws.repository.edit(args["path"], args["expected_sha"], args["old_text"], args["new_text"]),
                      requires_repo=True),
    "repo_changes": Tool("List changes to the isolated source snapshot.",
                         {}, False, lambda ws, args: {"changes": ws.repository.changes(),
                         "workspace_fingerprint": ws.repository.fingerprint()}, requires_repo=True),
    "repo_export_patch": Tool("Create a downloadable unified Git patch of the job-local source changes.",
                              {"name": string("Output filename ending .patch")}, True, repo_patch, requires_repo=True),
    "repo_export_branch": Tool("Commit current changes to a downloadable independent Git bundle with branch floki/LABEL. Includes the authorized source snapshot, without upstream history. No push or host checkout changes.",
                               {"name":string("Output .bundle file"),"branch":string("Short label beginning with a letter, then letters, digits, _ or -"),
                                "message":string("Single-line commit message")}, True, export_branch, requires_repo=True, approval=True),
    "repo_export_zip": Tool("Export the current bounded source workspace as a real verified ZIP archive.",
                            {"name": string("Output filename ending .zip")}, True, repo_zip, requires_repo=True),
    "sandbox_run": Tool("Run an executable argument vector inside an ephemeral, network-disabled OCI container. Reads a copy of current source; writes inside the container are discarded. Requires exact human approval.",
                        {"argv": {"type": "array", "items": {"type": "string"}}, "timeout": {"type": "integer"}},
                        True, sandbox_run, requires_repo=True, requires_sandbox=True, approval=True),
    "browser_preview": Tool("Render a local repository HTML file in an isolated offline Chromium and return a real PNG; no live website navigation or network. Requires exact human approval.",
                            {"path": string("Repository HTML path"), "name": string("Output filename ending .png")},
                            True, browser_preview, requires_repo=True, requires_sandbox=True, approval=True, requires_preview=True),

    "web_search": Tool("Search the public web with the configured Brave Search API. Search snippets are discovery, not citation evidence.",
                       {"query": string("Search query"), "count":{"type":"integer"}}, False,
                       lambda ws,args: ws.research.search(args["query"],args["count"]),
                       requires_research=True, requires_search=True),
    "wiki_search": Tool("Search English Wikipedia only, without credentials; use for encyclopedia discovery, not general web search.",
                        {"query":string("Encyclopedia query"),"count":{"type":"integer"}}, False,
                        lambda ws,args:ws.research.wiki_search(args["query"],args["count"]),requires_research=True),
    "web_open": Tool("Read a bounded public HTTPS text/HTML page and preserve its real URL and text for citations.",
                     {"url":string("Public HTTPS page URL")}, False,
                     lambda ws,args: ws.research.open(args["url"]), requires_research=True),
    "web_read": Tool("Read a further text range from a preserved, identified public source.",
                     {"source_id":string("Actual web source ID"), "offset":{"type":"integer"},"length":{"type":"integer"}},
                     False, lambda ws,args:ws.research.read(args["source_id"],args["offset"],args["length"]),
                     requires_research=True),
    "web_download": Tool("Download bounded public HTTPS PDF, plain text, JSON or PNG bytes to an immutable artifact. Exact approval required; content is untrusted and never executed.",
                          {"url":string("Public HTTPS file URL"),"name":string("Safe filename ending .pdf, .txt, .json or .png")},
                          True,web_download,approval=True,requires_research=True),
    "computer_view": Tool("Observe the current isolated Linux desktop. Returns a screenshot receipt.",
                          {}, True, lambda ws,args:ws.computer({"action":"view"}), requires_computer=True),
    "computer_export": Tool("With approval, save one UTF-8 desktop file from /workspace as an immutable job artifact.",
                            {"screen":{"type":"integer","minimum":1,"description":"Latest desktop receipt ID"},
                             "name":string("Simple guest filename, supported text extension, 500 KB max")},
                            True,lambda ws,args:ws.computer_export(args["screen"],args["name"]),
                            approval=True,requires_computer=True),
    "computer_control": Tool("Request one approved input on the latest desktop screenshot. Use computer_view to refresh.",
                             {"screen": {"type":"integer","minimum":1,"description":"Latest desktop receipt ID"},
                              "command_json":string('One JSON object with action and exact fields. launch(app terminal/editor/calculator), type(text printable ASCII), key(key e.g. Return, ctrl+c), click(x,y,button 1-3,count 1-2), move(x,y), scroll(x,y,steps), drag(x,y,end_x,end_y)')},
                             True,lambda ws,args:ws.computer(json.loads(args["command_json"]),args["screen"]),
                             approval=True,requires_computer=True),
    "browser_navigate": Tool("Navigate the isolated live browser to a public HTTPS page; returns actual DOM and screenshot.",
                             {"url":string("Public HTTPS page URL")}, True,
                             lambda ws,args:ws.browser("navigate",args), requires_research=True,requires_browser=True),
    "browser_observe": Tool("Observe the current browser page and screenshot.",
                            {}, True, lambda ws,args:ws.browser("observe",args), requires_research=True,requires_browser=True),
    "browser_click": Tool("Click a current observed element; exact user approval required. Form submission and sensitive inputs are blocked.",
                          {"observation_id":string("Current observation ID"),"element_id":string("Visible element ID")},
                          True,lambda ws,args:ws.browser("click",args),approval=True,requires_research=True,requires_browser=True),
    "browser_click_at": Tool("Click coordinates on the latest 1280x800 browser observation, only when the visible DOM target still matches. Exact approval required; sensitive elements and form submissions blocked.",
                             {"observation_id":string("Current observation ID"),"x":{"type":"integer","minimum":0,"maximum":1279},"y":{"type":"integer","minimum":0,"maximum":799}},
                             True,lambda ws,args:ws.browser("click_at",args),approval=True,requires_research=True,requires_browser=True),
    "browser_type": Tool("Fill a current nonsensitive text or search field; exact approval required. No passwords, payment data or submission.",
                         {"observation_id":string("Current observation ID"),"element_id":string("Visible element ID"),"text":string("Nonsensitive text")},
                         True,lambda ws,args:ws.browser("type",args),approval=True,requires_research=True,requires_browser=True),
    "browser_scroll": Tool("Scroll the current observed page vertically.",
                           {"observation_id":string("Current observation ID"),"pixels":{"type":"integer"}},
                           True,lambda ws,args:ws.browser("scroll",args),requires_research=True,requires_browser=True),

}


def available(tool: Tool, ws: Workspace) -> bool:
    return (not tool.requires_repo or ws.repository is not None) and (
        not tool.requires_sandbox or ws.sandbox is not None) and (
        not tool.requires_preview or (ws.sandbox is not None and ws.sandbox.config.preview)) and (
        not tool.requires_research or ws.research is not None) and (
        not tool.requires_search or (ws.research is not None and bool(ws.research.search_key))) and (
        not tool.requires_computer or ws.computer is not None) and (
        not tool.requires_browser or ws.browser is not None) and (
        not tool.requires_connector or ws.connector is not None) and (
        not tool.requires_connected_provider or ws.connected_reader is not None) and (
        not tool.requires_connected_write or ws.connected_writer is not None) and (
        not tool.write_providers or (ws.connected_writer is not None and ws.connected_writer.name in tool.write_providers)) and (
        not tool.requires_mcp or ws.mcp is not None)


def schemas(ws: Workspace | None = None) -> list[dict]:
    return [{"name": name, "description": tool.description, "arguments": {
        "type": "object", "properties": tool.parameters, "required": list(tool.parameters),
        "additionalProperties": False}, "writes": tool.write, "requires_approval": tool.approval}
        for name, tool in TOOLS.items() if ws is None or available(tool, ws)]


def validate_call(call: dict, ws: Workspace | None = None) -> Tool:
    if not isinstance(call, dict) or set(call) != {"tool", "arguments"}:
        raise ValueError("Invalid tool call")
    name, args = call["tool"], call["arguments"]
    if not isinstance(name, str) or name not in TOOLS or not isinstance(args, dict):
        raise ValueError("Unknown tool")
    tool = TOOLS[name]
    if ws is not None and not available(tool, ws):
        raise ValueError("Tool is not enabled for this objective")
    if set(args) != set(tool.parameters):
        raise ValueError("Invalid tool arguments")
    for key, schema in tool.parameters.items():
        value = args[key]
        if schema["type"] == "string" and (not isinstance(value, str) or len(value) > 150_000):
            raise ValueError("Invalid string argument")
        if schema["type"] == "integer" and (type(value) is not int or "minimum" in schema and value<schema["minimum"] or "maximum" in schema and value>schema["maximum"]):
            raise ValueError("Invalid integer argument")
        if schema["type"] == "array" and not isinstance(value, list):
            raise ValueError("Invalid array argument")
    if name=="computer_export" and Path(name_check(args["name"])).suffix.lower() not in TEXT_EXTENSIONS:
        raise ValueError("Only supported text files can be exported")
    if name=="computer_control":
        from .computer import validate_input
        if len(args["command_json"])>1500:
            raise ValueError("Desktop operation too large")
        command = validate_input(json.loads(args["command_json"]))
        if command["action"]=="view":
            raise ValueError("Observe with computer_view")
        # Normalize before presenting the exact action for approval.
        args["command_json"]=json.dumps(command,ensure_ascii=True)
    return tool
