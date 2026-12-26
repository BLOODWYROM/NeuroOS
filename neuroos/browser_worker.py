"""Trusted browser RPC program bundled as source into a network-disabled OCI container.

Only this fixed program executes in the browser image; page scripts run in
Chromium, never as host Python or model-provided JavaScript.
"""
# The host reads this file as text and passes it to the configured image's python.
import base64
import json
import sys
import uuid


def send(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def receive():
    line = sys.stdin.readline(4_000_000)
    if not line:
        raise EOFError()
    return json.loads(line)


def main():
    from contextlib import ExitStack
    with ExitStack() as stack:
        try:
            from playwright.sync_api import sync_playwright
            playwright = stack.enter_context(sync_playwright())
            browser = playwright.chromium.launch(headless=True, chromium_sandbox=True)
            context = browser.new_context(viewport={"width": 1280, "height": 800},
                                          accept_downloads=False, service_workers="block",
                                          permissions=[], java_script_enabled=True)
            page = context.new_page()
        except Exception as exc:
            # Before any external content enters the browser, report bounded
            # diagnostics from the trusted worker instead of a silent EOF.
            send({"kind":"startup_error","error":type(exc).__name__+": "+str(exc)[-2600:]})
            return
        # No additional browsing contexts, external downloads, or persistent login.
        context.on("page", lambda popup: popup.close() if popup != page else None)
        page.on("dialog", lambda dialog: dialog.dismiss())
        def route_request(route):
            request = route.request
            if request.method != "GET" or request.resource_type in ("media", "websocket", "eventsource"):
                route.abort()
                return
            request_id = uuid.uuid4().hex
            send({"kind":"request","id":request_id,"url":request.url,"resource_type":request.resource_type})
            answer = receive()
            if answer.get("kind") != "response" or answer.get("id") != request_id:
                raise RuntimeError("Invalid network relay response")
            if not answer.get("ok"):
                route.abort()
                return
            # No page-provided cookies, authentication or request headers are relayed.
            route.fulfill(status=answer["status"], headers=answer["headers"],
                          body=base64.b64decode(answer["body"], validate=True))
        context.route("**/*", route_request)
        # Block browser WebSocket requests explicitly where supported. The container
        # has no network regardless of browser API support.
        if hasattr(context, "route_web_socket"):
            context.route_web_socket("**/*", lambda ws: ws.close())
        send({"kind":"ready"})
        observation = None
        handles = {}
        current_status = None
        def navigation_response(response):
            nonlocal current_status
            try:
                if response.request.is_navigation_request() and response.frame==page.main_frame:
                    current_status=response.status
            except Exception:
                pass
        page.on("response",navigation_response)
        def observe():
            nonlocal observation, handles
            handles = {}
            observation = uuid.uuid4().hex
            elements = []
            queries = "a[href],button,input:not([type=hidden]),textarea,[role=button],[role=link],select"
            for handle in page.query_selector_all(queries)[:160]:
                try:
                    if not handle.is_visible():
                        continue
                    box = handle.bounding_box()
                    if not box or box["width"] <= 0 or box["height"] <= 0:
                        continue
                    info = handle.evaluate("""e => ({tag:e.tagName.toLowerCase(),type:e.getAttribute('type')||'',
                        label:(e.innerText||e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.getAttribute('title')||'').trim().slice(0,180),
                        href:e.tagName==='A'?e.getAttribute('href')||'':'',role:e.getAttribute('role')||''})""")
                    element_id = "e" + str(len(elements)+1)
                    observed_box = {k:round(v) for k,v in box.items()}
                    handles[element_id] = (handle, info, observed_box)
                    elements.append({"id":element_id, **info, "bbox":observed_box})
                    if len(elements) >= 60:
                        break
                except Exception:
                    continue
            text = page.locator("body").inner_text(timeout=3000)[:48000]
            png = page.screenshot(timeout=8000, animations="disabled")
            return {"observation_id":observation,"url":page.url,"title":page.title()[:300],
                    "status":current_status,"text":text,"elements":elements,
                    "png":base64.b64encode(png).decode("ascii")}

        def observe_stable():
            # A click can trigger navigation. Retry only the observation, never
            # the action itself. The resulting ID belongs to the new DOM.
            for attempt in range(3):
                try:
                    page.wait_for_load_state("domcontentloaded",timeout=4000)
                    return observe()
                except Exception as exc:
                    if attempt==2 or not any(token in str(exc).lower() for token in ("execution context was destroyed","navigation","frame was detached")):
                        raise
            raise RuntimeError("Browser observation did not stabilize")

        while True:
            cmd = receive()
            if cmd.get("kind") == "close":
                break
            try:
                action = cmd["action"]
                args = cmd["args"]
                if action == "navigate":
                    current_status = None
                    response = page.goto(args["url"],wait_until="domcontentloaded",timeout=18000)
                    if response is None or response.status >= 400:
                        raise RuntimeError("Navigation did not return an accessible page")
                    current_status = response.status
                elif action in ("click","click_at","type"):
                    if args["observation_id"] != observation:
                        raise ValueError("Stale browser observation; observe again")
                    point = None
                    if action == "click_at":
                        x,y=args["x"],args["y"]
                        if type(x) is not int or type(y) is not int or not (0<=x<1280 and 0<=y<800):
                            raise ValueError("Coordinates outside screenshot")
                        candidates=[]
                        for element_id,(target,_,box) in handles.items():
                            if not (box["x"]<=x<box["x"]+box["width"] and box["y"]<=y<box["y"]+box["height"]):
                                continue
                            try:
                                current_box=target.bounding_box()
                                if not current_box or {k:round(v) for k,v in current_box.items()}!=box:
                                    continue
                                depth=target.evaluate("""(e,p)=>{let n=document.elementFromPoint(p.x,p.y),d=0;while(n&&n!==e){n=n.parentElement;d++}return n===e?d:-1}""",{"x":x,"y":y})
                                if depth>=0:candidates.append((depth,element_id,current_box))
                            except Exception:
                                continue
                        if not candidates:
                            raise ValueError("No unchanged observed control at that point; observe again")
                        _,element_id,box=min(candidates,key=lambda item:item[0])
                        point={"x":x-box["x"],"y":y-box["y"]}
                    else:
                        element_id=args["element_id"]
                    if element_id not in handles:
                        raise ValueError("Unknown observed element")
                    handle, before, _ = handles[element_id]
                    if not handle.is_visible():
                        raise ValueError("Element no longer visible")
                    current = handle.evaluate("""e => ({tag:e.tagName.toLowerCase(),type:e.getAttribute('type')||'',
                        label:(e.innerText||e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.getAttribute('title')||'').trim().slice(0,180),
                        href:e.tagName==='A'?e.getAttribute('href')||'':'',role:e.getAttribute('role')||''})""")
                    if current != before:
                        raise ValueError("Element changed; observe again")
                    if action in ("click","click_at"):
                        # Do not operate password/file inputs or submit real forms. Network
                        # relay blocks all non-GET methods even if script attempts them.
                        if current["type"].lower() in ("password","file","submit"):
                            raise ValueError("Sensitive or submit input is not permitted")
                        if handle.evaluate("e => !!e.closest('form')"):
                            raise ValueError("Form submission is not supported")
                        if point is None:handle.click(timeout=4000)
                        else:handle.click(position=point,timeout=4000)
                    else:
                        if current["tag"] not in ("input","textarea") or current["type"].lower() not in ("","text","search"):
                            raise ValueError("Only nonsensitive text/search inputs are supported")
                        handle.fill(args["text"],timeout=4000)
                elif action == "scroll":
                    if args["observation_id"] != observation:
                        raise ValueError("Stale browser observation; observe again")
                    page.mouse.wheel(0,args["pixels"])
                elif action != "observe":
                    raise ValueError("Unknown browser action")
                send({"kind":"result","ok":True,"observation":observe_stable()})
            except Exception as exc:
                observation = None
                handles = {}
                send({"kind":"result","ok":False,"error":type(exc).__name__+": "+str(exc)[:200]})
        browser.close()


if __name__ == "__main__":
    main()
