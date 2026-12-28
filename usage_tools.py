"""Aggregate completed tool events locally. Never keep arguments or result bodies."""

from pathlib import Path
import collections
import sqlite3
import datetime as dt
import json
import shlex
import re
import bisect
import metrics

SKILLS = {
    "test-driven-development": "TDD",
    "debugging-and-error-recovery": "Диагностика",
    "code-review-and-quality": "Ревью кода",
}
PLUGINS = ["AgentBridge", "Graphify", "Context Mode", *SKILLS.values()]


def size(obj):
    if isinstance(obj, str):
        return len(obj.encode())
    if isinstance(obj, list):
        return sum(size(v) for v in obj)
    if isinstance(obj, dict):
        return size(obj.get("text", ""))
    return 0


def command(s):
    if (
        not s
        or len(s) > 1500
        or any(c in s for c in ("\n", ";", "&&", "||", "|", "`", "$("))
    ):
        return
    try:
        a = shlex.split(s)
    except ValueError:
        return
    if not a:
        return
    name = Path(a[0]).name
    if name in ("cat", "head", "sed", "tail", "less", "more"):
        if a[-1].endswith("/SKILL.md") and sum(x.endswith(".md") for x in a) == 1:
            k = Path(a[-1]).parent.name
            if not re.fullmatch("[a-zA-Z0-9._-]+", k):
                return
            return SKILLS.get(k, "Навык · " + k[:55]), "SKILL.md"
    if name == "agentbridge":
        ops = {
            "context",
            "sync",
            "status",
            "stats",
            "sessions",
            "timeline",
            "search",
            "finish",
            "memory",
            "checkpoint",
            "handoff",
            "tasks",
            "projects",
            "doctor",
            "init",
            "integrations",
        }
        op = next((x for x in a[1:] if x in ops), None)
        if op:
            return "AgentBridge", op + (" · since" if "--since" in a else "")
    if name == "graphify" and len(a) > 1 and re.fullmatch("[a-z-]+", a[1]):
        return "Graphify", a[1]
    if name == "context-mode" and len(a) > 1 and a[1] in ("stats", "doctor", "search"):
        return "Context Mode", a[1]


def parse(i):
    if i.get("type") == "McpToolCall":
        srv = i.get("server", "")
        name = {
            "agentbridge": "AgentBridge",
            "context_mode": "Context Mode",
            "context-mode": "Context Mode",
            "graphify": "Graphify",
        }.get(srv)
        name = name or i.get("appName") or (i.get("pluginId") or srv).split("@")[0]
        if not name:
            return
        op = i.get("tool") or "MCP"
        args = i.get("arguments")
        if name == "AgentBridge" and isinstance(args, dict) and args.get("since"):
            op += " · since"
        result = i.get("result") or {}
        if not isinstance(result, dict):
            result = {"content": result}
        n = size(result.get("content"))
        if not n and result.get("structuredContent") is not None:
            n = len(
                json.dumps(result["structuredContent"], ensure_ascii=False).encode()
            )
        return (
            name,
            op,
            n,
            int(i.get("status") == "failed" or bool(result.get("isError"))),
        )
    if i.get("type") == "CommandExecution":
        cmd = i.get("command") or []
        if not cmd:
            return
        s = (
            cmd
            if isinstance(cmd, str)
            else cmd[-1]
            if len(cmd) >= 3 and cmd[-2] in ["-c", "-lc"]
            else shlex.join(cmd)
        )
        hit = command(s)
        if (
            not hit
            and isinstance(s, str)
            and re.fullmatch(r"cd [^;&|\n]+ && (?:graphify|agentbridge) [^;&|\n]+", s)
        ):
            hit = command(s.split(" && ", 1)[1])
        if hit:
            return (
                *hit,
                size(i.get("aggregated_output")),
                int(i.get("exit_code") not in (0, None)),
            )


