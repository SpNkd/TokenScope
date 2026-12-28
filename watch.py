import csv
import io
import sqlite3
import json
from datetime import datetime
from collections import defaultdict
from metrics import cost

DAY = 86400


def change(left, right):
    a, x, u = left
    b, y, v = right
    if not u or not v or abs(u - v) > 10 or not a < b < u or y < x:
        return None
    return y - x


def compare(groups, start, end):
    if not start:
        return 0, None, None, 0
    before = after = 0
    n = baseline = 0
    for series in groups.values():
        old = [c for t, c in series if start - 7 * DAY <= t < start]
        new = [c for t, c in series if max(start, end - 7 * DAY) <= t <= end]
        if old and new:
            n += len(new)
            baseline += len(old)
            before += sum(old) * len(new) / len(old)
            after += sum(new)
    return (
        (n, round(100 * before / n, 2), round(100 * after / n, 2), baseline)
        if n
        else (0, None, None, 0)
    )


def activity(root):
    calls = []
    first = None
    errors = 0
    for f in root.glob("projects/*/context.db"):
        try:
            db = sqlite3.connect(f.as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                for t, k in db.execute(
                    "select created_at,tool from events where agent='codex' and (kind='prompt' or tool like 'ctx_%')"
                ):
                    t = int(t / 1000)

                    if k and k.startswith("ctx_"):
                        calls.append(t)
                    elif first is None or t < first:
                        first = t
            finally:
                db.close()
        except sqlite3.Error:
            errors += 1
    return first, min(calls, default=None), len(calls), errors


def fmt(t):
    return datetime.fromtimestamp(t).strftime("%d.%m %H:%M") if t else "пока нет"


def report(records, now, base, save, home):
    prompt, tool, count, errors = activity(home / "context-mode/data")
    state = base / "watch.json"
    stored = json.loads(state.read_text()) if state.exists() else {}
    first = min((v for v in [prompt, tool, stored.get("first")] if v), default=None)
    groups = defaultdict(list)
    history = defaultdict(dict)
    for r in records.values():
        for key, points in r.get("points", {}).items():
            for t, x, u in points:
                history[key][t] = [t, x, u]
        if r["child"]:
            continue
        for t, m, x, y, z, *_ in r["calls"]:
            amount = cost(m, x, y, z)
            if amount is not None:
                groups[r["project"], m].append((t, amount))
    if first is None:
        status = "Ждём первую запись Context Mode"
    else:
        status = "Сравнение с 7 днями до первой записи"
    n, old, new, baseline = compare(groups, first, now)
    diff = round((new / old - 1) * 100, 1) if old else None
    enough = bool(
        first
        and now - first >= DAY
        and n >= 100
        and baseline >= 100
        and diff is not None
    )
    if enough:
        status = (
            "Рост от 20% · проверить нагрузку"
            if diff >= 20
            else "Порог роста 20% не достигнут"
        )
    lines = [
        '<section id="watch"><div class="line"><h2>Контроль расхода · Codex</h2><strong>'
        + status
        + "</strong></div>"
    ]
    lines.append(
        f"<p>Context Mode · первая запись запроса с включённым журналом — {fmt(prompt)} · первый вызов инструмента — {fmt(tool)} · записей инструментов — {count}.</p>"
    )
    if errors:
        lines.append("<p>Часть журналов Context Mode недоступна.</p>")
    if n:
        lines.append(
            f"<p>Оценка на 100 вызовов до первой записи — {old} кр., после — {new} кр. Изменение — {diff if diff is not None else '—'}%. Сопоставлено {n} вызовов после и {baseline} до.</p>"
        )
    lines.append(
        "<small>Сравниваем одни и те же проекты и модели по ставкам Standard с весами текущей нагрузки. Основные чаты, до 7 дней после в скользящем окне. Сигнал после суток и 100 вызовов с каждой стороны. Сложность задач может отличаться.</small>"
    )
    lines.append("<h3>Изменения использованной доли по журналу аккаунта</h3>")
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(
        [
            "Локальное время",
            "Окно, мин",
            "Использовано, %",
            "Осталось, %",
            "Сброс",
            "После первой записи",
        ]
    )
    summary = {}
    for key in ("10080", "300"):
        seq = sorted(history[key].values())
        if not seq:
            continue
        last = seq[-1]
        marks = []
        for t, x, u in seq:
            iso = lambda z: datetime.fromtimestamp(z).isoformat() if z else ""
            w.writerow(
                [iso(t), key, x, 100 - x, iso(u), int(t >= first) if first else ""]
            )
            if (
                u
                and last[2]
                and abs(u - last[2]) <= 10
                and (not marks or x != marks[-1][1])
            ):
                marks.append([t, x, u])
        title = "7 дней" if key == "10080" else "5 часов"
        active = bool(last[2] and last[2] > now)
        summary[key] = dict(last=last, active=active)
        if not active:
            lines.append(
                f"<p>{title} · нет свежего замера. Последний — {fmt(last[0])}.</p>"
            )
            continue
        lines.append(
            f"<p><strong>{title} · осталось {100 - last[1]:g}%</strong> на {fmt(last[0])}. Сброс {fmt(last[2])}.</p>"
        )
        # Discard short-lived reversals reported by overlapping sessions from the visual trace only.
        clean = []
        for point in marks:
            if clean and point[0] - clean[-1][0] < 90:
                clean[-1] = point
            else:
                clean.append(point)
        lines.append(
            '<div class="group">'
            + "".join(
                f'<span class="chip" style="padding:6px 10px">{fmt(t)} · {x:g}%</span>'
                for t, x, u in clean[-8:]
            )
            + "</div>"
        )
        earlier = [p for p in seq if first and p[0] <= first]
        if earlier and (v := change(earlier[-1], last)) is not None:
            lines.append(
                f"<p>С последнего замера перед первой записью ({fmt(earlier[-1][0])}) использовано ещё {v:g} п. п.</p>"
            )
    lines.append(
        "<small>Проценты округлены. Для истории на экране соседние изменения в пределах 90 секунд объединены. Сбросы не суммируются. Данные аккаунта не позволяют приписать расход одному плагину.</small></section>"
    )
    save(base / "limits.csv", "\ufeff" + buf.getvalue())
    save(
        state,
        json.dumps(
            dict(
                updated=now,
                first=first,
                tool=tool,
                tool_records=count,
                matched=n,
                baseline=baseline,
                per100_before=old,
                per100_after=new,
                delta_percent=diff,
                ready=enough,
                windows=summary,
                read_errors=errors,
            )
        ),
    )
    return "".join(lines)
