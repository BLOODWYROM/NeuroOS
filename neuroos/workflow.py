"""Public task checkpoints and research deliverables, derived from the job journal."""
from __future__ import annotations

from urllib.parse import urlsplit


class Feedback(ValueError):
    """Only constant recovery instructions suitable for the next model turn."""


class InvalidVisualResponse(Feedback):
    """Invalid or truncated visual action, with no user content in the message."""


PLAN_GUIDE = (
    'For multi-step tool work include a plan on tools and answer decisions. '
    'Example: "plan":[{"task":"Read data","after":[],"evidence":[]},'
    '{"task":"Build chart","after":[1],"evidence":[]}]. '
    'Use 1–10 concise public action labels, never private reasoning. '
    'Number dependencies from 1 in earlier steps. Update the plan as needed. '
    'Mark progress only with actual successful receipt IDs in each evidence list. '
    'Finish with evidence for every step or return blocked.'
)
RESEARCH_GUIDE = (
    'Open and cite at least two different texts on different public hosts. '
    'Check source expertise, dates and limitations and seek contrary evidence. '
    'In addition to citations, include "review":{"comparison":"Agreements and conflicts",'
    '"limitations":"Uncertainty and gaps","sources":[{"source_id":"s_...",'
    '"assessment":"Specific credibility and recency assessment"}]} on the answer. '
    'Assess every cited source once. Return blocked if the standard cannot be met.'
)


def check_plan(plan, valid, final=False):
    if not isinstance(plan, list) or not 1 <= len(plan) <= 10:
        raise Feedback("Provide a list of 1–10 plan steps.")
    for i, step in enumerate(plan, 1):
        if not isinstance(step, dict) or set(step) != {"task", "after", "evidence"}:
            raise Feedback("Each plan step needs only task, after and evidence.")
        task, after, ids = step["task"], step["after"], step["evidence"]
        if not isinstance(task, str) or not 1 <= len(task.strip()) <= 100 or not task.isprintable():
            raise Feedback("Use a short single-line task label.")
        if (not isinstance(after, list) or len(after) >= i or
                any(type(n) is not int or not 1 <= n < i for n in after) or len(set(after)) != len(after)):
            raise Feedback("Dependencies must refer to earlier steps numbered from 1.")
        if (not isinstance(ids, list) or len(ids) > 12 or
                any(type(n) is not int or n not in valid for n in ids) or len(ids) != len(set(ids))):
            raise Feedback("Use only unique currently valid receipt IDs in the plan.")
        if ids and any(not plan[n-1]["evidence"] or max(plan[n-1]["evidence"]) >= min(ids) for n in after):
            raise Feedback("Each dependency needs successful evidence before the dependent step.")
        if final and not ids:
            raise Feedback("Complete remaining steps and update plan evidence, revise the plan, or return blocked.")
    return plan


def check_review(review, sources):
    hosts = {urlsplit(s["url"]).hostname.removeprefix("www.") for s in sources}
    if len(hosts) < 2 or len({s["sha256"] for s in sources}) < 2:
        raise Feedback("Cite different observed texts from at least two different hosts.")
    if not isinstance(review, dict) or set(review) != {"comparison", "limitations", "sources"}:
        raise Feedback("Provide review with comparison, limitations and source assessments.")
    for field in ("comparison", "limitations"):
        if not isinstance(review[field], str) or not 1 <= len(review[field].strip()) <= 2000:
            raise Feedback("Include a concise comparison and limitations in the review.")
    rows = review["sources"]
    expected = {s["id"] for s in sources}
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise Feedback("Provide one credibility assessment for each cited source ID.")
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"source_id", "assessment"}
                or not isinstance(row["source_id"], str) or row["source_id"] not in expected
                or not isinstance(row["assessment"], str) or not 1 <= len(row["assessment"].strip()) <= 500):
            raise Feedback("Use each cited source_id once with a short assessment.")
        expected.remove(row["source_id"])
    return review


def research_report(job):
    """Only export an accepted result. Never render source-provided markup."""
    event = next((e for e in reversed(job["events"]) if e["kind"] == "citations"), None)
    if job["status"] != "delivered" or not event:
        raise ValueError("No delivered research report")
    review = event.get("review")
    sections = [job["goal"], job["output"]]
    if review:
        sections.extend(["Comparison", review["comparison"], "Limitations", review["limitations"]])
    assessments = {s["source_id"]: s["assessment"] for s in review["sources"]} if review else {}
    sections.append("Sources • Quotes checked against captured text. Claims and assessments require review.")
    for i, src in enumerate(event["sources"], 1):
        sections.append("\n".join(filter(None, [
            f'[{i}] {src["title"]}', src["url"], src["claim"], f'“{src["quote"]}”',
            assessments.get(src["id"]), f'Retrieved {src["retrieved_at"]} • {src["method"]}',
            f'Text SHA-256 {src["sha256"]}',
        ])))
    return ("\n\n".join(sections) + "\n").encode("utf-8")


