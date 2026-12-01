"""Narrated demo of the durable refund agents (python -u demo/scenes.py -> demo/demo.mp4).

Needs: Chrome with --remote-debugging-port=9222 on the DemoProfile, Windows kubectl + Git Bash (drills), gcloud,
DEMO_EXTRA_PATH with ffmpeg, optional DEMO_CI_URL.
Precaptured (replayed in a terminal): the agent cards and the 401/403 checks. Live: the desk (an automatic refund, a large
refund that waits for a person), the kill drill on a live case, the Temporal Web UI.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from recorder import Demo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROJECT = "bj-ai-platform"
DOMAIN = "jainosoft.com"
DESK = f"https://refunds.{DOMAIN}"
TUI = f"https://temporal.{DOMAIN}"
CDP_URL = os.environ.get("DEMO_CDP_URL", "http://127.0.0.1:9222")
CI_URL = os.environ.get("DEMO_CI_URL", "")
CTX = "gke_bj-ai-platform_us-central1_ai-platform"
GIT_BASH = "C:/Program Files/Git/bin/bash.exe"

for p in os.environ.get("DEMO_EXTRA_PATH", "").split(os.pathsep):
    if p:
        os.environ["PATH"] = p + os.pathsep + os.environ["PATH"]
os.chdir(ROOT)
ENV = {**os.environ, "PY": "python", "KCTX": CTX, "PYTHONIOENCODING": "utf-8"}


def gbash(cmd: str, timeout: int = 600) -> str:
    try:
        r = subprocess.run([GIT_BASH, "-c", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=ROOT, env=ENV)
        return (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return "(timed out)"


def secrets() -> dict:
    out = subprocess.run(f"gcloud secrets versions access latest --secret platform-secrets --project {PROJECT}", shell=True,
                         capture_output=True, text=True).stdout
    return json.loads(out[out.index("{"):])


def cdp_available() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(CDP_URL + "/json/version", timeout=2):
            return True
    except Exception:
        return False


async def type_cmd(page, cmd: str, type_delay: int = 7, chunk: int = 4) -> None:
    await page.evaluate("(c) => window.__prompt(c)", "")
    for i in range(0, len(cmd), chunk):
        await page.evaluate("(c) => window.__type(c)", cmd[i:i + chunk])
        await asyncio.sleep(type_delay * chunk / 1000)


async def replay(page, steps, spread: float, type_delay: int = 5, hold: float = 2.0) -> None:
    n = max(len(steps), 1)
    pause = max(0.4, min(3.0, spread / n / 2))
    for cmd, out in steps:
        await type_cmd(page, cmd, type_delay)
        await asyncio.sleep(pause)
        await page.evaluate("(o) => window.__output(o)", out)
        await asyncio.sleep(pause)
    await asyncio.sleep(hold)


NUDGE = ("() => { let d = document.getElementById('demo-nudge'); if (!d) { d = document.createElement('div'); d.id = 'demo-nudge';"
         " d.style.cssText = 'position:fixed;left:0;top:0;width:2px;height:2px;z-index:9999;background:#070b16;'; document.body.appendChild(d); }"
         " d.style.background = d.style.background === 'rgb(7, 11, 22)' ? 'rgb(7, 11, 23)' : 'rgb(7, 11, 22)'; return d.style.background; }")

NARRATION = {
    "arch": (
        "Project five of the series: durable agents. A customer refund is a Temporal workflow. It hands the work to four agents that speak the A2A protocol: "
        "triage, ledger, policy and comms. They run on the platform from the earlier projects: the MCP gateway for data, the LLM door for models, Presidio "
        "for personal data. Large refunds wait for a person on a durable timer. The refund itself is an activity that heartbeats and is idempotent, so a "
        "worker can die at any step and the money still moves exactly once."
    ),
    "agents": (
        "Each agent publishes an A2A agent card that declares a bearer token scheme. The SDK declares it but does not enforce it, so each agent checks the "
        "Keycloak token itself. No token: four oh one. A valid token without the orchestrator role: four oh three. And a network policy lets only the "
        "Temporal workers open a connection."
    ),
    "auto": (
        "On the refund desk, a customer says order eighty one arrived with a cracked screen. Opening the case starts a workflow. Triage masks the email before "
        "the model sees it and classifies the request as damaged. The ledger agent reads the order through the MCP gateway. Policy is code: within thirty days "
        "and under five thousand dollars, so it approves, and the model only writes the explanation. The refund is paid, and comms drafts the reply. The "
        "workflow puts the customer's name back in; no model ever saw it."
    ),
    "human": (
        "Order four seventy seven is over nine thousand dollars. Policy says a person must decide. The workflow parks on a durable timer. Nothing is held in "
        "a worker's memory, and every minute a reminder is recorded. Alice, an admin, reads the reasons and approves. That approval is a signal into the "
        "workflow, which picks up exactly where it stopped."
    ),
    "kill": (
        "Now the failure that matters. A new case is auto approved, and the payment provider is slow. The moment the refund row is written, the money has "
        "moved, the drill force deletes the worker that wrote it. No graceful shutdown. Temporal misses the heartbeats and, after eight seconds, retries the "
        "activity on the other worker. The retry finds the row for this case and returns it instead of paying again. One refund, two attempts, and the "
        "workflow finishes as if nothing happened."
    ),
    "temporal": (
        "Temporal's own Web UI, behind the same Keycloak sign-in, shows the timeline: each A2A call as an activity, the timer and the reminder, the signal, "
        "the refund, and every event that a new worker replays to carry on."
    ),
    "wrap": (
        "In the repository: the workflow and its time skipping tests, the agents and the A2A kit, the desk, the Helm values, the kill drill, and the lessons, "
        "including a self call in Temporal's frontend that timed out through its own service. The pattern: durable steps, idempotent side effects, rules for "
        "money and models for words. Next in the series: voice. Thanks for watching."
    ),
}


async def keycloak_signin(tab, start_url: str, ready_sel: str, password: str) -> None:
    await tab.goto(start_url, wait_until="load", timeout=90000)
    try:
        await tab.locator("#username").or_(tab.locator(ready_sel)).first.wait_for(timeout=90000)
        if await tab.locator("#username").count():
            await tab.fill("#username", "alice")
            await tab.fill("#password", password)
            await tab.click("#kc-login")
        await tab.wait_for_selector(ready_sel, timeout=60000)
    except Exception as exc:
        print("  ! sign-in", start_url, type(exc).__name__)


async def api(tab, path: str, body: dict | None = None):
    return await tab.evaluate(
        "async ([p, b]) => { const r = await fetch(p, b ? {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(b)} : {cache: 'no-store'}); return r.ok ? await r.json() : null; }",
        [path, body])


async def wait_case(tab, wid: str, until, timeout: float = 240) -> dict:
    t0 = time.time()
    d: dict = {}
    while time.time() - t0 < timeout:
        d = await api(tab, f"/api/cases/{wid}") or {}
        if d and until(d):
            return d
        await asyncio.sleep(1.5)
    print("  ! wait_case timeout", wid, d.get("state", {}).get("stage"))
    return d


async def main() -> None:
    if not cdp_available():
        sys.exit("needs Chrome with --remote-debugging-port=9222 (DemoProfile)")
    demo = Demo(out_dir=HERE, cdp_url=CDP_URL, max_silence=5.0, tail=4.0)
    await demo.prepare(*NARRATION.values())
    alen = {k: (await demo._tts(v))[1] for k, v in NARRATION.items()}
    sec = secrets()
    measured: dict[str, str] = {}

    # ---- precapture: cards and the token checks ----
    card = gbash("W=$(kubectl --context $KCTX -n refunds get pod -l app=worker -o jsonpath='{.items[0].metadata.name}'); "
                 "kubectl --context $KCTX -n refunds exec $W -- python -c \"import httpx, json; c = httpx.get('http://policy-agent.refunds.svc.cluster.local:8080/.well-known/agent-card.json').json(); "
                 "print(json.dumps({k: c[k] for k in ('name', 'description', 'supportedInterfaces', 'skills', 'securitySchemes', 'securityRequirements') if k in c}, indent=1))\"")
    smoke = "\n".join(l for l in gbash("bash smoke.sh").splitlines() if "a2a:" in l or "network:" in l or "temporal:" in l)
    print(smoke)

    page = await demo.start()
    desk = await demo.new_tab(f"{DESK}/")
    await keycloak_signin(desk, f"{DESK}/login", "text=New refund case", sec["ALICE_PASSWORD"])
    tui = await demo.new_tab(f"{TUI}/")
    await tui.emulate_media(color_scheme="dark")
    await tui.goto(f"{TUI}/auth/sso?returnUrl=/namespaces/refunds/workflows", wait_until="load")
    await asyncio.sleep(6)
    ci_tab = await demo.new_tab(CI_URL) if CI_URL else None
    if ci_tab is not None:
        await ci_tab.emulate_media(color_scheme="dark")
        await ci_tab.reload(wait_until="load")
    await demo.capture(page)

    async def show_arch() -> None:
        await demo.capture(page)
        await page.goto((ROOT / "docs" / "architecture.html").as_uri(), wait_until="commit")
        await page.wait_for_selector(".wrap", timeout=15000)
        if measured:
            order = ["auto", "human", "kill", "auth", "cost"]
            await page.evaluate("(m) => m.forEach((t,i) => { const el = document.getElementById('m'+(i+1)); if (el && t) el.textContent = t; })", [measured.get(k, "") for k in order])
        await page.evaluate("() => { document.body.style.zoom = '1.27'; }")
        for _ in range(4):
            await page.evaluate(NUDGE)
            await asyncio.sleep(0.6)

    # ---- 1 architecture ----
    await show_arch()

    async def s1():
        for _ in range(int(alen["arch"] / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Architecture", NARRATION["arch"], s1)

    # ---- 2 A2A agents (replayed) ----
    await demo.capture(page)
    await demo.terminal("A2A agents: cards and the token check", [])
    await asyncio.sleep(0.5)

    async def s2():
        await replay(page, [("curl policy-agent/.well-known/agent-card.json", card), ("./smoke.sh   # agents, tokens, network policy", smoke)],
                     spread=alen["agents"] * 0.6, hold=2.0)
    await demo.scene("A2A agents", NARRATION["agents"], s2, hold=0.6)

    # ---- 3 an automatic refund on the desk ----
    await desk.goto(f"{DESK}/", wait_until="load")
    await desk.wait_for_selector("text=New refund case", timeout=30000)

    async def s3():
        await demo.capture(desk)
        await asyncio.sleep(1.5)
        await desk.get_by_role("button", name="Damaged, small order").click()
        await desk.fill("input >> nth=2", "6")
        await asyncio.sleep(1.0)
        await desk.get_by_role("button", name="Open case").click()
        await desk.wait_for_url(re.compile(r"/cases/refund-"), timeout=30000)
        wid = desk.url.rsplit("/", 1)[-1]
        d = await wait_case(desk, wid, lambda d: d["status"] != "RUNNING")
        await asyncio.sleep(2.0)
        await desk.mouse.wheel(0, 700)
        await asyncio.sleep(max(2.0, alen["auto"] * 0.15))
        await desk.mouse.wheel(0, -700)
        if d.get("started") and d.get("closed"):
            from datetime import datetime
            ts = lambda s: datetime.fromisoformat(s).timestamp()
            calls = sum(1 for s in d["state"]["steps"] if s["result"].get("agent"))
            measured["auto"] = f"auto-approved case: {calls} A2A calls → refunded and replied in {ts(d['closed']) - ts(d['started']):.0f} s"
    await demo.scene("An automatic refund", NARRATION["auto"], s3, hold=0.6)

    # ---- 4 a large refund waits for a person ----
    big: dict = {}

    async def s4():
        await demo.capture(desk)
        await desk.get_by_role("button", name="Refund desk").click()
        await desk.wait_for_selector("text=New refund case", timeout=30000)
        await asyncio.sleep(1.0)
        await desk.get_by_role("button", name="Not delivered, large order").click()
        await desk.fill("input >> nth=2", "8")
        await desk.fill("input >> nth=3", "1")
        await asyncio.sleep(0.8)
        await desk.get_by_role("button", name="Open case").click()
        await desk.wait_for_url(re.compile(r"/cases/refund-"), timeout=30000)
        wid = desk.url.rsplit("/", 1)[-1]
        big["wid"] = wid
        await wait_case(desk, wid, lambda d: d["state"]["stage"] == "awaiting_approval")
        await wait_case(desk, wid, lambda d: any(s["step"] == "reminder" for s in d["state"]["steps"]), timeout=120)
        await asyncio.sleep(2.0)
        await desk.locator("input[placeholder='note (optional)']").click()
        await desk.keyboard.type("checked with the courier: never delivered", delay=28)
        await asyncio.sleep(0.6)
        await desk.get_by_role("button", name="Approve").click()
        d = await wait_case(desk, wid, lambda d: d["status"] != "RUNNING")
        await asyncio.sleep(2.0)
        await desk.mouse.wheel(0, 900)
        await asyncio.sleep(2.5)
        await desk.mouse.wheel(0, -900)
        rem = sum(1 for s in d["state"]["steps"] if s["step"] == "reminder")
        amt = (d["state"]["result"].get("refund") or {}).get("amount", 0)
        measured["human"] = f"large case (${amt:,.2f}): parked on a durable timer, {rem} reminder{'s' if rem != 1 else ''}, approved by a person → refunded"
    await demo.scene("A person decides", NARRATION["human"], s4, hold=0.6)

    # ---- 5 kill the paying worker ----
    out_lines: list[str] = []

    def run_drill():
        p = subprocess.Popen([GIT_BASH, "-c", "PAY_S=24 bash drills/kill-worker.sh 81"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", cwd=ROOT, env=ENV)
        for line in p.stdout:
            out_lines.append(line.rstrip())
        p.wait()

    async def s5():
        th = threading.Thread(target=run_drill, daemon=True)
        t0 = time.time()
        th.start()
        wid = None
        while time.time() - t0 < 60 and not wid:
            for l in out_lines:
                m = re.search(r"start (refund-\S+)", l)
                if m:
                    wid = m.group(1)
            await asyncio.sleep(0.5)
        await desk.evaluate("(w) => { window.history.pushState({}, '', '/cases/' + w); window.dispatchEvent(new PopStateEvent('popstate')); }", wid)
        await desk.wait_for_selector("text=Money ledger", timeout=30000)
        await demo.capture(desk)
        while th.is_alive() and time.time() - t0 < 300:
            await asyncio.sleep(1.0)
        await asyncio.sleep(3.0)
        await desk.mouse.wheel(0, 500)
        await asyncio.sleep(3.0)
        await desk.mouse.wheel(0, -500)
        big["kill"] = wid
        print("\n".join(out_lines))
        txt = "\n".join(out_lines)
        kt = re.search(r"\[(\d+)s\] refund row written", txt)
        dt = re.search(r"\[(\d+)s\] workflow status: WORKFLOW_EXECUTION_STATUS_COMPLETED", txt)
        if "PASS" in txt and kt and dt:
            measured["kill"] = f"worker killed after the money moved → finished on the other worker {int(dt.group(1)) - int(kt.group(1))} s later · 1 refund row, the retry said \"already refunded\""
    await demo.scene("Kill the paying worker", NARRATION["kill"], s5, hold=0.6)

    # ---- 6 Temporal Web UI ----
    wid6 = big.get("wid") or big.get("kill")
    await tui.goto(f"{TUI}/namespaces/refunds/workflows/{wid6}", wait_until="load")
    try:
        await tui.wait_for_selector("text=Timeline", timeout=60000)
        await asyncio.sleep(3.0)
    except Exception:
        print("  ! temporal ui slow")

    async def s6():
        await demo.capture(tui)
        await asyncio.sleep(alen["temporal"] * 0.45)
        try:
            await tui.get_by_text("Event History", exact=False).first.click()
        except Exception:
            pass
        await asyncio.sleep(alen["temporal"] * 0.35)
    await demo.scene("Temporal Web UI", NARRATION["temporal"], s6, hold=0.6)

    measured["auth"] = "agents: 401 without a token · 403 with the wrong role · NetworkPolicy blocks other pods"
    measured["cost"] = "models: ~3 calls a case through the LLM door (gemini-3.5-flash / flash-lite); rules decide the money"

    # ---- 7 wrap ----
    await show_arch()

    async def s7():
        if ci_tab is not None:
            await demo.capture(ci_tab)
            await asyncio.sleep(alen["wrap"] * 0.35)
            await demo.capture(page)
        for _ in range(int(alen["wrap"] * 0.6 / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Wrap-up", NARRATION["wrap"], s7, hold=1.5)

    (HERE / "measured.json").write_text(json.dumps(measured, indent=1, ensure_ascii=False), encoding="utf-8")
    print("measured:", json.dumps(measured, indent=1, ensure_ascii=False))
    await demo.finish("demo")


if __name__ == "__main__":
    asyncio.run(main())
