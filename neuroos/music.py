"""Bounded native Apple Music playback. User text is data, never AppleScript."""
from __future__ import annotations

import re
import subprocess
import time
import unicodedata

from .missions import Cancelled, Mission

# A fixed Apple Event adapter, not an arbitrary scripting tool. AppleScript
# searches the user's Music library (including cloud tracks added to it).
CONTROL_SCRIPT = '''on run argv
    set operation to item 1 of argv
    set wantedTitle to item 2 of argv
    set wantedArtist to item 3 of argv
    with timeout of 18 seconds
        tell application id "com.apple.Music"
            if operation is "track" then
                activate
                if wantedArtist is "" then
                    set foundTracks to (every track of library playlist 1 whose name is wantedTitle)
                else
                    set foundTracks to (every track of library playlist 1 whose name is wantedTitle and artist is wantedArtist)
                end if
                if (count of foundTracks) is 0 then return "missing"
                if (count of foundTracks) is greater than 1 then return "ambiguous"
                play (item 1 of foundTracks)
            else if operation is "play" then
                activate
                if player state is not playing then
                    try
                        play
                    on error errText number errNo
                        if errNo is -1743 then error errText number errNo
                        if (count of tracks of library playlist 1) is 0 then return "empty"
                        play (first track of library playlist 1)
                    end try
                    delay 0.5
                    if player state is stopped then
                        if (count of tracks of library playlist 1) is 0 then return "empty"
                        play (first track of library playlist 1)
                    end if
                end if
            else if operation is "pause" then
                pause
            else if operation is "stop" then
                stop
            else if operation is "next" then
                next track
            else if operation is "previous" then
                previous track
            else
                error "Unsupported Music operation"
            end if
            return "accepted"
        end tell
    end timeout
end run'''

STATUS_SCRIPT = '''on run argv
    with timeout of 8 seconds
        tell application id "com.apple.Music"
            set playbackState to player state as text
            set songTitle to ""
            set songArtist to ""
            try
                set songTitle to name of current track as text
                set songArtist to artist of current track as text
            end try
            return playbackState & linefeed & songTitle & linefeed & songArtist
        end tell
    end timeout
end run'''

COURTESY = r"^(?:(?:hey neuro\s*os|hey neuro|neuro\s*os)[, ]+)?(?:(?:please|can you|could you|would you|i want you to|i would like you to|i[’']d like you to)\s+)*"
MUSIC_APP = r"(?:the\s+|my\s+)?(?:apple\s+)?music(?:\s+(?:app|application))?"
OPERATIONS = {"play", "track", "pause", "stop", "next", "previous"}


def _unquote(text):
    text = text.strip()
    if len(text) >= 2 and (text[0], text[-1]) in {('"','"'),('“','”'),("'","'")}:
        return text[1:-1].strip()
    return text


