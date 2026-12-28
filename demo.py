"""Generate fictional calls in memory. Never open user logs."""

from random import Random
import metrics
from usage_tools import PLUGINS


def build(now):
    rng = Random(23)
    data = {"Codex": {}, "OpenCode": {}}
    tools = []
    cm = []
    for day in range(40):
        for j, project in enumerate(["Compass", "Juniper", "Northwind", "Orchid"]):
            src = "Codex" if (day + j) % 4 else "OpenCode"
            model = (
                rng.choice(["gpt-6.3-astra", "gpt-6.2-sol"])
                if src == "Codex"
                else "sample-local"
            )
            key = f"demo-{day:02d}-{j}"
            r = dict(id=key, project=project, calls=[], child=False, limits={})
            data[src][key] = r
            if j == 1 and day % 4 == 0:
                r["commands"] = [[now-day*86400-60*k, model, "example", True]
                                 for k in range(8)]
                data[src][key+"-review"] = dict(
                    id=key+"-review", project=project, child=True, limits={},
                    reviews={"0":[0,"git push","fictional"]},
                    calls=[[now-day*86400-60, "codex-auto-review", 60000, 80000, 500, 0, 0]]
                )
            for i in range(rng.randint(10, 65)):
                t = now - 86400 * day - 120 * (65 - i)
                x, y, z = (
                    rng.randint(600, 2800),
                    rng.randint(4000, 68000),
                    rng.randint(80, 650),
                )
                r["calls"].append([t, model, x, y, z, 0, 0])
                if i % 4 == 0:
                    plugin, op = rng.choice(
                        [
                            ("AgentBridge", "get_project_context"),
                            ("AgentBridge", "get_project_context · since"),
                            ("Graphify", "def"),
                            ("Context Mode", "ctx_batch"),
                        ]
                    )
                    n = (
                        rng.randint(800, 2200)
                        if "since" in op
                        else rng.randint(2000, 7200)
                    )
                    tools.append(
                        [
                            t,
                            project,
                            src,
                            plugin,
                            op,
                            n,
                            0,
                            model,
                            x,
                            metrics.cost(model, x, 0, 0),
                        ]
                    )
                    if plugin == "Context Mode" and src == "Codex":
                        cm.append([t, project, op, n * 5, n])
    r = next(iter(data["Codex"].values()))
    r["limits"] = {"300": [now, 26, now + 7200], "10080": [now, 48, now + 86400 * 3]}
    return data, (tools, cm, PLUGINS)