def codex(base, home, records):
    fstate = base / "plugin-state.json"
    state = json.loads(fstate.read_text()) if fstate.exists() else {}
    for folder in ("sessions", "archived_sessions"):
        for f in (home / folder).rglob("*.jsonl"):
            rec = records.get(f.stem)
            if not rec:
                continue
            r = state.setdefault(f.stem, {"pos": 0, "items": []})
            end = rec["pos"]
            if r["pos"] == end:
                continue
            if r["pos"] > end:
                r.update(pos=0, items=[])
            with f.open("rb") as src:
                src.seek(r["pos"])
                while r["pos"] < end:
                    line = src.readline()
                    if not line.endswith(b"\n"):
                        break
                    r["pos"] += len(line)
                    if b'"item_completed"' not in line[:210] or not (
                        b'"McpToolCall"' in line[:650]
                        or b'"CommandExecution"' in line[:650]
                    ):
                        continue
                    try:
                        event = json.loads(line)
                        if event["type"] != "event_msg" or (
                            rec["child"] and event["timestamp"] < rec["start"]
                        ):
                            continue
                        hit = parse(event["payload"]["item"])
                        if hit:
                            r["items"].append(
                                [
                                    int(
                                        dt.datetime.fromisoformat(
                                            event["timestamp"]
                                        ).timestamp()
                                    ),
                                    *hit,
                                ]
                            )
                    except (ValueError, TypeError, KeyError):
                        continue
    return state


def opencode(dbpath, records):
    db = sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True, timeout=4)
    seen = collections.defaultdict(list)
    try:
        for sid, ts, raw in db.execute(
            "select session_id,time_created,data from session_part where type='tool'"
        ):
            if sid not in records:
                continue
            obj = json.loads(raw)
            name = obj.get("name") or ""
            state = obj.get("state") or {}
            args = state.get("input") or {}
            if not isinstance(args, dict):
                continue
            hit = None
            if name == "shell":
                hit = command(args.get("command"))
            elif name == "skill":
                k = str(args.get("id", ""))[:60]
                hit = SKILLS.get(k, "Навык · " + k), "skill"
            elif name.startswith("agentbridge_"):
                hit = "AgentBridge", name[12:]
            elif name.startswith(("ctx_", "context_mode_")):
                hit = "Context Mode", name
            elif name.startswith("graphify_"):
                hit = "Graphify", name
            if hit and state.get("status") in ["completed", "error", "failed"]:
                seen[sid].append(
                    [
                        ts // 1000,
                        *hit,
                        size(state.get("content")),
                        int(state.get("status") != "completed"),
                    ]
                )
        return seen
    finally:
        db.close()


def cmstats(home):
    result = []
    for f in (home / "context-mode/data").glob("projects/*/context.db"):
        db = sqlite3.connect(f.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            for ts, ws, tool, n, z in db.execute(
                "select created_at,worktree,tool,sandbox_bytes,returned_bytes from events where agent='codex' and ok=1 and tool in ('ctx_batch','ctx_index','ctx_search','ctx_resume','ctx_stats')"
            ):
                result.append(
                    [ts // 1000, metrics.project(ws or ""), tool, n or 0, z or 0]
                )
        finally:
            db.close()
    return result


def build(base, home, data, save, dump, warn, dbpath):
    state = codex(base, home, data["Codex"])
    save(base / "plugin-state.json", dump(state))
    oc = {}
    cm = []
    try:
        if dbpath.is_file():
            oc = opencode(dbpath, data["OpenCode"])
    except (sqlite3.Error, ValueError, TypeError):
        warn.append("Статистика инструментов OpenCode неполна.")
    try:
        cm = cmstats(home)
    except sqlite3.Error:
        warn.append("Статистика Context Mode временно недоступна.")
    rows = []
    for source, records in data.items():
        for key, r in records.items():
            items = (
                state.get(key, {}).get("items", [])
                if source == "Codex"
                else oc.get(key, [])
            )
            if not items:
                continue
            calls = sorted(r["calls"], key=lambda x: x[0])
            times = [c[0] for c in calls]
            indexes = [bisect.bisect_left(times, i[0]) for i in items]
            freq = collections.Counter(indexes)
            for (t, name, op, n, failed), idx in zip(items, indexes):
                model = "Не указана"
                fresh = amount = None
                if idx < len(times) and times[idx] - t <= 120:
                    _, model, x, y, z, *_ = calls[idx]
                    if freq[idx] == 1 and source == "Codex":
                        fresh = x
                        amount = metrics.cost(model, x, 0, 0)
                rows.append(
                    [t, r["project"], source, name, op, n, failed, model, fresh, amount]
                )
    rows = [r for r in rows if not r[3].startswith("Навык · {")]
    return rows, cm, PLUGINS
