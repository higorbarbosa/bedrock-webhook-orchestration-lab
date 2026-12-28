"""API Gateway REST proxy handler."""

import hashlib, hmac, os, time, json, re, base64
import boto3
from botocore.exceptions import ClientError


def reply(status, **payload):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload),
    }


def valid(x):
    return (
        type(x) == dict
        and set(x) == {"id", "order", "segment", "value", "reason", "mode", "retry"}
        and all(
            isinstance(x[k], str) and re.fullmatch("[A-Za-z0-9-]{1,42}", x[k])
            for k in ("id", "order")
        )
        and x["segment"] in ("Standard", "Plus")
        and type(x["value"]) == int
        and 0 < x["value"] <= 100000
        and isinstance(x["reason"], str)
        and 5 <= len(x["reason"]) <= 350
        and x["mode"] in ("sync", "async")
        and type(x["retry"]) == bool
    )


def handler(event, context):
    h = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    stamp = h.get("x-time", "")
    body = (event.get("body") or "").encode()
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body)
    mac = hmac.new(
        os.environ["SECRET"].encode(), stamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    if (
        not re.fullmatch("[0-9]{10}", stamp)
        or abs(time.time() - int(stamp)) > 300
        or not hmac.compare_digest(mac.encode(), h.get("x-signature", "").encode())
    ):
        return reply(403, state="INVALID_SIGNATURE")
    try:
        x = json.loads(body)
    except ValueError:
        return reply(400, state="INVALID_JSON")
    if not valid(x):
        return reply(400, state="INVALID_PAYLOAD")
    table = boto3.resource("dynamodb").Table(os.environ["TABLE"])
    key = {"id": x["id"]}
    digest = hashlib.sha256(body).hexdigest()
    try:
        table.put_item(
            Item=dict(
                key, digest=digest, state="RECEIVED", started=int(time.time() * 1000)
            ),
            ConditionExpression="attribute_not_exists(id)",
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        old = table.get_item(Key=key, ConsistentRead=True)["Item"]
        if old["digest"] != digest:
            return reply(409, state="ID_CONFLICT")
        return reply(200, state="DUPLICATE", original=old["state"], **key)
    if x["mode"] == "sync":
        response = boto3.client("lambda").invoke(
            FunctionName=os.environ["WORKER"], Payload=json.dumps(x).encode()
        )
        if response.get("FunctionError"):
            return reply(502, state="WORKER_ERROR", **key)
        return reply(200, **json.load(response["Payload"]))
    result = boto3.client("events").put_events(
        Entries=[
            dict(
                Source="lab.orderpulse",
                DetailType="Cancellation",
                Detail=json.dumps(x),
                EventBusName=os.environ["BUS"],
            )
        ]
    )
    if result["FailedEntryCount"]:
        table.delete_item(
            Key=key,
            ConditionExpression="#s=:r",
            ExpressionAttributeNames={"#s": "state"},
            ExpressionAttributeValues={":r": "RECEIVED"},
        )
        return reply(503, state="PUBLISH_FAILED", **key)
    return reply(202, state="ACCEPTED", event=result["Entries"][0]["EventId"], **key)
