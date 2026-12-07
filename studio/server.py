#!/usr/bin/env python3
"""3-Key Studio: build a web app with three keys and a knob.

The O3C is remapped live (RAM only) to F13/F16/F17 for the keys and
F18/F19/F20 for knob left/right/press; the page reads them as keydown events.
Claude asks multiple-choice questions (claude -p, structured output, a small
model, prefetched while you hesitate), then Claude Code writes the app into
studio/projects/<name>/ and the page shows it. The OLED mirrors the question
and the three answers; the LEDs show who is waiting for whom. Every session is
recorded in studio/sessions/ and can be replayed with /?replay=<id> (no API
calls, for demos and screenshots). Ctrl-C restores the keyboard.

  .venv/bin/python studio/server.py        then open http://127.0.0.1:8781
"""
import atexit, json, os, re, shutil, signal, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
import o3c  # noqa: E402

PROJECTS, SESSIONS = ROOT / "projects", ROOT / "sessions"
PORT = int(os.environ.get("STUDIO_PORT", 8781))
ASK_MODEL = os.environ.get("STUDIO_ASK_MODEL", "haiku")
ASK_EFFORT = os.environ.get("STUDIO_ASK_EFFORT", "low")
BUILD_MODEL = os.environ.get("STUDIO_BUILD_MODEL", "sonnet")
BUILD_EFFORT = os.environ.get("STUDIO_BUILD_EFFORT", "medium")
dev_lock = threading.Lock()
pool = ThreadPoolExecutor(max_workers=8)
cache, cache_lock = {}, threading.Lock()

LIGHTS = {"choose": "ffa000", "think": "0030ff", "build": "00c0ff", "done": "00ff30", "error": "ff0000", "idle": "7300ff"}

CONTROLS = """The app is used with a 3-key macropad and a knob, which send these keys:
F13 = key 1, F16 = key 2, F17 = key 3, F18 = knob turned left, F19 = knob turned right.
F20 (knob press) is reserved by the studio: never use it. Also accept 1/2/3 and ArrowLeft/ArrowRight
as the same controls, so it works without the pad. Read e.key (or e.code) in a keydown listener on window."""

ASK_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "description": "the question, one short sentence"},
        "oled": {"type": "string", "description": "the question in at most 19 ASCII characters, for a tiny screen"},
        "options": {
            "type": "array", "minItems": 6, "maxItems": 6,
            "items": {"type": "object", "properties": {
                "label": {"type": "string", "description": "the answer, at most 6 words"},
                "hint": {"type": "string", "description": "what it changes, at most 12 words"},
                "oled": {"type": "string", "description": "the answer in at most 16 ASCII characters"},
                "emoji": {"type": "string", "description": "one emoji that pictures the answer"},
                "colors": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "string"},
                           "description": "two #rrggbb colours that evoke the answer (its palette if it is a look)"}},
                "required": ["label", "hint", "oled", "emoji", "colors"]}},
        "ready": {"type": "boolean", "description": "true when there is enough to build (or rebuild) something good"},
        "spec": {"type": "string", "description": "the app as understood so far, 2-4 sentences"},
        "name": {"type": "string", "description": "a short kebab-case name for the app"},
    },
    "required": ["question", "oled", "options", "ready", "spec", "name"],
}

ASK_SYSTEM = "You are the product partner of 3-Key Studio. Answer only through the structured output."
ASK_PROMPT = """The user builds a small web app with only a 3-key macropad and a knob: they can only pick
among answers you propose. No typing, ever.

Ask ONE multiple-choice question at a time to decide what to build and how. Give exactly 6 answers:
the knob flips between the first three and the last three. Make the answers concrete, distinct and
fun; the first three should be the strongest. Do not offer "other" or "let me type". When unsure what
matters next, ask about what would make the app feel special.

{stage}

{controls}

Choices so far (question -> answer):
{history}
"""

STAGE_NEW = """Stage: discovery. Start from nothing if there is no history: first decide the kind of app
(game, toy, tool, art...), then the core idea, the look, one twist. After 4 to 6 answers, set ready=true
and make the first three answers "Build it now", "One more detail", "Start over" (the last three can refine)."""
STAGE_ITERATE = """Stage: iteration. Version {version} of the app exists and the user has seen it. Ask what to
change next: answers are concrete changes (a feature, a look, a difficulty, a sound...). Set ready=true:
whatever they pick will be built at once. The 6th answer is always "Start a new app"."""

