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
    dashboard = sub.add_parser("dashboard", help="Launch the loopback-only simulator dashboard")
    dashboard.add_argument("--port", type=int, default=8765)
    dashboard.add_argument("--memory", default="memory/neuroos.sqlite3")
    dashboard.add_argument("--no-browser", action="store_true")
    try:
        args = parser.parse_args(argv)
        if args.command == "run":
            return run(args)
        from .server import serve
        serve(args.port, args.memory, open_browser=not args.no_browser)
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"NeuroOS: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