def parse_music(goal: str) -> Mission | None:
    """Only direct playback requests, not questions or unrelated play commands."""
    clean = re.sub(COURTESY, "", goal.strip(), flags=re.I).rstrip(".!?")
    clean = re.sub(r"\s+(?:please|for me)$", "", clean, flags=re.I)
    prefix = re.fullmatch(
        rf"(?:open(?: up)?|launch|switch to|go to|use|access)\s+{MUSIC_APP}\s+(?:and(?: then)?|to)\s+(.+)", clean, re.I)
    colon = re.fullmatch(rf"(?:control|use|in)\s+{MUSIC_APP}\s*:\s*(.+)", clean, re.I)
    suffix = re.fullmatch(rf"(.+?)\s+(?:on|in|using|with)\s+{MUSIC_APP}", clean, re.I)
    explicit = bool(prefix or colon or suffix)
    command = (prefix or colon or suffix)[1].strip() if explicit else clean
    lower = command.casefold()
    simple = {
        "play": {"play", "play music", "play some music", "play a song", "play a track", "play songs",
                 "start music", "start playing", "start playing music", "start playing songs",
                 "resume", "resume music", "resume playback", "continue playing", "continue playing music",
                 "play a song from my library", "play music from my library", "play something",
                 "play any song", "play any music"},
        "pause": {"pause", "pause music", "pause playback", "pause the song", "pause the music"},
        "stop": {"stop", "stop music", "stop playback", "stop playing music", "stop the music"},
        "next": {"next", "next song", "next track", "skip", "skip song", "skip the song", "skip this song",
                 "skip to the next song", "play next song", "play the next song"},
        "previous": {"previous song", "previous track", "go back a song", "play previous song", "play the previous song"},
    }
    for action, phrases in simple.items():
        if lower in phrases and (explicit or "music" in lower or lower in {"play a song", "play a track", "play some music", "play songs", "next song", "next track", "previous song", "previous track", "skip this song"}):
            return Mission("music_control", app="music", source=action)
    # A title with an explicit song/track marker, quotation, or artist is
    # also a direct Music request without repeating the app name.
    if not explicit and re.search(r"\s+(?:on|in|using|with)\s+(?:spotify|youtube|netflix|prime video|vlc|safari|chrome|firefox|the browser)\b",command,re.I):
        return None
    if not explicit and not re.fullmatch(
            r"(?:play|start playing)\s+(?:(?:the\s+)?(?:song|track)\s+.+|[\"“].+[\"”]|.+\s+by\s+.+)",command,re.I):
        return None
    match = re.fullmatch(r"(?:play|start playing)\s+(.+)", command, re.I)
    if not match:
        return None
    query = re.sub(r"^(?:the\s+)?(?:song|track)(?:\s+called|\s+named)?\s+", "", match[1], flags=re.I)
    query = re.sub(r"\s+from (?:my|the) library$", "", query, flags=re.I)
    # Keep a fully quoted title opaque, including words such as 'by'.
    quoted = re.fullmatch(r'(?:"([^"]+)"|“([^”]+)”)(?:\s+by\s+(.+))?', query, re.I)
    if quoted:
        title, artist = quoted[1] or quoted[2], _unquote(quoted[3] or "")
    else:
        fields = re.split(r"\s+by\s+", query, maxsplit=1, flags=re.I)
        title, artist = _unquote(fields[0]), _unquote(fields[1]) if len(fields)>1 else ""
    if not title or any(len(v)>240 or any(not c.isprintable() for c in v) for v in (title,artist)):
        raise ValueError("Provide a song title and optional artist, each at most 240 characters.")
    return Mission("music_control", title, "music", source="track", label=artist)


def _check(cancelled):
    if cancelled():
        raise Cancelled("Stopped before the next Music action")


def _script(script, args, cancelled, timeout):
    _check(cancelled)
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-", *args], input=script, capture_output=True,
            text=True, encoding="utf-8", timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Music did not respond in time. Check for a macOS Automation permission prompt and check playback before retrying.") from exc
    except OSError as exc:
        raise RuntimeError("Native Apple Music control requires macOS and its osascript command.") from exc
    _check(cancelled)
    if result.returncode:
        if "-1743" in result.stderr or "not authorized to send apple events" in result.stderr.casefold():
            raise PermissionError("Allow Music under System Settings → Privacy & Security → Automation for the Terminal or launcher running NeuroOS, then try again.")
        raise RuntimeError("Music rejected the native command. Check Music is signed in, has playable songs, and is not displaying a dialog. Details: "+result.stderr.strip()[:220])
    return result.stdout


def _status(cancelled):
    raw = _script(STATUS_SCRIPT, [], cancelled, timeout=12)
    # osascript uses linefeed between fields; allow empty title/artist but do
    # not turn malformed or multiline metadata into a false positive.
    fields = raw.removesuffix("\n").split("\n")
    if len(fields)!=3 or fields[0].casefold() not in {"playing","paused","stopped","fast forwarding","rewinding"}:
        raise RuntimeError("Music returned an unrecognized playback state.")
    return fields[0].casefold(), fields[1], fields[2]


