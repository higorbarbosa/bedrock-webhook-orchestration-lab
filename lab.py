"""Run in an isolated directory in AWS CloudShell, us-east-1."""

import os, sys, time, hashlib, hmac, json, io, zipfile, secrets, concurrent.futures, collections, re
from pathlib import Path
import boto3
from botocore.httpsession import URLLib3Session
from stack import build

os.umask(0o077)


def client(name):
    return boto3.client(name, region_name="us-east-1")


cf = client("cloudformation")
lf = client("lambda")
sf = client("stepfunctions")
state = Path(".orderpulse")
report = Path("run.json")


def save():
    report.write_text(json.dumps(data, indent=2, default=int))


def deploy():
    if state.exists():
        sys.exit("Existing stack pointer. Inspect before deploying.")
    name = "orderpulse-" + secrets.token_hex(4)
    secret = secrets.token_hex(32)
    print("Creating", name, "in us-east-1")
    result = cf.create_stack(
        StackName=name,
        TemplateBody=json.dumps(build(name)),
        Capabilities=["CAPABILITY_IAM"],
        Parameters=[dict(ParameterKey="Secret", ParameterValue=secret)],
        TimeoutInMinutes=12,
    )
    state.write_text(json.dumps(dict(stack=result["StackId"], secret=secret)))
    cf.get_waiter("stack_create_complete").wait(
        StackName=name, WaiterConfig=dict(Delay=6, MaxAttempts=140)
    )
    print("CREATE_COMPLETE")
    inventory(name)


def inventory(name):
    for r in cf.describe_stack_resources(StackName=name)["StackResources"]:
        print(
            "%-16s %-37s %s"
            % (r["LogicalResourceId"], r["ResourceType"], r["ResourceStatus"])
        )


def initialize():
    global name, stack, secret, o, key, table
    d = json.loads(state.read_text())
    stack = d["stack"]
    if not re.fullmatch(
        r"arn:aws:cloudformation:us-east-1:\d+:stack/orderpulse-[a-f0-9]{8}/[0-9a-f-]+",
        stack,
    ):
        raise ValueError("Wrong stack")
    name = stack.split("/")[1]
    secret = d["secret"]
    if sys.argv[1] in ("destroy", "events", "inventory"):
        return
    o = {
        r["OutputKey"]: r["OutputValue"]
        for r in cf.describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    }
    key = client("apigateway").get_api_key(apiKey=o["Key"], includeValue=True)["value"]
    table = boto3.resource("dynamodb", region_name="us-east-1").Table(o["Orders"])


def send(x, signed=True):
    body = json.dumps(x, separators=(",", ":")).encode()
    ts = str(int(time.time()))
    sig = hmac.new(
        secret.encode(), ts.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    url = "https://" + o["Api"] + ".execute-api.us-east-1.amazonaws.com/lab/cancel"
    import urllib.request, urllib.error

    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-api-key": key,
            "x-time": ts,
            "x-signature": sig if signed else "invalid",
        },
    )
    start = time.monotonic()
    try:
        response = urllib.request.urlopen(req, timeout=35)
    except urllib.error.HTTPError as err:
        response = err
    raw = response.read()
    return dict(
        status=response.code,
        ms=round(1000 * (time.monotonic() - start)),
        body=json.loads(raw),
    )


def run_case(label, order, status, signed=True):
    r = send(order, signed)
    print(
        "%-18s %-18s HTTP %d   %5d ms  %s"
        % (label, order["id"], r["status"], r["ms"], r["body"].get("state", "Gateway"))
    )
    data["cases"].append(dict(label=label, order=order, **r))
    save()
    if status != r["status"]:
        raise RuntimeError(
            "Unexpected response. Check API key propagation, workflow and logs."
        )
    if status in (200, 202) and label != "Duplicate":
        for _ in range(65):
            item = table.get_item(Key={"id": order["id"]}, ConsistentRead=True)["Item"]
            if item["state"] == "CLASSIFIED":
                break
            time.sleep(1)
        else:
            raise RuntimeError("No classification. Inspect the state machine.")
        row = item["resultData"]
        data["cases"][-1].update(
            result=row, processing_ms=int(item["finished"] - item["started"])
        )
        print(
            "  ",
            row["release"],
            row["category"],
            row["priority"],
            "|",
            row["tokens"],
            "tokens |",
            row["model_ms"],
            "ms model call",
        )
        save()
    time.sleep(1)


def examples(tag):
    a = dict(
        id=tag + "-sync",
        order="OP-1042",
        segment="Plus",
        value=850,
        reason="My package is ten days late. Cancel it today.",
        mode="sync",
        retry=False,
    )
    b = dict(a, id=tag + "-async", mode="async")
    c = dict(
        b,
        id=tag + "-price",
        order="OP-1051",
        segment="Standard",
        value=80,
        reason="I found a lower price elsewhere. Please cancel my order.",
    )
    return a, b, c


def run():
    tag = secrets.token_hex(3)
    data.clear()
    data.update(run=tag, cases=[])
    a, b, c = examples(tag)
    run_case("Synchronous", a, 200)
    run_case("Async receipt", b, 202)
    run_case("Duplicate", b, 200)
    run_case("Conflict", dict(b, value=999), 409)
    run_case("Invalid signature", dict(c, id=tag + "-bad"), 403, False)
    run_case("Invalid payload", dict(c, reason=""), 400)
    run_case("Standard", c, 202)
    run_case("Retry", dict(c, id=tag + "-retry", retry=True), 202)
    with concurrent.futures.ThreadPoolExecutor(10) as pool:
        replies = list(pool.map(lambda _: send(b), range(12)))
    data["burst"] = [r["status"] for r in replies]
    print("Burst of 12 duplicates", dict(collections.Counter(data["burst"])))
    save()