BUILD_PROMPT = """Build this single-page web app in index.html in the current directory (one self-contained
file: inline CSS and JS, no external requests, no build step). It runs inside an iframe.

{spec}

The user's choices, in order:
{history}

{controls}
Make the controls obvious on screen (a small legend: key 1 / key 2 / key 3 / knob). Make it look
polished and alive. Keep it under 600 lines. Do not ask questions; decide. Answer with one line saying
what you built."""

REBUILD_PROMPT = """Change the app in index.html: {change}
Keep everything else working. Same constraints as before. Edit, do not rewrite the whole file.
Answer with one line saying what changed."""

state = {"phase": "idle", "version": 0, "project": None, "session": None, "log": [], "error": None, "rec": None, "history": []}


def device(lines=None, light=None):
    with dev_lock:
        try:
            if lines is not None:
                o3c.screen([l[:20] for l in lines], ["ffd040", "ffffff", "ffffff", "ffffff"])
            if light:
                o3c.light(LIGHTS.get(light, light), 60)
        except Exception as e:  # the studio keeps working without the pad
            print("device:", e, file=sys.stderr)


def claude(args, cwd=None, timeout=600):
    cmd = ["claude", "-p", "--output-format", "json", "--setting-sources", "project"] + args
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        raise RuntimeError((r.stderr or r.stdout)[-400:])


def fmt_history(history):
    return "\n".join(f"- {h['q']} -> {h['a']}" for h in history) or "(none yet)"


def _ask(history, version):
    t = time.time()
    stage = STAGE_ITERATE.format(version=version) if version else STAGE_NEW
    prompt = ASK_PROMPT.format(stage=stage, controls=CONTROLS, history=fmt_history(history))
    out = claude([prompt, "--model", ASK_MODEL, "--effort", ASK_EFFORT, "--no-session-persistence",
                  "--tools", "", "--system-prompt", ASK_SYSTEM, "--json-schema", json.dumps(ASK_SCHEMA)], timeout=120)
    q = out.get("structured_output")
    if not q:
        q = json.loads(re.search(r"\{.*\}", out.get("result", ""), re.S).group(0))
    q["_secs"] = round(time.time() - t, 1)
    return q


def ask_future(history, version):
    key = json.dumps([version, [(h["q"], h["a"]) for h in history]])
    with cache_lock:
        f = cache.get(key)
        if f is None or (f.done() and f.exception()):
            f = cache[key] = pool.submit(_ask, history, version)
        return f


def record(ev):
    if not state["rec"]:
        sid = time.strftime("%Y%m%d-%H%M%S")
        state["rec"] = {"id": sid, "events": []}
    ev["t"] = round(time.time(), 2)
    state["rec"]["events"].append(ev)
    SESSIONS.mkdir(exist_ok=True)
    (SESSIONS / f"{state['rec']['id']}.json").write_text(json.dumps(state["rec"], indent=1))


def build(history, spec, name, change=None):
    state.update(phase="building", error=None)
    device([f"BUILDING v{state['version'] + 1}", "Claude Code is", "writing your app", "..."], "build")
    t = time.time()
    try:
        common = ["--model", BUILD_MODEL, "--effort", BUILD_EFFORT, "--allowedTools", "Read,Write,Edit",
                  "--permission-mode", "acceptEdits"]
        if change and state["session"]:
            d = Path(state["project"])
            out = claude([REBUILD_PROMPT.format(change=change), "--resume", state["session"]] + common, cwd=d)
        else:
            slug = re.sub(r"[^a-z0-9-]", "", name.lower())[:40] or "app"
            d = PROJECTS / f"{time.strftime('%Y%m%d-%H%M')}-{slug}"
            d.mkdir(parents=True, exist_ok=True)
            out = claude([BUILD_PROMPT.format(spec=spec, history=fmt_history(history), controls=CONTROLS)] + common, cwd=d)
            state.update(project=str(d), session=out.get("session_id"))
        if not (d / "index.html").exists():
            raise RuntimeError("no index.html written: " + out.get("result", "")[:200])
        state["version"] += 1
        v = state["version"]
        entry = {"v": v, "said": out.get("result", "").strip()[:300], "cost": out.get("total_cost_usd"),
                 "secs": round(time.time() - t), "model": BUILD_MODEL}
        state["log"].append(entry)
        if state["rec"]:  # keep each version for replays
            snap = SESSIONS / state["rec"]["id"]
            snap.mkdir(parents=True, exist_ok=True)
            shutil.copy(d / "index.html", snap / f"v{v}.html")
        record({"type": "built", **entry})
        state["phase"] = "done"
        ask_future(history, v)  # the "what next?" question is ready when the app appears
        device([f"v{v} READY", "1/2/3 = next step", "knob = more", "press = try it"], "done")
    except Exception as e:
        state.update(phase="error", error=str(e)[:400])
        device(["BUILD FAILED", "see the screen", "", ""], "error")