def _normalize(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _matches(state, mission):
    playback,title,artist = state
    op=mission.source
    if op=="pause":
        return playback=="paused"
    if op=="stop":
        return playback=="stopped"
    if op=="track":
        return playback=="playing" and _normalize(title)==_normalize(mission.content) and (
            not mission.label or _normalize(artist)==_normalize(mission.label))
    return playback=="playing" and bool(title.strip())


def _result(state, mission):
    status,title,artist=state
    song=title+(f" — {artist}" if artist else "")
    label={"playing":"Now playing","paused":"Music paused","stopped":"Music stopped"}[status]
    return {"summary":label+(f": {song}" if song and status!="stopped" else ""),
            "status":"completed","app":"Music","bundle":"com.apple.Music",
            "text":song if song else label,
            "detail":f"Music itself reported player state: {status}. No language-model completion claim."}


def _verify(mission, cancelled, progress, before=None):
    state=None
    for attempt in range(8):
        _check(cancelled)
        state=_status(cancelled)
        changed=before is None or state[1:]!=before[1:]
        if _matches(state,mission) and changed:
            progress("verify","success","Verified Apple Music player state and track")
            return _result(state,mission)
        if attempt<7:
            time.sleep(.4)
    return None


def _search_node(driver,nodes):
    matches=[node for node in nodes if node.editable and node.enabled and (
        node.role=="AXSearchField" or (node.role=="AXTextField" and (
            driver._read(node.ref,"AXSubrole")=="AXSearchField" or
            _normalize(node.label) in {"search","search music","search · search"})))]
    return matches[0] if len(matches)==1 else None


def _seed_catalog_search(driver,query,cancelled,progress):
    """Use only the Music search box; avoid generic text overwrite and global keys."""
    _check(cancelled)
    nodes=driver.snapshot()
    search=_search_node(driver,nodes)
    if search is None:
        return False
    # Choose a uniquely labelled Apple Music scope when the search UI exposes it.
    scopes=[n for n in nodes if _normalize(n.label)=="apple music" and n.enabled and
            ((n.role in {"AXButton","AXRadioButton","AXTab"} and n.pressable) or
            (n.role=="AXTab" and n.selectable))]
    if len(scopes)==1 and not scopes[0].selected:
        scope=scopes[0]
        driver.perform({"action":"press" if scope.pressable else "select","text":""},scope)
    # Refresh and verify the target after any search-scope change.
    search=_search_node(driver,driver.snapshot())
    if search is None:
        return False
    fresh=_search_node(driver,driver.snapshot())
    if fresh is None or fresh.fingerprint()!=search.fingerprint() or not driver._equal(fresh.ref,search.ref):
        return False
    driver._scope()
    if driver.ax.AXUIElementSetAttributeValue(fresh.ref,"AXFocused",True)!=0:
        return False
    driver._scope()
    if not driver._equal(driver._read(driver.app,"AXFocusedUIElement"),fresh.ref):
        return False
    # The user explicitly asked for a new search. Only this verified Search
    # control can replace a pre-existing query; never touch document fields.
    _check(cancelled)
    if driver.ax.AXUIElementSetAttributeValue(fresh.ref,"AXValue",query)!=0:
        return False
    driver._scope()
    if driver._read(fresh.ref,"AXValue")!=query:
        return False
    progress("search","success","Entered the requested track in the Music search box")
    # Prefer a native accessibility action; otherwise submit Return to the
    # verified Music process using a PID-addressed Quartz event, not a global key.
    code,actions=driver.ax.AXUIElementCopyActionNames(fresh.ref,None)
    if code==0 and "AXConfirm" in (actions or []):
        _check(cancelled)
        driver._scope()
        if driver.ax.AXUIElementPerformAction(fresh.ref,"AXConfirm")==0:
            return True
        return False
    try:
        import Quartz
    except ImportError:
        return False
    _check(cancelled)
    driver._scope()
    if not driver._equal(driver._read(driver.app,"AXFocusedUIElement"),fresh.ref):
        return False
    key_down=Quartz.CGEventCreateKeyboardEvent(None,36,True)
    key_up=Quartz.CGEventCreateKeyboardEvent(None,36,False)
    if key_down is None or key_up is None:
        return False
    if not hasattr(Quartz,"CGEventPostToPid"):
        return False
    Quartz.CGEventPostToPid(driver.front["pid"],key_down)
    Quartz.CGEventPostToPid(driver.front["pid"],key_up)
    return True


def _exact_play_button(driver,mission):
    # Opportunistically use a unique, explicitly labelled Play button for the
    # exact requested song. Never choose an anonymous Play button by position.
    if mission.source!="track":
        return None
    title=_normalize(mission.content)
    artist=_normalize(mission.label)
    labels={f"play {title} by {artist}",f"play {title} · {artist}"} if artist else {f"play {title}"}
    def is_target(label):
        value = _normalize(label)
        if value in labels:
            return True
        # Music may include an artist even for a title-only request.
        return not artist and any(value.startswith(f"play {title}{sep}") for sep in (" by ", " · "))
    matches=[node for node in driver.snapshot() if node.pressable and node.enabled and
             is_target(node.label)]
    return matches[0] if len(matches)==1 else None


def _catalog_fallback(executor,mission,cancelled,progress):
    # A cloud song may already be playing even when not in the local library.
    if _matches(state:=_status(cancelled),mission):
        return _result(state,mission)
    if not getattr(executor,"music_catalog_enabled",False):
        raise ValueError("The requested music is not in your Music library. Add it to your library, or enable native app control and sign in to Apple Music to attempt catalog playback.")
    from .native_agent import MacAX,run_agent
    goal = ("Search the Apple Music catalog in this Music app (not the iTunes Store). "
            f"Find the exact song titled {mission.content!r}" + (f" by {mission.label!r}" if mission.label else "") +
            ". Select the exact song, press its Play control, and check that it is now playing. Do not substitute another song, purchase anything or alter the library."
            if mission.source=="track" else
            "Play one available song from the library or the signed-in Apple Music home. Use a playable song's Play control, not purchases or account setup. Check that Music is playing.")
    progress("plan","running","No library match; attempting the native Apple Music catalog")
    problem=""
    try:
        front=executor.tools.open_app("music",cancelled)
        try:
            driver=MacAX(executor.tools.backend,front,cancelled)
        except PermissionError as exc:
            # No catalog input has been sent. Report the actual prerequisite immediately.
            reason = ("No exact library match." if mission.source == "track" else "Music reported an empty library.")
            raise PermissionError(f"{reason} Catalog search needs runtime access. {exc}") from exc
        if mission.source=="track":
            query=mission.content+(f" {mission.label}" if mission.label else "")
            if _seed_catalog_search(driver,query,cancelled,progress):
                time.sleep(1)
            if button:=_exact_play_button(driver,mission):
                driver.perform({"action":"press","text":""},button)
                # Do not click a second candidate if a direct press dispatched.
                result=_verify(mission,cancelled,progress)
                if result:
                    return result
                raise RuntimeError("The target Play button was pressed but playback was not verified.")
        if executor.planner is None:
            raise RuntimeError("No unique Play control was found. Add the song to your library or enable the local model.")
        run_agent(driver,executor.planner,goal,cancelled,progress,max_steps=12)
    except (Cancelled, PermissionError):
        raise
    except Exception as exc:
        # An AX error can occur after dispatch. Verify actual state without retrying.
        problem=str(exc)[:180]
    result=_verify(mission,cancelled,progress)
    if result:
        return result
    raise RuntimeError("The Music library did not contain the requested song and catalog playback could not be verified. Make sure you are signed in with access to Apple Music, or add the song to your library and retry with its exact title and artist."+(f" Catalog control: {problem}" if problem else ""))


def execute_music(executor, mission, cancelled, progress):
    if getattr(executor.tools.backend,"platform_label","macOS")!="macOS":
        raise ValueError("Native Apple Music playback is supported on macOS only.")
    if (mission.app!="music" or mission.source not in OPERATIONS or
            any(not isinstance(v,str) or len(v)>240 or any(not c.isprintable() for c in v) for v in (mission.content,mission.label)) or
            (mission.source=="track" and not mission.content) or (mission.source!="track" and (mission.content or mission.label))):
        raise ValueError("Invalid Music operation.")
    before=_status(cancelled) if mission.source in {"next","previous"} else None
    progress("playback","running","Sending a native Apple Music playback command")
    response=_script(CONTROL_SCRIPT,[mission.source,mission.content,mission.label],cancelled,timeout=45).strip()
    if response=="ambiguous":
        raise ValueError("Multiple songs in your library match that title. Specify its artist, or disambiguate duplicate versions in Music.")
    if response in {"missing","empty"}:
        return _catalog_fallback(executor,mission,cancelled,progress)
    if response!="accepted":
        raise RuntimeError("Music returned an unrecognized command result.")
    result=_verify(mission,cancelled,progress,before)
    if result:
        return result
    raise RuntimeError("The native playback command was sent, but Music did not report the requested playback state or song. Check the app; no automatic retry was sent.")
