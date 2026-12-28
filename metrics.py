import datetime as dt
import json
import sqlite3
from pathlib import Path

RATES = {
    "gpt-6.3-astra": [200, 10, 1000],
    "gpt-6.2-astra": [200, 10, 1000],
    "gpt-6.1-sol": [50, 2.5, 250],
    "gpt-6.2-sol": [50, 2.5, 250],
    "gpt-6-luna": [2.5, 0.25, 12.5],
    "gpt-6-astra": [250, 25, 1250],
    "gpt-6-sol": [50, 5, 250],
    "gpt-6.1-terra": [25, 1.25, 125],
}


def cost(m, x, y, z):
    if m in RATES:
        return sum(a * b for a, b in zip(RATES[m], (x, y, z))) / 1e6


def project(path):
    return Path(path).name or "Без проекта"


import hashlib
import re


def command_ids(record):
    # Assign anonymous session-local ordinals. Never export command fingerprints.
    ids = {}
    return [[ts, model, ids.setdefault(key, len(ids)), log]
            for ts, model, key, log in record.get("commands", [])]


def action_label(action):
    """Show command shapes only. Exclude arguments, paths, prompts and code."""
    import shlex
    if action.get("tool_name") and action.get("server"):
        names = [str(action[k]) for k in ("server","tool_name")]
        return "MCP · " + " / ".join(n if re.fullmatch(r"[a-zA-Z0-9._-]{1,70}",n) else "…" for n in names)
    if action.get("original_command"):
        return "write_stdin · " + (action_label({"command":action["original_command"]}) or "…")
    cmd = action.get("command")
    if not cmd:
        return None
    if isinstance(cmd, list):
        if not all(isinstance(s, str) for s in cmd):
            return None
        cmd = cmd[-1] if len(cmd) >= 3 and cmd[-2] in ("-c", "-lc") else shlex.join(cmd)
    if not isinstance(cmd, str) or not cmd.strip():
        return None
    labels = []
    for segment in re.split(r"&&|\|\||[;|\n]", cmd.split("<<", 1)[0][:4096]):
        try:
            a = shlex.split(segment.lstrip(" ("))
        except ValueError:
            continue
        while a and (re.match(r"^\w+=", a[0]) or a[0] in ("sudo", "env", "command", "exec")):
            a.pop(0)
        if not a:
            continue
        name = Path(a[0]).name
        if name in ("git", "gh"):
            verbs = "add push pull status diff commit fetch clone checkout switch restore log branch remote tag show merge rebase rev-parse ls-remote config worktree api repo pr auth".split()
            name += " " + next((w for w in a[1:] if w in verbs), "…")
        elif name in ("python", "python3", "bash", "sh", "node", "zsh"):
            if a[1:3] == ["-m", "esptool"]:
                name += " -m esptool " + next((w for w in a if w in (
                    "read-flash","write-flash","erase-flash","read_flash","write_flash","flash-id","chip-id")), "…")
            elif len(a)>1 and re.fullmatch(r"[a-zA-Z_][\w.-]{0,55}\.(py|sh|js|cjs|mjs)",Path(a[1]).name):
                name += " " + Path(a[1]).name
            else:
                name += " …"
        elif name not in ("kill pkill pgrep ps tail head cat grep rg sed awk curl wget ls find cp mv mkdir rm chmod "
                          "install open osascript defaults launchctl pip pip3 npm npx pnpm yarn brew swift xcodebuild "
                          "cargo go docker make cmake pio lsof ioreg ssh scp rsync unzip tar zip stat du df date sleep cd").split():
            name = "…"
        if not labels or labels[-1] != name:
            labels.append(name)
        if len(labels)>=5:
            labels.append("…")
            break
    return " · ".join(labels) if labels and labels != ["…"] else "Команда shell"


