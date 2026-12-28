"""Build a self-contained replay from the exported lab data."""

from pathlib import Path
import json, sys
from html import escape
from collections import Counter

d = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else "sample.json").read_text())
cases = d["cases"]
full = [x for x in cases if "result" in x]
nav = []
pages = []


def e(v):
    return escape(str(v))


def card(title, body):
    return f"<section><h3>{e(title)}</h3>{body}</section>"


def facts(title, values):
    return card(
        title,
        "".join(
            f'<div class="fact"><span>{e(k)}</span><b>{e(v)}</b></div>'
            for k, v in values.items()
        ),
    )


def raw(obj):
    return "<pre>" + e(json.dumps(obj, indent=2)) + "</pre>"


def pair(a, b):
    return '<div class="pair"><div>' + a + "</div><div>" + b + "</div></div>"


def table(head, rows):
    return (
        "<table><tr>"
        + "".join("<th>" + x + "</th>" for x in head.split("|"))
        + "</tr>"
        + "".join(
            "<tr>" + "".join(f"<td>{e(v)}</td>" for v in row) + "</tr>" for row in rows
        )
        + "</table>"
    )


def page(label, title, desc, body):
    global group
    n = len(pages) + 1
    if n in groups:
        group = groups[n]
        nav.append(f"<h4>{group}</h4>")
    nav.append(f'<a href="#{n}">{n:02}　{e(label)}</a>')
    pages.append(
        f'<article><small>{group}　/　Run {e(d["run"])}</small><h1>{e(title)}</h1><p>{e(desc)}</p>{body}</article>'
    )


groups = {
    1: "Legacy application",
    4: "Webhook monitor",
    12: "AI processing",
    19: "Deployment monitor",
}


def bars(rows):
    peak = max(1, max(v for k, v in rows))
    return "".join(
        f'<div style="margin:14px 0">{e(k)}　<b>{v} ms</b><div style="background:#edf2fa"><div style="background:#087976;width:{100*v/peak}%;height:14px;margin-top:6px"></div></div></div>'
        for k, v in rows
    )


a, b = cases[:2]
page(
    "Overview",
    "Cancellation desk",
    "Follow a delivery complaint from the first HTTP response to the support queue.",
    pair(
        card("Time to HTTP response", bars([(x["label"], x["ms"]) for x in [a, b]])),
        facts(
            "Recorded traffic",
            {
                "Test cases": len(cases),
                "Classifications": len(full),
                "Workflows": len(d["flows"]),
                "Unique alerts": len(d["alerts"]),
            },
        ),
    )
    + table(
        "Event|Order|Category|Priority|Release",
        [
            (
                x["order"]["id"],
                x["order"]["order"],
                x["result"]["category"],
                x["result"]["priority"],
                x["result"]["release"],
            )
            for x in full
        ],
    ),
)
for x in [a, cases[6]]:
    o = x["order"]
    page(
        o["order"],
        o["order"] + " · " + o["segment"],
        "The client signs the serialized request before sending it to the REST API.",
        pair(
            card("Customer message", e(o["reason"]))
            + facts(
                "Order record", {k: o[k] for k in ["order", "value", "segment", "mode"]}
            ),
            raw(o),
        ),
    )
page(
    "HTTP ledger",
    "Eight requests, four classifications",
    "Read the application state alongside the HTTP code. A repeated delivery can also return 200.",
    table(
        "Test|Event|HTTP|State|Time",
        [
            (
                x["label"],
                x["order"]["id"],
                x["status"],
                x["body"]["state"],
                str(x["ms"]) + " ms",
            )
            for x in cases
        ],
    ),
)
for x, desc in zip(
    cases[:6],
    [
        "The receiver waits for a worker response.",
        "The event ID comes from EventBridge. The worker writes the result later.",
        "The same bytes arrived with the same ID. Check the original state.",
        "The amount changed under an existing ID. The first record stays intact.",
        "The sender supplied a deliberately invalid signature.",
        "The signature passed, but the reason was empty.",
    ],
):
    page(
        x["label"],
        str(x["status"]) + " · " + x["body"]["state"],
        desc,
        pair(
            facts("POST /lab/cancel", x["order"])
            + card("Client wait", str(x["ms"]) + " ms"),
            raw(x["body"]),
        ),
    )
