"""Direct, user-requested playback in a persistent, visible media-only Chrome profile."""
from __future__ import annotations

import queue
import re
import threading
import time
import unicodedata
from concurrent.futures import Future
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urlsplit

from .missions import Cancelled, Mission
from .music import COURTESY
from .research import public_ip, public_url

# No command text is interpolated into Javascript or shell code.
SITES = {
    "youtube.com": ("YouTube", "https://www.youtube.com/results?search_query="),
    "primevideo.com": ("Prime Video", "https://www.primevideo.com/search/?phrase="),
    "hotstar.com": ("JioHotstar", "https://www.hotstar.com/in/explore"),
    "netflix.com": ("Netflix", "https://www.netflix.com/search?q="),
    "vimeo.com": ("Vimeo", "https://vimeo.com/search?q="),
    "dailymotion.com": ("Dailymotion", "https://www.dailymotion.com/search/"),
}
ALIASES = {
    "youtube": "youtube.com", "yt": "youtube.com",
    "hotstar": "hotstar.com",
    "jiohotstar": "hotstar.com", "disneyplushotstar": "hotstar.com",
    "amazonprime": "primevideo.com", "amazonprimevideo": "primevideo.com",
    "prime": "primevideo.com", "primevideo": "primevideo.com",
    "netflix": "netflix.com", "vimeo": "vimeo.com", "dailymotion": "dailymotion.com",
}
PROVIDER = (r"(?:you\s*tube|yt|(?:jio\s*|disney\s*plus\s*)?hot\s*star|"
            r"(?:amazon\s+)?prime(?:\s*video)?|netflix|vimeo|daily\s*motion|"
            r"(?:[a-z\d-]+(?:\.|\s+dot\s+))+[a-z]{2,63})")
PLAY = r"(?:(?:go\s+(?:and\s+)?|start\s+)?(?:play(?:ing)?|watch|stream))"
OPEN = r"(?:open(?: up)?|launch|switch to|go to|use|take me to|in|on)"
JOIN = r"(?:\s*,?\s+(?:and(?: then)?|then|to)\s+|\s*[:,]\s*|\s+)"
BLOCKED = re.compile(r"\b(?:rent|buy|pay|subscribe|purchase|sign in|log in|start (?:a )?(?:free )?trial|upgrade|trailer|preview|teaser|add to)\b|[₹$€£]", re.I)
AD = ".ad-showing,.ad-interrupting,[data-ad-state=playing],.atvwebplayersdk-adtimeindicator-text"
LOGIN = 'input[type=password],input[autocomplete="one-time-code"],[data-testid="profile-picker"],.profiles-gate-container,iframe[src*="recaptcha"]'
SEARCH = 'input[type=search],input[placeholder*="search" i],input[aria-label*="search" i],input[name="q"]'


def _domain(name):
    host = re.sub(r"\s+dot\s+", ".", name.casefold())
    host = ALIASES.get(host.replace(" ", ""), host)
    host = host.removeprefix("www.")
    return urlsplit(public_url("https://" + host)).hostname


def parse_media(goal):
    text = re.sub(COURTESY, "", goal.strip(), flags=re.I).rstrip(".!?")
    text = re.sub(r"\s+(?:for me|please|in (?:google )?chrome)$", "", text, flags=re.I)
    op = re.fullmatch(rf"(pause|resume|stop)(?: (?:the )?(?:video|playback|song))?(?: on| in)? ({PROVIDER})", text, re.I)
    if op:
        host = _domain(op[2])
        return Mission("web_media", app=host, source=op[1].lower(), label=SITES.get(host, (host,))[0])
    match = re.fullmatch(rf"{PLAY}\s+(.+?)\s+(?:on|in|using|from|via|with)\s+(?:the )?({PROVIDER})(?: app| website)?", text, re.I)
    if match:
        title, site = match.groups()
    else:
        match = re.fullmatch(rf"{OPEN}\s+(?:the )?({PROVIDER})(?: app| website)?{JOIN}{PLAY}\s+(.+)", text, re.I)
        if not match:
            return None
        site, title = match.groups()
    host = _domain(site)
    title = re.sub(r"^(?:me\s+)?(?:(?:the\s+)?(?:song|video|movie|show|series|track)(?: called| named)?\s+)?", "", title.strip(), flags=re.I)
    title = title.strip(' “”",')
    if not title or len(title) > 240 or not title.isprintable() or title.casefold() in {
            "this", "that", "it", "this song", "that song", "a song", "something"}:
        raise ValueError("Say a title and service, for example Play Tere Te on YouTube.")
    return Mission("web_media", title, host, source="play", label=SITES.get(host, (host,))[0])