def review_calls(f, record):
    """Match only verified turn usage, preserving the collector's existing totals."""
    mapped, active, actions = {}, None, {}
    pending = False
    usage = []
    first_start = None
    inherited = []
    with f.open("rb") as src:
        while src.tell() < record["pos"]:
            line = src.readline()
            if not line:
                break
            if not any(k in line[:240] for k in (b'"task_started"', b'"task_complete"', b'"turn_aborted"',
                                                 b'"token_usage_record"', b'"message"', b'"token_count"')):
                continue
            try:
                event = json.loads(line)
                p = event["payload"]
                if record["child"] and event["timestamp"] < record["start"]:
                    continue
                kind = p.get("type")
                if event["type"] == "event_msg" and kind in ("task_started","task_complete","turn_aborted"):
                    if kind=="task_started" and first_start is None:
                        first_start = event["timestamp"]
                    active = p.get("turn_id") if kind=="task_started" else None
                    pending = False
                elif kind=="token_count" and first_start is None and record["child"] and not usage:
                    u = (p.get("info") or {}).get("last_token_usage")
                    if u:
                        y = u.get("cached_input_tokens") or 0
                        inherited.append([int(dt.datetime.fromisoformat(event["timestamp"]).timestamp()),
                                          "codex-auto-review",u["input_tokens"]-y,y,u["output_tokens"]])
                elif event["type"] == "token_usage_record":
                    u = p["usage"]
                    y = u.get("cached_input_tokens") or 0
                    tid = p.get("turn_id")
                    usage.append(([u["input_tokens"]-y,y,u["output_tokens"]], tid if tid==active else None))
                elif active and event["type"]=="response_item" and kind=="message" and p.get("role")=="user":
                    for part in p.get("content", []):
                        text = part.get("text","").strip()
                        if pending:
                            pending = False
                            obj = json.loads(text)
                            label = action_label(obj)
                            key = json.dumps([obj.get(k) for k in ("command","cwd","tool","server","tool_name","arguments","original_command","chars")],sort_keys=True).encode()
                            item = [label,hashlib.blake2s(key,digest_size=12).hexdigest()]
                            actions[active] = item if label and active not in actions else None
                        pending = text == "Planned action JSON:"
            except (ValueError,TypeError,KeyError,AttributeError,IndexError):
                pending = False
    calls = [(i,c) for i,c in enumerate(record["calls"]) if c[1]=="codex-auto-review"]
    # A fork can carry a pre-task token_count from the previous review.
    # Drop it only when every remaining call matches a recorded model response.
    if (first_start and usage and inherited and len(calls)==len(record["calls"])
            and len(calls)==len(usage)+len(inherited)
            and [c[:5] for _,c in calls[:len(inherited)]]==inherited
            and all(c[2:5]==u for (_,c),(u,_) in zip(calls[len(inherited):],usage))):
        record["calls"] = record["calls"][len(inherited):]
        calls = list(enumerate(record["calls"]))
    if len(calls) != len(usage):
        return {}
    turns = {}
    for (i,c),(tokens,tid) in zip(calls,usage):
        if c[2:5] != tokens:
            return {}
        if tid:
            mapped[str(i)] = [turns.setdefault(tid,len(turns)),*(actions.get(tid) or [None,None])]
    return mapped


def scan(f,r):
    r = scan_usage(f,r)
    if r.get("review_pos") != r["pos"] and any(c[1]=="codex-auto-review" for c in r["calls"]):
        r["reviews"] = review_calls(f,r)
        r["review_pos"] = r["pos"]
    return r


def review_info(r,index,ids):
    row = r.get("reviews",{}).get(str(index))
    if not row:
        return []
    turn,label,key = row
    return [turn,label,ids.setdefault(key,len(ids)+1) if key else None]


