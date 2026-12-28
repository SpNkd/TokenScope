"""Create a self-contained, local usage report for Codex and OpenCode."""

import argparse
import csv
import datetime as dt
import fcntl
import io
import json
import os
import re
import sqlite3
import time
from pathlib import Path
import metrics
import usage_tools
import watch


def dump(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def save(path, content):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def collect(base, home, db, warn):
    state = base / "events.json"
    data = (
        json.loads(state.read_text())
        if state.exists()
        else {"Codex": {}, "OpenCode": {}}
    )
    for folder in ["sessions", "archived_sessions"]:
        for f in (home / folder).rglob("*.jsonl"):
            try:
                if f.stat().st_size:
                    data["Codex"][f.stem] = metrics.scan(
                        f, data["Codex"].get(f.stem, {})
                    )
            except (OSError, StopIteration, ValueError, TypeError, KeyError):
                warn.append("Часть записей Codex недоступна.")
    try:
        if db.is_file():
            data["OpenCode"].update(metrics.open_calls(db))
    except (sqlite3.Error, ValueError, TypeError, OSError):
        warn.append("OpenCode не обновлён.")
    save(state, dump(data))
    return data


def render(base, data, tools, now, warn, panel, mode):
    from collections import defaultdict

    rows = defaultdict(lambda: [0] * 5)
    limits = {}
    events = []
    review_ids = {}
    names = []
    models = []
    for src, db in data.items():
        for r in db.values():
            for k, w in r.get("limits", {}).items():
                if k not in limits or limits[k][0] < w[0]:
                    limits[k] = w
            if not r["calls"]:
                continue
            i = len(names)
            title = ("Помощник " if r.get("child") else "Чат ") + r["id"][-8:]
            names.append(
                [r["project"], src, title, r.get("child", False), r["id"][-8:], metrics.command_ids(r)]
            )
            for idx, (t, m, x, y, z, tool, comp) in enumerate(r["calls"]):
                if m not in models:
                    models.append(m)
                d = dt.datetime.fromtimestamp(t).date().isoformat()
                a = rows[d, r["project"], src, m]
                for j, v in enumerate([x, y, z, x + y + z, 1]):
                    a[j] += v
                events.append([t, i, models.index(m), x, y, z, tool, comp] + metrics.review_info(r,idx,review_ids))
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(
        [
            "Дата",
            "Проект",
            "Источник",
            "Модель",
            "Вход без чтения из кэша",
            "Из кэша",
            "Выход",
            "Всего",
            "Вызовы",
            "Оценка кредитов Standard",
        ]
    )
    for (d, n, s, m), v in sorted(rows.items(), reverse=True):
        c = metrics.cost(m, *v[:3]) if s == "Codex" else None
        w.writerow(
            [
                d,
                *[
                    ("'" + a if a.lstrip().startswith(("=", "+", "-", "@")) else a)
                    for a in [n, s, m]
                ],
                *v,
                "" if c is None else round(c, 6),
            ]
        )
    save(base / "usage.csv", "\ufeff" + out.getvalue())
    if not events:
        warn.append("Нет данных. Проверьте пути к журналам или запустите --demo.")
    payload = [sorted(events), names, models, limits, metrics.RATES, now]
    template = Path(__file__).with_name("template.html").read_text(encoding="utf-8")
    values = {
        "__TOOLS__": dump(tools),
        "__MODE__": mode,
        "__DATA__": dump(payload),
        "__NOW__": dt.datetime.fromtimestamp(now).strftime("%d.%m.%Y %H:%M"),
        "__WARN__": " ".join(set(warn)),
    }
    html = template.replace("<!--WATCH-->", panel)
    html = re.sub(
        "|".join(values), lambda match: values[match[0]].replace("<", r"\u003c"), html
    )
    save(base / "index.html", html)
    print(f"{len(events)} calls · {(base / 'index.html').as_uri()}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Use generated data only")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path.home() / ".tokenscope",
        help="Parent of private live/ and demo/ folders",
    )
    parser.add_argument(
        "--codex-home",
        type=Path,
        default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"),
    )
    parser.add_argument(
        "--opencode-db",
        type=Path,
        default=Path(
            os.environ.get("OPENCODE_DB")
            or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
            / "opencode/opencode.db"
        ),
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=0,
        help="Refresh every N minutes in the foreground",
    )
    args = parser.parse_args()
    if args.interval < 0:
        parser.error("Interval must be positive or zero")
    os.umask(0o077)
    base = args.output.expanduser().resolve() / ("demo" if args.demo else "live")
    base.mkdir(parents=True, exist_ok=True)
    home = args.codex_home.expanduser().resolve()
    db = args.opencode_db.expanduser().resolve()
    while True:
        now = int(time.time())
        warn = []
        with (base / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.demo:
                import demo

                data, tools = demo.build(now)
                panel = ""
                mode = "ДЕМО · Вымышленные данные"
            else:
                data = collect(base, home, db, warn)
                tools = usage_tools.build(base, home, data, save, dump, warn, db)
                panel = watch.report(data["Codex"], now, base, save, home)
                mode = "Локально"
            render(base, data, tools, now, warn, panel, mode)
        if not args.interval:
            break
        time.sleep(60 * args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