def _guard(cancelled):
    if cancelled():
        raise Cancelled("Stopped media control. Check the player for any playback already started.")


def _allowed(host, url):
    try:
        parts = urlsplit(url)
        return (parts.scheme == "https" and parts.port in (None, 443) and
                parts.username is None and parts.password is None and
                parts.hostname in {host, "www." + host})
    except ValueError:
        return False


def _key(text):
    normalized = unicodedata.normalize("NFKD", text).casefold()
    folded = "".join(c for c in normalized if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", folded))


def _score(host, query, title):
    q, t = _key(query), _key(title)
    if not q or not t:
        return 0
    if t == q:
        return 100
    if host in {"primevideo.com", "hotstar.com", "netflix.com"}:
        return 90 if t in {"watch " + q, "play " + q, q + " watch now"} else 0
    # A song title can include artist, label and official-video metadata.
    wanted, sep, artist = q.partition(" by ")
    words = " " + t + " "
    if f" {wanted} " not in words or (sep and f" {artist} " not in words):
        return 0
    score = 60 + 15 * (" official " in words) + 5 * t.startswith(wanted)
    for tag in ("cover", "remix", "reverb", "slowed", "reaction", "karaoke", "shorts", "teaser", "trailer"):
        if tag in t.split() and tag not in q.split():
            return 0
    return score


def _media_link(host, href):
    if not _allowed(host, href):
        return False
    u = urlsplit(href)
    if host == "youtube.com":
        return u.path == "/watch" and bool(re.fullmatch(r"[\w-]{11}", parse_qs(u.query).get("v", [""])[0]))
    if host == "primevideo.com":
        return bool(re.match(r"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?(?:detail|gp/video/detail|watch)/", u.path, re.I))
    if host == "hotstar.com":
        return bool(re.match(r"^/(?:in/)?(?:movies|shows|sports|tv|specials|clips|live|watch)/", u.path))
    if host == "netflix.com":
        return bool(re.match(r"^/(?:watch|title)/\d+", u.path))
    if host == "vimeo.com":
        return bool(re.fullmatch(r"/\d+/?", u.path))
    if host == "dailymotion.com":
        return u.path.startswith("/video/")
    return bool(re.search(r"/(?:watch|videos?|listen|tracks?|episodes?|movies?|play)(?:/|$)", u.path))


LINKS = """nodes => nodes.filter(a => a.getClientRects().length && !a.closest(
    'ytd-ad-slot-renderer,ytd-promoted-sparkles-web-renderer,[data-ad],.sponsored,[aria-label="Sponsored"]'
)).slice(0, 150).map(a => [a.href, [a.getAttribute('title'), a.querySelector('img')?.alt,
    a.getAttribute('aria-label'), a.innerText, a.querySelector('h2,h3')?.innerText]
    .filter(x=>x && x.trim()).map(x=>x.trim().slice(0,350))])"""


def _selection(page, host, title):
    selector = ('ytd-video-renderer a#video-title, a#video-title[href*="/watch"], '
                'yt-lockup-view-model h3 a[href*="/watch"]' if host == "youtube.com" else 'a[href]')
    choices = {}
    for href, names in page.locator(selector).evaluate_all(LINKS):
        if not _media_link(host, href) or not names:
            continue
        if host == "youtube.com":
            href = "https://www.youtube.com/watch?v=" + parse_qs(urlsplit(href).query)["v"][0]
        else:
            if re.search(r"(?:/rent/|purchase|checkout|subscribe|[?&]buy=)", href, re.I):
                continue
        key = href.split("?")[0] if host in SITES and host != "youtube.com" else href
        for name in names:
            score = _score(host, title, name)
            if score > choices.get(key, (0,))[0]:
                choices[key] = (score, href, name)
    ranked = sorted(choices.values(), key=lambda row: -row[0])
    if len(ranked) > 1 and ranked[0][0] == ranked[1][0] and host != "youtube.com":
        raise RuntimeError("Multiple matching titles. Pick the version you want in the open results.")
    return ranked[0][1:] if ranked else None


def _gate(page, host, cancelled):
    _guard(cancelled)
    if not _allowed(host, page.url):
        raise RuntimeError("The site redirected away. Complete sign-in in the media window and repeat the command.")
    if page.locator(f":is({LOGIN}):visible").count():
        raise RuntimeError("Choose your profile or complete sign-in in the media window, then repeat the command.")


def _search(page, host, title, cancelled):
    if host not in SITES:
        public_ip(host)
    base = SITES.get(host, (host, "https://" + host + "/"))[1]
    form = host == "hotstar.com" or host not in SITES
    query = re.sub(r"\s+by\s+", " ", title, flags=re.I) if host == "youtube.com" else title
    _guard(cancelled)
    page.goto(base if form else base + quote_plus(query), wait_until="domcontentloaded", timeout=22000)
    _gate(page, host, cancelled)
    if not form:
        return
    selector = SEARCH
    if host == "hotstar.com":
        selector += ',input[placeholder*="movies" i],input[role="searchbox"],input[type=text]'
    field = page.locator(f":is({selector}):visible")
    for _ in range(30):
        _gate(page, host, cancelled)
        if field.count() == 1:
            break
        page.wait_for_timeout(200)
    else:
        raise RuntimeError("No unique search field. Search manually in the media window.")
    # Generic sites get a same-origin GET search only. Never submit arbitrary forms.
    if host != "hotstar.com":
        address = field.evaluate("""(e,q) => {
          const f=e.form; if(!f || f.method.toLowerCase()!=='get' || !e.name) return null;
          const u=new URL(f.action,location.href);
          if(u.origin!==location.origin || !/^\\/(search|find|results)\\/?$/i.test(u.pathname)) return null;
          u.search=''; u.searchParams.set(e.name,q); return u.href;
        }""", title)
        if not address or not _allowed(host, address):
            raise RuntimeError("This site has no supported search form. Use its search box manually.")
        _guard(cancelled)
        page.goto(address, wait_until="domcontentloaded", timeout=18000)
    else:
        field.fill(title, timeout=3000)  # Hotstar updates results as the user types.


def _play_control(page, host, cancelled):
    if host not in {"hotstar.com", "primevideo.com", "netflix.com"}:
        return False
    controls = page.locator('button:visible,a[href]:visible,[role="button"]:visible')
    labels = """el=>[el.getAttribute('aria-label')||'',el.innerText||'',el.title||'',el.href||'']"""
    candidates = []
    for index, label in enumerate(controls.evaluate_all("els=>els.slice(0,150).map(" + labels + ")")):
        if BLOCKED.search(" ".join(label)) or (label[3] and not _allowed(host, label[3])):
            continue
        if not any(re.fullmatch(r"(?:watch now|play(?: now)?|resume(?: watching)?|watch (?:movie|episode)|play (?:episode )?s\d+ e\d+|watch with prime)", x.strip(), re.I) for x in label[:3]):
            continue
        if label[3] and not _media_link(host, label[3]):
            continue
        candidates.append((index, label))
    if len(candidates) > 1:
        raise RuntimeError("Several Play buttons are available. Choose the episode in the media window.")
    if not candidates:
        return False
    _gate(page, host, cancelled)
    index, label = candidates[0]
    item = controls.nth(index).element_handle(timeout=1000)
    if item is None or item.evaluate(labels) != label:
        return False
    _guard(cancelled)
    item.click(timeout=3000)
    return True


def _video(page, host):
    if page.locator(f":is({AD}):visible").count():
        return None
    selector = '#movie_player video.html5-main-video:visible, #movie_player video:visible' if host == "youtube.com" else 'video:visible,audio[controls]:visible'
    players = page.locator(selector)
    if players.count() != 1:
        return None
    return players.first


def _check_video_url(page, host, target):
    current, requested = urlsplit(page.url), urlsplit(target)
    if host == "youtube.com":
        if current.path != "/watch" or parse_qs(current.query).get("v") != parse_qs(requested.query).get("v"):
            raise RuntimeError("YouTube changed videos. Requested playback could not be verified.")
    elif host not in SITES and current.query != requested.query:
        raise RuntimeError("The media link changed. Check the player in the open window.")
    elif current.path.rstrip("/") != requested.path.rstrip("/"):
        # Hotstar appends /watch. Prime and Netflix can move to an episode player.
        if not (_media_link(host, page.url) and
                (current.path.startswith(requested.path.rstrip("/") + "/watch")
                 or (host in {"primevideo.com", "netflix.com"} and "/watch/" in current.path))):
            raise RuntimeError("The page changed. I couldn't verify the requested title.")


def _verify(page, host, target, cancelled, *, resume=False, timeout=28):
    deadline = time.monotonic() + timeout
    clicked = started = unmuted = False
    before = None
    while time.monotonic() < deadline:
        _gate(page, host, cancelled)
        _check_video_url(page, host, target)
        if page.locator(f":is({AD}):visible").count():
            before = None
            page.wait_for_timeout(300)
            continue
        premium = host in {"primevideo.com", "hotstar.com", "netflix.com"}
        path = urlsplit(page.url).path
        # Never start the muted background trailer on a subscription detail page.
        if premium and not clicked and not resume and "/watch" not in path:
            clicked = _play_control(page, host, cancelled)
            page.wait_for_timeout(300)
            continue
        video = _video(page, host)
        if video is not None:
            state = video.evaluate("v=>[v.currentTime,v.paused,v.ended,v.readyState,v.muted || v.volume === 0,v.currentSrc]")
            pos, paused, ended, ready, muted, source = state
            if muted and not unmuted and host == "youtube.com" and not ended:
                _guard(cancelled)
                unmuted = True
                video.evaluate("v=>{if(v.volume>0)v.muted=false}")
            if paused and not started and not ended:
                _guard(cancelled)
                started = True
                video.evaluate("v=>{v.play().catch(()=>{});}")
            if not paused and not ended and ready >= 2 and not muted:
                if before and before[1] == source and pos > before[0] + .25:
                    return
                before = before or (pos, source)
                if before[1] != source or pos < before[0]:
                    before = (pos, source)
            else:
                before = None
        page.wait_for_timeout(300)
    raise RuntimeError("Playback unconfirmed. Check the open player for sign-in, a subscription, an ad or a Play prompt. No purchase was made.")


def play_in_page(page, mission, cancelled, progress, *, search_timeout=15, play_timeout=28):
    host, title = mission.app, mission.content
    service = SITES.get(host, (host,))[0]
    if mission.source != "play":
        raise ValueError("Expected a playback command.")
    progress("media", "running", f"Searching {service} for {title}")
    _search(page, host, title, cancelled)
    deadline = time.monotonic() + search_timeout
    while time.monotonic() < deadline:
        _gate(page, host, cancelled)
        choice = _selection(page, host, title)
        if choice:
            break
        page.wait_for_timeout(250)
    else:
        raise RuntimeError(f"No matching playable result for {title} on {service}. Check the search results or sign in and try again.")
    target, name = choice
    progress("media", "running", f"Checking playback of {name} on {service}")
    _guard(cancelled)
    page.goto(target, wait_until="domcontentloaded", timeout=22000)
    _verify(page, host, target, cancelled, timeout=play_timeout)
    progress("media", "success", "Observed the player advancing")
    return {"status":"completed", "summary":f"Playing {name} on {service}", "app":service,
            "detail":"The player was unmuted and its playback position advanced."}


class MediaBrowser:
    """One owner thread keeps Chrome alive across short-lived mission threads."""

    def __init__(self):
        self._jobs = queue.Queue()
        self._thread = None
        self._lock = threading.Lock()
        self._closed = False
        self._context = None
        self._page = None
        self._active = None

    def execute(self, mission, cancelled, progress):
        _guard(cancelled)
        with self._lock:
            if self._closed:
                raise Cancelled("The media browser was closed.")
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, daemon=True, name="neuroos-player")
                self._thread.start()
            future = Future()
            self._jobs.put((future, mission, cancelled, progress))
        return future.result()

    def close(self):
        with self._lock:
            self._closed = True
            if self._thread:
                self._jobs.put(None)
        if self._thread:
            self._thread.join(timeout=6)

    def _loop(self):
        driver = None
        try:
            while True:
                job = self._jobs.get()
                if job is None:
                    break
                future, mission, cancelled, progress = job
                try:
                    if driver is None:
                        try:
                            from playwright.sync_api import sync_playwright
                        except ImportError as exc:
                            raise RuntimeError("Install the media dependency in NeuroOS: ./venv/bin/python -m pip install playwright") from exc
                        driver = sync_playwright().start()
                    future.set_result(self._perform(driver, mission, cancelled, progress))
                except (RuntimeError, ValueError) as exc:
                    future.set_exception(exc)
                except Exception:
                    future.set_exception(RuntimeError(
                        "The browser could not confirm playback. Check the media window for a prompt or try again."))
        finally:
            if self._context is not None:
                try:
                    self._context.close()
                except Exception:
                    pass
            if driver:
                driver.stop()

    def _disconnected(self, context):
        if self._context is context:
            self._context = self._page = self._active = None

    def _ensure_page(self, driver):
        if self._context is not None:
            try:
                if self._page and not self._page.is_closed():
                    self._page.wait_for_timeout(1)
            except Exception:
                self._page = None
            browser = self._context.browser if self._context is not None else None
            if browser is not None and not browser.is_connected():
                self._context = None
        if self._context is None:
            profile = Path("memory/media-chrome")
            if profile.is_symlink():
                raise ValueError("Refusing a symbolic link for the media profile.")
            profile.mkdir(parents=True, exist_ok=True, mode=0o700)
            profile.chmod(0o700)
            try:
                self._context = driver.chromium.launch_persistent_context(
                    str(profile.resolve()), channel="chrome", headless=False, no_viewport=True,
                    accept_downloads=False, chromium_sandbox=True, timeout=20000)
            except Exception as exc:
                raise RuntimeError("Could not start the media profile. Install Google Chrome or close a previous NeuroOS media session.") from exc
            self._context.on("close", self._disconnected)
            self._page = next((p for p in self._context.pages if p.url == "about:blank"), None)
        if self._page is None or self._page.is_closed() or (
                self._page.url != "about:blank" and
                (not self._active or self._active[1] != self._page.url)):
            self._page = self._context.new_page()
        self._page.set_default_timeout(3000)
        self._page.bring_to_front()
        return self._page

    def _perform(self, driver, mission, cancelled, progress):
        _guard(cancelled)
        if mission.source == "play":
            page = self._ensure_page(driver)
            self._active = None
            result = play_in_page(page, mission, cancelled, progress)
            self._active = (mission.app, page.url)
            return result
        host = mission.app
        if (not self._active or self._active[0] != host or self._page is None
                or self._page.is_closed() or self._page.url != self._active[1]):
            raise ValueError("Start a title with NeuroOS first. I couldn't identify the active media player.")
        page = self._page
        _gate(page, host, cancelled)
        video = _video(page, host)
        if video is None:
            raise ValueError("No single visible player to control. Check whether an ad is running.")
        if mission.source in {"pause", "stop"}:
            paused = video.evaluate("v=>{v.pause();return v.paused}")
            if not paused:
                raise RuntimeError("Pause was not confirmed.")
            summary = "Paused " + mission.label
        elif mission.source == "resume":
            _verify(page, host, self._active[1], cancelled, resume=True, timeout=9)
            summary = "Resumed " + mission.label
        else:
            raise ValueError("Unsupported media action.")
        return {"summary":summary, "status":"completed", "app":mission.label}