page(
    "Burst test",
    "Twelve concurrent submissions",
    "Ten threads resubmit the same signed event. Throttling varies with the available burst capacity.",
    facts("Response counts", Counter(d["burst"]))
    + card(
        "Client submission order",
        " ".join(
            f'<strong class="{"ok" if n==200 else "warn"}">{n}</strong>'
            for n in d["burst"]
        ),
    ),
)
page(
    "Latency",
    "Three clocks for each event",
    "Client time, database timestamps and worker timing overlap. Do not add the columns.",
    table(
        "Event|HTTP (ms)|Receipt → write (ms)|Model path (ms)",
        [
            (x["order"]["id"], x["ms"], x["processing_ms"], x["result"]["model_ms"])
            for x in full
        ],
    )
    + card(
        "Receipt to classification",
        bars([(x["label"], x["processing_ms"]) for x in full]),
    ),
)
for x in [b, cases[6]]:
    r = x["result"]
    page(
        r["priority"],
        r["category"].replace("_", " ").title(),
        "The model suggests an action. The worker applies the routing policy.",
        pair(
            card("Customer message", e(x["order"]["reason"]))
            + facts(
                "Policy inputs",
                dict(
                    value=x["order"]["value"],
                    segment=x["order"]["segment"],
                    sentiment=r["sentiment"],
                    category=r["category"],
                ),
            ),
            card("Suggested action", e(r["action"]))
            + facts(
                "Worker result",
                {
                    k: r[k]
                    for k in ["priority", "tokens", "model_ms", "version", "request"]
                },
            ),
        ),
    )
for suffix, desc in [
    ("async", "A high-priority event reaches the notification task."),
    ("price", "The standard path ends at Done without publishing a message."),
    ("retry", "A controlled exception tests retry handling before the model call."),
]:
    f = next(i for i in d["flows"] if i["id"].endswith(suffix))
    counts = Counter(f["events"])
    page(
        "Flow · " + suffix,
        f["id"] + " · " + f["status"],
        desc,
        card(
            "State history",
            "　→　".join(
                '<strong class="ok">' + e(k) + "</strong>" for k in f["states"]
            ),
        )
        + pair(
            facts(
                "Execution",
                {
                    "Duration (ms)": f["ms"],
                    "Lambda failures": counts["LambdaFunctionFailed"],
                    "Event count": len(f["events"]),
                },
            )
            + card("Execution name", e(f["execution"])),
            facts("History by event type", counts),
        ),
    )
page(
    "Trace lookup",
    "From logs to notifications",
    "Match worker request IDs to the recorded results, then look for the async event in SQS.",
    table(
        "Event|Bedrock request|Tokens|Priority",
        [(x["id"], x["request"], x["tokens"], x["priority"]) for x in d["logs"]],
    )
    + card("Unique IDs read from SQS", raw(d["alerts"])),
)
c = d["canary"]
page(
    "Alias traffic",
    "Weighted routing on live",
    "Each probe returns its release before reading an order or calling Bedrock.",
    pair(
        facts(
            "Configured weights",
            {"Version " + c["stable"]: "90%", "Version " + c["candidate"]: "10%"},
        ),
        facts("Observed probes", Counter(c["probes"])),
    )
    + card(
        "Probe order",
        " ".join(
            f'<strong style="margin:5px" class="{"ok" if v=="v1" else "warn"}">{e(v)}</strong>'
            for v in c["probes"]
        ),
    ),
)
for r in d["comparison"]:
    page(
        "Pinned " + r["release"],
        "Version " + r["version"] + " · " + r["release"],
        "Direct invocation with a fresh event ID and the same delayed delivery complaint.",
        pair(
            card(
                "Prompt instruction",
                (
                    "Use a concise recommendation."
                    if r["release"] == "v1"
                    else "Start the recommendation with an action verb and mention the issue."
                ),
            )
            + card("Recommendation", e(r["action"])),
            facts("Pinned inference", {k: v for k, v in r.items() if k != "action"}),
        ),
    )
page(
    "Rollback",
    "Back to the stable release",
    "The final probe checks live after the additional weight is removed.",
    table(
        "Release|Tokens|Model path (ms)|Suggested action",
        [
            (r["release"], r["tokens"], r["model_ms"], r["action"])
            for r in d["comparison"]
        ],
    )
    + facts(
        "After rollback",
        {
            "Target version": c["stable"],
            "Observed release": d["rollback"],
            "Alias": "live",
        },
    )
    + card(
        "Operational scope",
        "The alias controls subsequent calls. Published versions and previous results remain until stack deletion.",
    ),
)
Path("orderpulse.html").write_text(
    Path("viewer.html")
    .read_text()
    .replace("<!--nav-->", "".join(nav))
    .replace("<!--body-->", "".join(pages))
)