def compact_thread(turns, goal):
    """Bounded extractive context. Keep the original request and recent exchanges."""
    import re

    if len(turns) <= 6 and sum(len(t["goal"]) + len(t["output"]) for t in turns) <= 14000:
        return turns
    terms = set(re.findall(r"\w{3,}", goal.casefold())) - {"the", "for", "and", "from", "with", "this", "that"}

    def score(idx):
        turn = turns[idx]
        text = (turn["goal"] + " " + turn["output"]).casefold()
        return (sum(word in text for word in terms), idx)

    recent = max(0, len(turns)-3)
    ranked = sorted(range(1, recent), key=score, reverse=True)
    selected = sorted({0, *ranked[:5], *range(recent, len(turns))})
    result = []
    for idx in selected:
        t = turns[idx]
        prompt, answer = t["goal"], t["output"]
        older = idx < recent
        length = 720 if older else 2500
        lower = answer.lower()
        focus = min((lower.find(w) for w in terms if w in lower), default=0)
        offset = max(0, min(focus - 120, len(answer) - length))
        result.append({**t, "goal": prompt[:550 if older else 1000],
                       "output": answer[offset:offset+length], "excerpt": True, "turn": idx+1})
    return result


# These types are produced by handlers that generate and check real bytes.
OUTPUTS = {
    "docx": ("create_document", "create_report"),
    "pptx": ("create_document", "create_report"),
    "pdf": ("create_document", "create_report"),
    "xlsx": ("create_workbook", "create_spreadsheet"),
    "csv": ("create_artifact","computer_export"),
    "png": ("create_chart", "browser_preview"),
    "dashboard": ("create_dashboard", "analyze_csv"),
    "zip": ("repo_export_zip",),
    "bundle": ("repo_export_branch",),
    "patch": ("repo_export_patch",),
}


def select_outputs(goal, selection):
    """Conservative English hints. These never authorize any additional tools."""
    import re

    if selection is None or selection=="none":
        return []
    if selection!="auto":
        if not isinstance(selection, str) or selection not in OUTPUTS:
            raise ValueError("Unknown output format")
        return [selection]
    prompt = goal.strip().casefold()
    if not re.match(r"^(?:please )?(?:create|make|build|produce|generate|export|deliver|save|prepare|give me)\b",prompt):
        return []
    # Avoid interpreting conversions, explanations and alternative formats as
    # requests to create every mentioned input.
    if re.search(r"\b(?:or|from|without|using|instead|how to|about|don.t|not)\b",prompt):
        prompt = re.split(r"\b(?:from|using|about)\b",prompt,1)[0]
        if re.search(r"\b(?:or|without|instead|how to|don.t|not)\b",prompt):
            return []
    aliases = {"docx":"word document","xlsx":"excel workbook","pptx":"powerpoint","dashboard":"interactive dashboard"}
    selected = []
    for key in OUTPUTS:
        terms = [key] if key!="dashboard" else []
        if key in aliases:
            terms.append(aliases[key])
        if re.search(r"\b(?:"+"|".join(terms)+r")\b",prompt):
            selected.append(key)
    return selected


def check_outputs(required, receipts, ids):
    for suffix in required:
        extension = ".html" if suffix=="dashboard" else "."+suffix
        if not any(r["seq"] in ids and r["ok"] and r["tool"] in OUTPUTS[suffix] and
                   r["result"].get("artifact",{}).get("name","").lower().endswith(extension)
                   for r in receipts):
            raise Feedback("Missing verified "+suffix+" output. Use "+" or ".join(OUTPUTS[suffix])+
                           " and reference its valid receipt, or return blocked.")


def short_chat(goal):
    import re

    prompt = goal.strip().casefold()
    if len(prompt) <= 300 and re.match(
            r"^(?:what (?:is|are|does)|why (?:is|are|does|do)|how (?:does|do|can|is|are)|"
            r"explain|define|who (?:was|is)|tell me about)\s", prompt):
        # Leave actions, arithmetic, current information and deliverables to the planner.
        if not re.search(
                r"[\d+*/=;\n]|https?:|\b(?:today|now|latest|current\w*|recent\w*|weather|price|"
                r"news|live|time|search|research|cite|sources?|look up|check|browse|open|run|"
                r"calculate|plus|minus|times|divided|make|build|generate|export|create|send|"
                r"download|upload|write|save|edit|attach\w*|my|this|files?|reports?|charts?|"
                r"spreadsheet|dashboard|pdf|docx|xlsx|pptx|csv|zip)\b", prompt):
            return True
    return bool(re.fullmatch(r"(?:hi|hello|hey|thanks|thank you|good (?:morning|afternoon|evening)|how are you)"
                             r"(?: floki)?[.!? ]*", goal.casefold().strip()))


def simple_calculation(goal):
    """Recognize only a standalone arithmetic request, never a mixed objective."""
    import re
    match = re.fullmatch(
        r"(?:(?:calculate|compute|what is|what's)\s+)?([0-9.()+*/ \-]{3,80})\??",
        goal.strip(), flags=re.IGNORECASE)
    if not match:
        return None
    expr = match[1].strip()
    if not re.search(r"\d\s*[-+*/]", expr) or re.search(r"\*\*|//", expr):
        return None
    if re.fullmatch(r"\d+[-/]\d+[-/]\d+", expr):
        return None
    return expr
