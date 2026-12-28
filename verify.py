"""Verify the bundled example or a completed export, without AWS access."""

from pathlib import Path
import json, sys, subprocess

path = Path(sys.argv[1] if len(sys.argv) > 1 else "sample.json")
d = json.loads(path.read_text())
assert [x["status"] for x in d["cases"]] == [200, 202, 200, 409, 403, 400, 202, 202]
assert len(d["burst"]) == 12 and set(d["burst"]) <= {200, 429}
assert len(d["canary"]["probes"]) == 40 and d["rollback"] == "v1"
assert [r["release"] for r in d["comparison"]] == ["v1", "v2"]
assert len(d["flows"]) == 3 and all(f["status"] == "SUCCEEDED" for f in d["flows"])
assert any(
    f["id"].endswith("-retry") and "LambdaFunctionFailed" in f["events"]
    for f in d["flows"]
)
assert set(d["alerts"]) == {f["id"] for f in d["flows"] if "Notify" in f["states"]}
assert {r["request"] for r in d["logs"]} == {
    x["result"]["request"] for x in d["cases"] if "result" in x
}
subprocess.run([sys.executable, "dashboard.py", str(path)], check=True)
assert Path("orderpulse.html").read_text().count("<article>") == 22
print("Verified HTTP cases, workflows, alerts, logs, rollback and 22 replay views.")