def file_response(path: Path):
    ctype = {".html": "text/html; charset=utf-8", ".json": "application/json", ".png": "image/png"}.get(path.suffix, "application/octet-stream")
    return path.read_bytes(), ctype


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _static(self, base: Path, rel: str):
        f = (base / rel.split("?")[0]).resolve()
        if f.is_file() and str(f).startswith(str(base.resolve())):
            return self._send(200, *file_response(f))
        return self._send(404, {"error": "not found"})

    def do_GET(self):
        p = self.path
        if p == "/" or p.startswith("/?") or p.startswith("/index.html"):
            return self._send(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
        if p.startswith("/api/state"):
            s = {k: v for k, v in state.items() if k != "rec"}
            s["project"] = Path(state["project"]).name if state["project"] else None
            s["rec"] = state["rec"]["id"] if state["rec"] else None
            return self._send(200, s)
        if p.startswith("/api/sessions"):
            return self._send(200, sorted((f.stem for f in SESSIONS.glob("*.json")), reverse=True) if SESSIONS.exists() else [])
        if p.startswith("/app/") and state["project"]:
            return self._static(Path(state["project"]), p[5:])
        if p.startswith("/sessions/"):
            return self._static(SESSIONS, p[10:])
        self._send(404, {"error": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        try:
            if self.path == "/api/ask":
                history = body.get("history", [])
                state["history"] = history
                f = ask_future(history, state["version"])
                if not f.done():
                    device(["Claude is thinking", "", "", ""], "think")
                q = f.result()
                o = q["options"]
                device([q["oled"]] + [f"{i + 1} {o[i]['oled']}" for i in range(3)], "choose")
                record({"type": "question", "q": q, "history_len": len(history)})
                return self._send(200, q)
            if self.path == "/api/prefetch":  # the answers on screen: get their next question ready
                if state["version"] == 0:
                    for a in body.get("answers", []):
                        if not re.search(r"build|start (over|a new)", a, re.I):
                            ask_future(body.get("history", []) + [{"q": body.get("q", ""), "a": a}], 0)
                return self._send(200, {"ok": True})
            if self.path == "/api/event":
                record(body)
                return self._send(200, {"ok": True})
            if self.path == "/api/screen":
                device(body.get("lines"), body.get("light"))
                return self._send(200, {"ok": True})
            if self.path == "/api/build":
                if state["phase"] == "building":
                    return self._send(409, {"error": "already building"})
                state["history"] = body.get("history", [])
                record({"type": "build", "change": body.get("change"), "spec": body.get("spec")})
                threading.Thread(target=build, daemon=True, args=(
                    body.get("history", []), body.get("spec", ""), body.get("name", "app"), body.get("change"))).start()
                return self._send(200, {"ok": True})
            if self.path == "/api/reset":
                state.update(phase="idle", version=0, project=None, session=None, log=[], error=None, rec=None, history=[])
                return self._send(200, {"ok": True})
        except Exception as e:
            device(["ERROR", str(e)[:20], "", ""], "error")
            return self._send(500, {"error": str(e)[:400]})
        self._send(404, {"error": "not found"})


def main():
    try:
        with dev_lock:
            o3c.studio_keys()
        device(["3-KEY STUDIO", "press any key", "to start", ""], "idle")
        atexit.register(lambda: o3c.restore_all())
        print("pad remapped: keys F13/F16/F17, knob F18/F19/F20 (restored on exit)")
    except Exception as e:
        print("no pad, keyboard fallback only:", e)
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))  # so atexit restores the pad
    ask_future([], 0)  # the first question is ready before anyone presses a key
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"3-Key Studio on http://127.0.0.1:{PORT}  (ask: {ASK_MODEL}/{ASK_EFFORT}, build: {BUILD_MODEL}/{BUILD_EFFORT})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
