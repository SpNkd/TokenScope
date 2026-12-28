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


def scan(f, r):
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
