"""Public website-name discovery, never arbitrary model-generated URLs."""
from __future__ import annotations
from dataclasses import dataclass
import http.client
import json
import re
from urllib.parse import quote_plus, urlencode, urlsplit
import unicodedata

USER_AGENT = "NeuroOS/1.5 (https://github.com/BLOODWYROM/NeuroOS; public website name resolver)"
DIRECTORY_HOST = "www.wikidata.org"
MAX_RESPONSE = 524288


@dataclass(frozen=True)
class SiteResolution:
    url: str
    source: str
    label: str


def _key(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC",text).casefold() if c.isalnum())


def _directory_request(params: dict) -> dict:
    # A fixed public endpoint; the requested site name is the only user data.
    # Never fetch candidate destinations, follow redirects, or contact a model's URL.
    conn = http.client.HTTPSConnection(DIRECTORY_HOST, timeout=4)
    try:
        path = "/w/api.php?" + urlencode({**params,"format":"json"})
        conn.request("GET",path,headers={"User-Agent":USER_AGENT,"Accept":"application/json"})
        response = conn.getresponse()
        if response.status != 200:
            return {}
        body = response.read(MAX_RESPONSE+1)
        if len(body)>MAX_RESPONSE:
            return {}
        value=json.loads(body)
        return value if isinstance(value,dict) else {}
    finally:
        conn.close()


def _official_url(entity: dict, validate_url) -> str | None:
    claims=entity.get("claims",{}).get("P856",[])
    if not isinstance(claims,list):
        return None
    # Prefer preferred-rank statements when present; skip deprecated data.
    active=[c for c in claims if isinstance(c,dict) and c.get("rank") in ("normal","preferred")]
    preferred=[c for c in active if c.get("rank")=="preferred"]
    values={}
    for claim in preferred or active:
        value=claim.get("mainsnak",{}).get("datavalue",{}).get("value")
        if not isinstance(value,str) or not value.startswith("https://"):
            continue
        try:
            url=validate_url(value)
            if not url:
                continue
            parts=urlsplit(url)
            # Do not auto-navigate to directory-provided query/fragment links.
            if parts.query or parts.fragment:
                continue
            key=(parts.hostname.removeprefix("www."),parts.path.rstrip("/"))
            values.setdefault(key,url)
        except (ValueError,TypeError,AttributeError):
            continue
    return next(iter(values.values())) if len(values)==1 else None


def resolve_site(name: str, validate_url, cancelled=lambda:False, request=None) -> SiteResolution:
    """Find a uniquely matching directory-listed website, otherwise open search.

    Publicly edited directory information is not proof of authenticity. Only an
    exact label or alias and a single eligible official-site claim qualify.
    """
    name=name.strip()
    fallback=SiteResolution("https://www.google.com/search?q="+quote_plus(name+" official website"),"search",name)
    if not name or cancelled():
        return fallback
    request=request or _directory_request
    try:
        found=request({"action":"wbsearchentities","search":name,"language":"en","uselang":"en","type":"item","limit":8})
        candidates={}
        for item in found.get("search",[]):
            if not isinstance(item,dict):
                continue
            qid=item.get("id","")
            label=item.get("label","")
            match=item.get("match",{})
            # Accept exact names/aliases, not a merely related search result.
            aliases=item.get("aliases",[])
            if not isinstance(aliases,list):
                aliases=[]
            names=[label,*aliases]
            if isinstance(match,dict) and match.get("type") in {"label","alias"}:
                names.append(match.get("text",""))
            if isinstance(qid,str) and re.fullmatch(r"Q[1-9][0-9]{0,15}",qid) and any(
                 isinstance(n,str) and _key(n)==_key(name) for n in names):
                candidates[qid]=label if isinstance(label,str) and label else name
        if len(candidates)!=1 or cancelled():
            return fallback
        qid,label=next(iter(candidates.items()))
        data=request({"action":"wbgetentities","ids":qid,"props":"claims"})
        if cancelled():
            return fallback
        entity=data.get("entities",{}).get(qid,{})
        if not isinstance(entity,dict):
            return fallback
        url=_official_url(entity,validate_url)
        if url:
            return SiteResolution(url,"wikidata",label)
    except (OSError,http.client.HTTPException,ValueError,TypeError,AttributeError,KeyError):
        pass
    return fallback