def route(version, other=None):
    split = {other: 0.1} if other else {}
    lf.update_alias(
        FunctionName=o["Worker"],
        Name="live",
        FunctionVersion=version,
        RoutingConfig={"AdditionalVersionWeights": split},
    )
    time.sleep(4)


def canary():
    fn = o["Worker"]
    stable = lf.get_alias(FunctionName=fn, Name="live")["FunctionVersion"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "index.py",
            Path("worker.py").read_text().replace('RELEASE = "v1"', 'RELEASE = "v2"'),
        )
    new = lf.update_function_code(
        FunctionName=fn, ZipFile=buf.getvalue(), Publish=True
    )["Version"]
    lf.get_waiter("function_updated_v2").wait(FunctionName=fn)

    def test(ver):
        res = lf.invoke(FunctionName=fn, Qualifier=ver, Payload=b'{"probe":true}')
        return json.load(res["Payload"])["release"]

    assert test(stable) == "v1" and test(new) == "v2"
    print("live | 90% version", stable, "| 10% version", new)
    try:
        route(stable, new)
        probes = [test("live") for _ in range(40)]
        print("40 routing probes, no inference", dict(collections.Counter(probes)))
        data["canary"] = dict(stable=stable, candidate=new, probes=probes)
        save()
        a = examples(data["run"])[0]
        comparison = []
        for ver in [stable, new]:
            payload = dict(a, id=secrets.token_hex(8))
            table.put_item(
                Item={"id": payload["id"], "state": "RECEIVED"},
                ConditionExpression="attribute_not_exists(id)",
            )
            res = lf.invoke(
                FunctionName=fn, Qualifier=ver, Payload=json.dumps(payload).encode()
            )
            result = json.load(res["Payload"])
            print("Pinned", ver, result["action"])
            comparison.append(result)
        data["comparison"] = comparison
    finally:
        route(stable)
        observed = test("live")
        data["rollback"] = observed
        print("Rollback | live returned", observed)
        save()


def audit():
    tag = data["run"]
    flows = []
    for e in sf.list_executions(stateMachineArn=o["Flow"], maxResults=20)["executions"]:
        arn = e["executionArn"]
        d = sf.describe_execution(executionArn=arn)
        order = json.loads(d["input"])
        if not order["id"].startswith(tag):
            continue
        ev = sf.get_execution_history(executionArn=arn)["events"]
        if "output" not in d:
            print(order["id"], d["status"])
            continue
        ms = round((d["stopDate"] - d["startDate"]).total_seconds() * 1000)
        row = dict(
            id=order["id"],
            execution=e["name"],
            status=d["status"],
            ms=ms,
            events=[x["type"] for x in ev],
            states=[
                x["stateEnteredEventDetails"]["name"]
                for x in ev
                if "stateEnteredEventDetails" in x
            ],
        )
        print(
            row["id"],
            d["status"],
            ms,
            "ms",
            " > ".join(row["states"]),
            row["events"].count("LambdaFunctionFailed"),
            "Lambda failures",
        )
        flows.append(row)
    data["flows"] = flows
    sq = client("sqs")
    ids = set(data.get("alerts", []))
    for _ in range(3):
        for m in sq.receive_message(
            QueueUrl=o["Inbox"],
            MaxNumberOfMessages=10,
            WaitTimeSeconds=1,
            VisibilityTimeout=4,
        ).get("Messages", []):
            if m["Body"].startswith(tag):
                ids.add(m["Body"])
    data["alerts"] = sorted(ids)
    print("Unique SNS order-event IDs observed in SQS", data["alerts"])
    logs = client("logs").filter_log_events(
        logGroupName="/aws/lambda/" + o["Worker"], filterPattern='"' + tag + '"'
    )["events"]
    data["logs"] = [
        json.loads(e["message"])
        for e in logs
        if e["message"].strip().startswith("{") and "request" in e["message"]
    ]
    print("CloudWatch classifications for this run", len(data["logs"]))
    for x in data["logs"]:
        print(x["id"], x["release"], x["request"])
    save()


if __name__ == "__main__":
    data = json.loads(report.read_text()) if report.exists() else {}
    action = sys.argv[1]
    if action == "deploy":
        deploy()
        sys.exit()
    initialize()
    if action == "destroy":
        print("Deleting", name)
        cf.delete_stack(StackName=stack)
        cf.get_waiter("stack_delete_complete").wait(
            StackName=stack, WaiterConfig=dict(Delay=6, MaxAttempts=140)
        )
        state.unlink()
        print("DELETE_COMPLETE")
    elif action == "events":
        for x in cf.describe_stack_events(StackName=stack)["StackEvents"]:
            if "FAILED" in x["ResourceStatus"]:
                print(x["LogicalResourceId"], x.get("ResourceStatusReason", ""))
    elif action == "inventory":
        inventory(name)
    elif action == "run":
        run()
    elif action == "canary":
        canary()
    elif action == "audit":
        audit()