def scan_usage(f, r):
    size = f.stat().st_size
    if "commands" not in r:
        r = {}
    if size == r.get("pos"):
        return r
    with f.open("rb") as src:
        if not r or r["pos"] > size:
            meta = json.loads(next(src))["payload"]
            r = dict(
                id=meta["id"],
                pos=src.tell(),
                calls=[],
                project=project(meta.get("cwd", "")),
                last=None,
                start=meta.get("timestamp", ""),
                child=bool(meta.get("parent_thread_id")),
                model="Не указана",
                limits={},
                points={},
                pending=0,
                compact=0,
            )
            r["commands"] = []
        src.seek(r["pos"])
        for line in src:
            if not line.endswith(b"\n"):
                break
            r["pos"] += len(line)
            head = line[:200]
            if b'"item_completed"' in head and b'"CommandExecution"' in line[:650]:
                try:
                    event = json.loads(line)
                    item = event["payload"]["item"]
                    cmd = item.get("command")
                    if (event["type"] == "event_msg" and item["type"] == "CommandExecution"
                            and cmd and (not r["child"] or event["timestamp"] >= r["start"])):
                        ts = int(dt.datetime.fromisoformat(event["timestamp"]).timestamp())
                        raw = json.dumps(cmd, ensure_ascii=False).encode()
                        key = hashlib.blake2s(raw, digest_size=12).hexdigest()
                        log = bool(re.search(rb'\b(tail|head|grep|rg|cat|sed|awk)\b[^;|&\n]{0,250}\.log\b', raw))
                        r["commands"].append([ts, r["model"], key, log])
                except (KeyError, ValueError, TypeError, AttributeError):
                    pass
                continue
            if b'_call_output"' in head:
                r["pending"] += len(line)
                continue
            if b'"compacted"' in head:
                r["compact"] += 1
            if b'"turn_context"' not in head and b'"token_count"' not in head:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            p = d["payload"]
            stamp = d["timestamp"]
            if r["child"] and stamp < r["start"]:
                continue
            if d["type"] == "turn_context":
                r["model"] = p.get("model") or "Не указана"
                continue
            if p.get("type") != "token_count" or d["type"] != "event_msg":
                continue
            ts = int(dt.datetime.fromisoformat(stamp).timestamp())
            lim = p.get("rate_limits") or {}
            if lim.get("limit_id") == "codex" and not r["child"]:
                for k in ("primary", "secondary"):
                    w = lim.get(k) or {}
                    if w.get("window_minutes") and w.get("used_percent") is not None:
                        key = str(w["window_minutes"])
                        point = [ts, w["used_percent"], w.get("resets_at")]
                        r["limits"][key] = point
                        r["points"].setdefault(key, []).append(point)
            info = p.get("info") or {}
            u = info.get("last_token_usage") or {}
            total = (info.get("total_token_usage") or {}).get("total_tokens")
            if not u or not total or total == r["last"]:
                continue
            r["last"] = total
            y = u.get("cached_input_tokens") or 0
            r["calls"].append(
                [
                    ts,
                    r["model"],
                    u["input_tokens"] - y,
                    y,
                    u["output_tokens"],
                    r["pending"],
                    r["compact"],
                ]
            )
            r["pending"] = r["compact"] = 0
    return r


def open_calls(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=4)
    try:
        db.execute("pragma query_only=ON")
        db.execute("begin")
        tables = {
            t
            for (t,) in db.execute("select name from sqlite_master where type='table'")
        }
        queries = []
        if {"session_message", "session_v2"} <= tables:
            queries.append(
                """select m.id,m.session_id,s.directory,m.time_created,json_extract(m.data,'$.tokens'),json_extract(m.data,'$.model.id') from session_message m join session_v2 s on m.session_id=s.id where m.type in ('assistant','compaction')"""
            )
        if {"message", "session"} <= tables:
            queries.append(
                """select m.id,m.session_id,s.directory,m.time_created,json_extract(m.data,'$.tokens'),json_extract(m.data,'$.modelID') from message m join session s on m.session_id=s.id where json_extract(m.data,'$.role')='assistant'"""
            )
        if not queries:
            raise ValueError("schema")
        seen = set()
        records = {}
        for q in queries:
            for mid, sid, path, ts, raw, model in db.execute(q):
                if not raw or mid in seen:
                    continue
                u = json.loads(raw)
                cache = u.get("cache") or {}
                x = (u.get("input") or 0) + (cache.get("write") or 0)
                y = cache.get("read") or 0
                z = (u.get("output") or 0) + (u.get("reasoning") or 0)
                if not x + y + z:
                    continue
                seen.add(mid)
                r = records.setdefault(
                    sid, dict(project=project(path), calls=[], id=sid)
                )
                r["calls"].append([ts // 1000, model or "Не указана", x, y, z, 0, 0])
        return records
    finally:
        db.close()
