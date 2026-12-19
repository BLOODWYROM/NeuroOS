"""Command-line entry point; demo works without macOS permissions or cloud APIs."""
from __future__ import annotations
import argparse
import json
import sys
import time
from .backends import DemoBackend, NativeBackend
from .memory import Memory
from .planners import CommandPlanner, DemoPlanner, LocalModelPlanner
from .runtime import Agent


def run(args) -> int:
    if args.mode == "desktop":
        if not sys.stdin.isatty():
            raise ValueError("Live mode requires an interactive terminal for every approval")
        print("Live mode observes the primary display; keep sensitive windows closed.")
        print("All physical inputs require confirmation. Move the pointer to a screen corner to abort.")
        backend = NativeBackend()
        planner = LocalModelPlanner(args.model, vision=args.vision) if args.model else CommandPlanner()
        if args.model:
            planner.check_installed()
        if args.vision and not args.model:
            raise ValueError("--vision requires --model")
        input("Press Enter, then focus the target app within 5 seconds: ")
        time.sleep(5)
    else:
        if args.model or args.vision:
            raise ValueError("The demo uses a deterministic, testable baseline; use --mode desktop for local AI")
        backend, planner = DemoBackend(), DemoPlanner()
    memory = Memory(args.memory)
    agent = Agent(backend, planner, memory, max_steps=args.max_steps)
    try:
        agent.start(args.goal)
        printed = 0
        while agent.status not in agent.TERMINAL:
            if agent.status == "running":
                agent.step()
            for event in agent.timeline[printed:]:
                print(f"[{event['kind']} / {event['outcome']}] {event['message']}")
            printed = len(agent.timeline)
            if agent.pending and agent.status == "awaiting_approval":
                action = agent.pending.public()
                if agent.pending.target:
                    action["visible_label"] = agent.observation.target(agent.pending.target).label
                print(json.dumps(action, ensure_ascii=False, indent=2))
                answer = input("Approve exactly this action? [y/N] ").strip().lower()
                if answer == "y":
                    print("Return to the SAME target app within 5 seconds. Changed screens are rejected.")
                    time.sleep(5)
                agent.approve(answer == "y")
            # Always let the user see terminal events even if approval changed state.
        for event in agent.timeline[printed:]:
            print(f"[{event['kind']} / {event['outcome']}] {event['message']}")
        print("Final status:", agent.status)
        return 0 if agent.status in {"completed", "reported_done"} else 1
    except (KeyboardInterrupt, EOFError):
        agent.stop()
        return 130
    finally:
        memory.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="neuroos", description="NeuroOS desktop agent")
    sub = parser.add_subparsers(dest="command", required=True)
    execute = sub.add_parser("run", help="Run an agent in demo or live desktop mode")
    execute.add_argument("goal")
    execute.add_argument("--mode", choices=["demo", "desktop"], default="demo")
    execute.add_argument("--model", help="Local Ollama model name, desktop mode only")
    execute.add_argument("--vision", action="store_true", help="Include screen JPEG for a local vision model")
    execute.add_argument("--max-steps", type=int, default=15)
    execute.add_argument("--memory", default="memory/neuroos.sqlite3")
    dashboard = sub.add_parser("dashboard", help="Launch the local simulator or supervised real desktop dashboard")
    dashboard.add_argument("--port", type=int, default=8765)
    dashboard.add_argument("--memory", default="memory/neuroos.sqlite3")
    dashboard.add_argument("--no-browser", action="store_true")
    dashboard.add_argument("--mode", choices=["demo", "desktop"], default="demo")
    dashboard.add_argument("--supervised", action="store_true", help="Use per-action review for open-ended GUI tasks; desktop otherwise uses automatic missions")
    dashboard.add_argument("--native-agent", action="store_true", help="Opt in to app-scoped autonomous macOS Accessibility tasks")
    dashboard.add_argument("--personal-whatsapp", action="store_true", help="Opt in to exact personal WhatsApp sends via a linked local browser profile")
    dashboard.add_argument("--auto-plan", action="store_true", help="Run validated routine AI plans without extra review; message plans still require review")
    dashboard.add_argument("--model", help="Installed local Ollama model for desktop planning")
    dashboard.add_argument("--vision", action="store_true", help="Include screen JPEG for a local vision model")
    dashboard.add_argument("--max-steps", type=int, default=15)
    dashboard.add_argument("--switch-delay", type=float, default=5, help="Seconds to return to target app; 3–15")
    sub.add_parser("setup",help="Configure this device and request optional permissions")
    launch=sub.add_parser("launch",help="Launch using per-device settings; first run opens onboarding")
    launch.add_argument("--port",type=int,default=8767)
    launch.add_argument("--no-browser",action="store_true",help="Start the runtime without opening a browser")
    menubar=sub.add_parser("menubar",help="Install and open the macOS menu bar companion")
    menubar.add_argument("--port",type=int,default=8767)
    menubar_mode=menubar.add_mutually_exclusive_group()
    menubar_mode.add_argument("--terminal",action="store_true",help="Check in-app access and run the native panel from this Terminal without a browser")
    menubar_mode.add_argument("--run",action="store_true",help=argparse.SUPPRESS)
    menubar_mode.add_argument("--open-dashboard",action="store_true",help=argparse.SUPPRESS)
    menubar_mode.add_argument("--serve",action="store_true",help=argparse.SUPPRESS)
    menubar.add_argument("--launcher",help=argparse.SUPPRESS)
    check = sub.add_parser("whatsapp-check", help="Check WhatsApp Web search or verify one contact without sending")
    check.add_argument("contact", nargs="?", help="Exact chat name, saved alias or international phone number")
    sub.add_parser("whatsapp-login",help="Link your own WhatsApp account in a dedicated Chrome profile")
    for name in ("link-chat","unlink-chat"):
        chat=sub.add_parser(name,help="Set up or remove a local messaging shortcut")
        chat.add_argument("service",choices=("instagram","snapchat","whatsapp"))
        chat.add_argument("alias",nargs="?")
    for name in ("link-action","unlink-action"):
        action=sub.add_parser(name,help="Bind an app action to a trusted, existing macOS Shortcut" if name=="link-action" else "Remove a linked app action")
        action.add_argument("app")
        action.add_argument("phrase")
        if name=="link-action":
            action.add_argument("shortcut")
    home_link=sub.add_parser("home-link",help="Link one Home Assistant light over HTTPS")
    home_link.add_argument("origin")
    home_link.add_argument("alias")
    home_link.add_argument("entity")
    sub.add_parser("home-unlink",help="Remove the local smart-home link and token")
    mobile=sub.add_parser("mobile",help="Serve a read-only, TLS-protected mobile briefing")
    mobile.add_argument("--bind",required=True)
    mobile.add_argument("--port",type=int,default=8768)
    mobile.add_argument("--cert",required=True)
    mobile.add_argument("--key",required=True)
    access = sub.add_parser("access-check", help="Check Accessibility for this Python process")
    access.add_argument("--request", action="store_true", help="Ask macOS for access if needed")
    doctor = sub.add_parser("doctor", help="Check Mac dependencies, permissions and optional model")
    doctor.add_argument("--model", help="Check that this local Ollama model is installed")
    doctor.add_argument("--capture", action="store_true", help="Perform a read-only screen perception test")
    try:
        args = parser.parse_args(argv)
        if args.command == "run":
            return run(args)
        if args.command == "setup":
            from .onboarding import configure
            configure()
            return 0
        if args.command == "menubar":
            from pathlib import Path
            from . import menubar
            if args.terminal:
                menubar.run_from_terminal(args.port)
            elif args.run:
                if not args.launcher:
                    raise ValueError("Menu bar launcher path required")
                menubar.run_menu(args.port,Path(args.launcher))
            elif args.open_dashboard:
                menubar.open_dashboard(args.port)
            elif args.serve:
                menubar.serve_background(args.port)
            else:
                menubar.install(args.port)
            return 0
        if args.command == "launch":
            from .onboarding import launch
            launch(args.port,open_browser=not args.no_browser)
            return 0
        if args.command in ("link-action","unlink-action"):
            from .app_actions import AppActions
            AppActions().link(args.app,args.phrase,getattr(args,"shortcut",None))
            if args.command=="link-action":
                print("App action linked. Use it with: Open",args.app,"and",args.phrase)
            else:
                print("App action unlinked.")
            return 0
        if args.command in ("link-chat","unlink-chat"):
            remove=args.command=="unlink-chat"
            if args.service=="whatsapp":
                if args.alias:
                    raise ValueError("WhatsApp uses your linked contacts. Omit the alias.")
                from .onboarding import settings,save_settings
                from .personal_whatsapp import login
                config=settings()
                if not config:
                    raise ValueError("Run python -m neuroos setup first to configure the launcher.")
                if not remove:
                    login()
                config["personal_whatsapp"]=not remove
                save_settings(config)
                print("Restart neuroos launch. To revoke the WhatsApp session, log out under Linked Devices on your phone.")
            else:
                if not args.alias:
                    raise ValueError("Specify one chat alias, for example: link-chat instagram Riya")
                from .social import SocialSender
                SocialSender().link(args.service,args.alias,remove=remove)
            return 0
        if args.command == "whatsapp-check":
            from .personal_whatsapp import check_connection
            return check_connection(args.contact)
        if args.command == "whatsapp-login":
            from .personal_whatsapp import login
            return login()
        if args.command == "home-link":
            from .home import link
            link(args.origin,args.alias,args.entity)
            return 0
        if args.command == "home-unlink":
            from .home import unlink
            unlink()
            return 0
        if args.command == "mobile":
            from .mobile import serve_mobile
            serve_mobile(args.bind,args.port,args.cert,args.key)
            return 0
        if args.command == "access-check":
            from .diagnostics import check_access
            return check_access(request=args.request)
        if args.command == "doctor":
            from .diagnostics import run as diagnose
            return diagnose(args.model, args.capture)
        if args.mode == "demo" and (args.model or args.vision or args.supervised or args.auto_plan or args.native_agent or args.personal_whatsapp):
            raise ValueError("Use --mode desktop for the local model")
        if (args.auto_plan or args.native_agent or args.personal_whatsapp) and args.supervised:
            raise ValueError("--auto-plan is only for automatic desktop mode")
        if args.native_agent and (sys.platform!="darwin" or not args.model):
            raise ValueError("--native-agent requires macOS and a local --model")
        if args.vision and not args.model:
            raise ValueError("--vision requires --model")
        if args.vision and not args.supervised:
            raise ValueError("--vision is available with --supervised; automatic missions do not need screen data in the model")
        if not 3 <= args.switch_delay <= 15:
            raise ValueError("--switch-delay must be 3–15 seconds")
        from .server import serve
        serve(args.port, args.memory, open_browser=not args.no_browser,
              mode=args.mode, model=args.model, vision=args.vision,
              max_steps=args.max_steps, delay=args.switch_delay, supervised=args.supervised, auto_plan=args.auto_plan,
              native_agent=args.native_agent, personal_whatsapp=args.personal_whatsapp)
        return 0
    except (ValueError, RuntimeError, OSError, EOFError) as exc:
        print(f"NeuroOS: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
