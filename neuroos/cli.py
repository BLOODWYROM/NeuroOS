"""Command-line entry point; demo works without macOS permissions or cloud APIs."""
from __future__ import annotations
import argparse
import os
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
    dashboard.add_argument("--work-dir", default="memory/work", help="Local persistent job store")
    dashboard.add_argument("--private-site",action="append",default=[],help="Opt in to a local, dedicated persistent Chromium profile for an HTTPS origin")
    dashboard.add_argument("--repo", help="Authorize one local Git repository for explicit per-objective committed snapshots")
    doctor=sub.add_parser("doctor",help="Check local dependencies and runtime readiness without spending API credits")
    doctor.add_argument("--port",type=int,default=11434);doctor.add_argument("--docker-socket",default="/var/run/docker.sock")
    doctor.add_argument("--require-model",action="store_true");doctor.add_argument("--require-docker",action="store_true");doctor.add_argument("--require-ui",action="store_true")
    release=sub.add_parser("release-check",help="Check single-host staging prerequisites without deploying or spending credits")
    release.add_argument("--root",required=True);release.add_argument("--origin",required=True)
    release.add_argument("--cert",required=True);release.add_argument("--key",required=True);release.add_argument("--model",required=True)
    release.add_argument("--port",type=int,default=11434,help="Local Ollama port")
    release.add_argument("--sandbox-image");release.add_argument("--live-browser-image");release.add_argument("--browser-seccomp")
    release.add_argument("--docker-socket",default="/var/run/docker.sock")
    release.add_argument("--oauth-config");release.add_argument("--vault-key")
    release.add_argument("--min-free-gib",type=int,default=2);release.add_argument("--min-cert-days",type=int,default=7)
    from .computer import RUNTIMES
    from .virtual_machine import VM_RUNTIMES
    vm_check = sub.add_parser("vm-check",help="Boot and close two local guests to check VM host readiness")
    vm_check.add_argument("--vm-bundle",required=True)
    vm_check.add_argument("--computer-image",required=True)
    vm_check.add_argument("--computer-runtime",choices=VM_RUNTIMES,default="qemu-kvm")
    release.add_argument("--vm-bundle",help="Protected VM image bundle directory")
    release.add_argument("--require-workers",action="store_true")
    release.add_argument("--computer-image")
    release.add_argument("--computer-runtime",choices=RUNTIMES+VM_RUNTIMES,default="default")
    release.add_argument("--vision-model")
    hosted=sub.add_parser("hosted",help="Start authenticated per-account HTTPS Floki workspace")
    hosted.add_argument("--root",required=True);hosted.add_argument("--origin",required=True)
    hosted.add_argument("--host",default="127.0.0.1");hosted.add_argument("--port",type=int,default=8443)
    hosted.add_argument("--cert",required=True);hosted.add_argument("--key",required=True)
    hosted.add_argument("--oauth-config");hosted.add_argument("--vault-key")
    account=sub.add_parser("account",help="Operator-only account provisioning")
    account.add_argument("--root",required=True);account.add_argument("--origin",required=True)
    account.add_argument("action",choices=["create","disable","enable","password","worker-dir"])
    account.add_argument("username");account.add_argument("--role",choices=["admin","member"],default="member")
    vault=sub.add_parser("vault-key",help="Create an operator-held credential encryption key")
    vault.add_argument("path")
    backup=sub.add_parser("backup",help="Create an encrypted offline Floki data backup")
    backup.add_argument("--root",required=True);backup.add_argument("--output",required=True);backup.add_argument("--key",required=True)
    verify=sub.add_parser("verify-backup",help="Authenticate backup and verify SQLite integrity")
    verify.add_argument("--input",required=True);verify.add_argument("--key",required=True)
    drill=sub.add_parser("restore-drill",help="Exercise recovery in private temporary storage without activating work")
    drill.add_argument("--input",required=True)
    drill.add_argument("--key",required=True)
    drill.add_argument("--scratch",required=True)
    restore=sub.add_parser("restore",help="Restore an authenticated backup to a new root without replaying jobs")
    restore.add_argument("--input",required=True);restore.add_argument("--target",required=True);restore.add_argument("--key",required=True)
    publication = sub.add_parser("draft-pr", help="Review a delivered patch or approve an exact GitHub draft pull request")
    publication.add_argument("--work-dir", default="memory/work")
    publication.add_argument("--job",required=True)
    publication.add_argument("--repo",required=True)
    publication.add_argument("--base",required=True)
    publication.add_argument("--title",required=True)
    publication.add_argument("--approve",help="Exact digest returned by the offline review")
    worker = sub.add_parser("worker", help="Run the independent local work queue service")
    worker.add_argument("--work-dir", default="memory/work")
    worker.add_argument("--concurrency",type=int,default=1,help="Parallel independent jobs (1–4)")
    worker.add_argument("--oauth-config");worker.add_argument("--vault-key")
    worker.add_argument("--model", required=True, help="Installed local Ollama model")
    worker.add_argument("--port", type=int, default=11434, help="Local Ollama HTTP port")
    worker.add_argument("--sandbox-image", help="Trusted locally installed immutable Docker image ID or repository@sha256 digest")
    worker.add_argument("--docker-socket", default="/var/run/docker.sock", help="Explicit local Unix Docker socket")
    worker.add_argument("--vm-bundle",help="Protected VM image bundle directory")
    worker.add_argument("--computer-image",help="Immutable local isolated Linux desktop image ID")
    worker.add_argument("--computer-runtime",choices=RUNTIMES+VM_RUNTIMES,default="default")
    worker.add_argument("--browser-preview", action="store_true", help="Enable offline HTML screenshot tool in a compatible sandbox image")
    worker.add_argument("--research", action="store_true", help="Enable opt-in public HTTPS research; optional NEUROOS_BRAVE_API_KEY")
    worker.add_argument("--browser-seccomp",help="Operator-reviewed deny-default seccomp profile for Chromium user namespaces")
    worker.add_argument("--live-browser-image", help="Trusted locally installed immutable Playwright/Chromium Docker image ID")
    worker.add_argument("--mcp-url",help="Authorized public HTTPS MCP endpoint (stateless 2026-07-28)")
    worker.add_argument("--mcp-tool",action="append",default=[],help="Exact allowed MCP tool name; calls require approval")
    worker.add_argument("--openai-model",action="append",default=[],help="Allow an explicitly selected remote Responses API model; requires OPENAI_API_KEY")
    worker.add_argument("--openai-price",action="append",default=[],help="Operator pricing model:inputUSD:outputUSD per million tokens")
    worker.add_argument("--daily-model-calls",type=int,default=1000,help="Maximum attempted local model calls per workspace per UTC day")
    worker.add_argument("--daily-remote-calls",type=int,default=100,help="Maximum attempted remote model calls per workspace per UTC day")
    worker.add_argument("--daily-remote-usd",help="Required operator-estimated remote spending limit when OpenAI is enabled")
    worker.add_argument("--allow-model", action="append", default=[], help="Additional installed local model permitted for explicit selection")
    worker.add_argument("--vision-model", help="Installed Ollama vision-capable model for attached images and browser screenshots")
    worker.add_argument("--embedding-model", help="Optional installed Ollama embedding model for hybrid memory search")
    worker.add_argument("--github-repo", help="Allow read-only connector for exactly owner/repository")
    worker.add_argument("--github-commit", help="Immutable 40-character Git commit for connector")
    for effort in ("instant", "medium", "high", "extra-high"):
        worker.add_argument(f"--{effort}-model", help="Optional installed model override")
    guard = None
    try:
        args = parser.parse_args(argv)
        if args.command in ("hosted","account","dashboard","worker","draft-pr"):
            from .maintenance import service_guard
            candidate = service_guard(args.root if args.command in ("hosted","account") else args.work_dir)
            candidate.__enter__()
            guard = candidate
        if args.command == "draft-pr":
            from .github_delivery import preview, publish
            from .work_store import WorkStore
            params = (WorkStore(args.work_dir),args.job,args.repo,args.base,args.title)
            result = (preview(*params) if args.approve is None else
                      publish(*params,args.approve,os.environ.get("FLOKI_GITHUB_PUBLISH_TOKEN")))
            print(json.dumps(result,indent=2))
            return 0
        if args.command == "restore-drill":
            from .backup import restore_drill
            print(json.dumps(restore_drill(args.input, args.scratch, args.key),indent=2))
            return 0
        if args.command in ("backup","verify-backup","restore"):
            from .backup import backup, verify, restore
            result = backup(args.root,args.output,args.key) if args.command=="backup" else verify(args.input,args.key) if args.command=="verify-backup" else restore(args.input,args.target,args.key)
            print(json.dumps(result,indent=2))
            return 0
        if args.command == "run":
            return run(args)
        if args.command=="doctor":
            from .doctor import readiness
            checks=readiness(args.port,args.docker_socket);print(json.dumps(checks,indent=2))
            return int((args.require_model and (not checks["ollama"]["available"] or not checks["ollama"]["installed_models"])) or (args.require_docker and not checks["docker"]["available"]) or (args.require_ui and not checks["chromium"]["available"]))
        if args.command=="vm-check":
            from .virtual_machine import configured_computer,verify_host
            config=configured_computer(args.computer_image,args.computer_runtime,args.vm_bundle,None)
            print(json.dumps(verify_host(config),indent=2))
            return 0
        if args.command=="release-check":
            from .release_check import preflight
            report=preflight(root=args.root,origin=args.origin,cert=args.cert,key=args.key,model=args.model,port=args.port,
                             computer_image=args.computer_image,vm_bundle=args.vm_bundle,computer_runtime=args.computer_runtime,vision_model=args.vision_model,
                             sandbox_image=args.sandbox_image,browser_image=args.live_browser_image,docker_socket=args.docker_socket,
                             browser_seccomp=args.browser_seccomp,oauth_config=args.oauth_config,vault_key=args.vault_key,
                             min_free_gib=args.min_free_gib,min_cert_days=args.min_cert_days,require_workers=args.require_workers)
            print(json.dumps(report,indent=2))
            return int(not report["staging_prerequisites_passed"])
        if args.command=="vault-key":
            from .vault import create_key
            create_key(args.path);return 0
        if args.command=="account":
            import getpass
            from .identity import IdentityStore
            identity=IdentityStore(args.root,args.origin)
            if args.action in ("create","password"):
                password=getpass.getpass("Password (12+ characters): ")
                if password!=getpass.getpass("Confirm password: "):raise ValueError("Passwords do not match")
                if args.action=="create":identity.provision(args.username,password,args.role)
                else:identity.rotate_password(args.username,password)
            elif args.action=="worker-dir":print(identity.workspace_path(identity.account(args.username)["id"]))
            else:identity.set_enabled(args.username,args.action=="enable")
            return 0
        if args.command=="hosted":
            import ssl
            from .identity import IdentityStore
            from .server import make_server
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.minimum_version=ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(args.cert,args.key)
            identity=IdentityStore(args.root,args.origin)
            from .oauth import OAuthConfig
            oauth_config=OAuthConfig.load(args.oauth_config) if args.oauth_config else None
            server,_=make_server(args.port,":memory:",identity=identity,host=args.host,tls_context=tls,oauth_config=oauth_config,vault_key=args.vault_key)
            print("Floki authenticated workspace: "+args.origin,flush=True)
            try:server.serve_forever()
            except KeyboardInterrupt:pass
            finally:server.server_close()
            return 0
        if args.command == "worker":
            from .work_runtime import OllamaGateway, serve_worker
            from .work_store import EFFORTS, WorkStore
            overrides = {effort: getattr(args, effort + "_model") for effort in EFFORTS
                         if getattr(args, effort + "_model")}
            from .sandbox import DockerConfig, DockerSandbox
            from .virtual_machine import configured_computer
            computer = configured_computer(args.computer_image,args.computer_runtime,args.vm_bundle,args.docker_socket)
            if args.browser_preview and not args.sandbox_image:
                raise ValueError("--browser-preview requires --sandbox-image")
            sandbox = DockerConfig(args.sandbox_image, args.docker_socket, args.browser_preview) if args.sandbox_image else None
            if sandbox:
                DockerSandbox(sandbox).preflight()
            if args.live_browser_image and not args.research:
                raise ValueError("--live-browser-image requires --research")
            if args.browser_seccomp and not args.live_browser_image:raise ValueError("--browser-seccomp requires --live-browser-image")
            browser = DockerConfig(args.live_browser_image,args.docker_socket,seccomp_profile=args.browser_seccomp) if args.live_browser_image else None
            if browser:
                DockerSandbox(browser).preflight()
            from .personal import EmbeddingGateway
            from .connectors import GitHubReader
            if bool(args.github_repo)!=bool(args.github_commit):
                raise ValueError("Configure both --github-repo and --github-commit")
            connector=GitHubReader(args.github_repo,args.github_commit,os.environ.get("NEUROOS_GITHUB_TOKEN")) if args.github_repo else None
            embedding=EmbeddingGateway(args.embedding_model,args.port) if args.embedding_model else None
            store=WorkStore(args.work_dir)
            if bool(args.oauth_config)!=bool(args.vault_key):raise ValueError("Both OAuth config and vault key required")
            oauth_service=None
            if args.oauth_config:
                from .oauth import OAuthConfig,OAuthService
                from .vault import Vault
                oauth_service=OAuthService(OAuthConfig.load(args.oauth_config),Vault(store.root,args.vault_key))
            from decimal import Decimal,InvalidOperation
            from .quota import ModelBudget
            try:budget=ModelBudget(args.daily_model_calls,args.daily_remote_calls,Decimal(args.daily_remote_usd) if args.daily_remote_usd is not None else None)
            except InvalidOperation:raise ValueError("Invalid daily remote spending limit")
            gateway=OllamaGateway(args.model,overrides,args.port,args.allow_model,args.vision_model)
            if args.openai_model:
                from .cloud_model import ProviderGateway,OpenAITransport
                prices={}
                for item in args.openai_price:
                    try:
                        name,a,b=item.split(":");a,b=Decimal(a),Decimal(b)
                        if name not in args.openai_model or not a.is_finite() or not b.is_finite() or min(a,b)<0:raise ValueError()
                    except (ValueError,InvalidOperation):raise ValueError("Invalid OpenAI model price")
                    prices["openai:"+name]=(a,b)
                if budget.remote_usd is None or set(prices)!={"openai:"+name for name in args.openai_model}:
                    raise ValueError("Configure --daily-remote-usd and --openai-price for every remote model")
                gateway=ProviderGateway(gateway,args.openai_model,OpenAITransport(os.environ.get("OPENAI_API_KEY")),prices)
            mcp_client=None
            if args.mcp_url or args.mcp_tool:
                if not args.mcp_url or not args.mcp_tool:raise ValueError("MCP URL and tool allowlist both required")
                from .mcp_client import MCPClient,MCPTransport
                mcp_client=MCPClient(MCPTransport(args.mcp_url,os.environ.get("NEUROOS_MCP_TOKEN")),args.mcp_tool)
            serve_worker(store, gateway, sandbox,
                         research_enabled=args.research, search_key=os.environ.get("NEUROOS_BRAVE_API_KEY"),browser_config=browser,computer_config=computer,computer_runtime=args.computer_runtime,embedding=embedding,connector=connector,oauth_service=oauth_service,concurrency=args.concurrency,mcp_client=mcp_client,budget=budget)
            return 0
        from .server import serve
        serve(args.port, args.memory, open_browser=not args.no_browser, work_dir=args.work_dir, repo_path=args.repo,private_sites=args.private_site)
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"NeuroOS: {exc}", file=sys.stderr)
        return 2
    finally:
        if guard is not None:
            guard.__exit__(None,None,None)


if __name__ == "__main__":
    raise SystemExit(main())
