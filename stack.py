from pathlib import Path


def build(name):
    r = {}

    def add(k, t, **p):
        r[k] = dict(Type="AWS::" + t, Properties=p)

    def ref(k):
        return {"Ref": k}

    def sub(v):
        return {"Fn::Sub": v}

    def arn(k):
        return {"Fn::GetAtt": [k, "Arn"]}

    def policy(*statements):
        return dict(Version="2012-10-17", Statement=statements)

    def allow(a, x):
        return dict(Effect="Allow", Action=a, Resource=x)

    def role(k, principal, *rules):
        add(
            k,
            "IAM::Role",
            AssumeRolePolicyDocument=policy(
                dict(
                    Effect="Allow",
                    Principal={"Service": principal + ".amazonaws.com"},
                    Action="sts:AssumeRole",
                )
            ),
            Policies=[dict(PolicyName="OrderPulse", PolicyDocument=policy(*rules))],
        )

    add(
        "Orders",
        "DynamoDB::Table",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[dict(AttributeName="id", AttributeType="S")],
        KeySchema=[dict(AttributeName="id", KeyType="HASH")],
    )
    add("Bus", "Events::EventBus", Name=name)
    add("Alerts", "SNS::Topic", TopicName=name)
    add("Inbox", "SQS::Queue", MessageRetentionPeriod=3600)
    add(
        "InboxPolicy",
        "SQS::QueuePolicy",
        Queues=[ref("Inbox")],
        PolicyDocument=policy(
            dict(
                Effect="Allow",
                Principal={"Service": "sns.amazonaws.com"},
                Action="sqs:SendMessage",
                Resource=arn("Inbox"),
                Condition={"ArnEquals": {"aws:SourceArn": ref("Alerts")}},
            )
        ),
    )
    add(
        "Subscription",
        "SNS::Subscription",
        TopicArn=ref("Alerts"),
        Protocol="sqs",
        Endpoint=arn("Inbox"),
        RawMessageDelivery=True,
    )
    for k, env, rules in [
        (
            "Worker",
            {},
            [
                allow(["dynamodb:GetItem", "dynamodb:UpdateItem"], arn("Orders")),
                allow(
                    "bedrock:InvokeModel",
                    "arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-micro-v1:0",
                ),
            ],
        ),
        (
            "Receiver",
            dict(BUS=ref("Bus"), SECRET=ref("Secret"), WORKER=ref("Live")),
            [
                allow(
                    ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"],
                    arn("Orders"),
                ),
                allow("lambda:InvokeFunction", ref("Live")),
                allow("events:PutEvents", arn("Bus")),
            ],
        ),
    ]:
        fn = name + "-" + k.lower()
        add(
            k + "Logs",
            "Logs::LogGroup",
            LogGroupName="/aws/lambda/" + fn,
            RetentionInDays=1,
        )
        role(
            k + "Role",
            "lambda",
            *rules,
            allow(["logs:CreateLogStream", "logs:PutLogEvents"], arn(k + "Logs"))
        )
        add(
            k,
            "Lambda::Function",
            FunctionName=fn,
            Runtime="python3.13",
            Handler="index.handler",
            Timeout=25,
            MemorySize=512,
            Role=arn(k + "Role"),
            Code=dict(ZipFile=Path(k.lower() + ".py").read_text()),
            Environment={"Variables": dict(env, TABLE=ref("Orders"))},
        )
    add("Stable", "Lambda::Version", FunctionName=ref("Worker"))
    add(
        "Live",
        "Lambda::Alias",
        FunctionName=ref("Worker"),
        FunctionVersion={"Fn::GetAtt": ["Stable", "Version"]},
        Name="live",
    )
    role(
        "FlowRole",
        "states",
        allow("lambda:InvokeFunction", ref("Live")),
        allow("sns:Publish", ref("Alerts")),
    )
    flow = dict(
        StartAt="Classify",
        TimeoutSeconds=90,
        States={
            "Classify": dict(
                Type="Task",
                Resource=ref("Live"),
                Retry=[
                    dict(
                        ErrorEquals=[
                            "TransientLabError",
                            "Lambda.TooManyRequestsException",
                        ],
                        IntervalSeconds=2,
                        MaxAttempts=2,
                        BackoffRate=2,
                    )
                ],
                Next="Priority",
            ),
            "Priority": dict(
                Type="Choice",
                Choices=[
                    dict(Variable="$.priority", StringEquals="HIGH", Next="Notify")
                ],
                Default="Done",
            ),
            "Notify": dict(
                Type="Task",
                Resource="arn:aws:states:::sns:publish",
                Parameters={"TopicArn": ref("Alerts"), "Message.$": "$.id"},
                ResultPath="$.notification",
                Next="Done",
            ),
            "Done": dict(Type="Succeed"),
        },
    )
    add(
        "Flow",
        "StepFunctions::StateMachine",
        StateMachineName=name,
        RoleArn=arn("FlowRole"),
        Definition=flow,
        StateMachineType="STANDARD",
    )
    role("Router", "events", allow("states:StartExecution", ref("Flow")))
    add(
        "Rule",
        "Events::Rule",
        EventBusName=ref("Bus"),
        EventPattern={"source": ["lab.orderpulse"], "detail-type": ["Cancellation"]},
        Targets=[
            dict(
                Arn=ref("Flow"),
                RoleArn=arn("Router"),
                Id="Start",
                InputPath="$.detail",
                RetryPolicy={
                    "MaximumRetryAttempts": 2,
                    "MaximumEventAgeInSeconds": 120,
                },
            )
        ],
    )
    add(
        "Api",
        "ApiGateway::RestApi",
        Name=name,
        EndpointConfiguration={"Types": ["REGIONAL"]},
    )
    add(
        "Hook",
        "ApiGateway::Resource",
        RestApiId=ref("Api"),
        ParentId={"Fn::GetAtt": ["Api", "RootResourceId"]},
        PathPart="cancel",
    )
    add(
        "Permit",
        "Lambda::Permission",
        Principal="apigateway.amazonaws.com",
        Action="lambda:InvokeFunction",
        FunctionName=ref("Receiver"),
        SourceArn=sub(
            "arn:aws:execute-api:us-east-1:${AWS::AccountId}:${Api}/lab/POST/cancel"
        ),
    )
    add(
        "Post",
        "ApiGateway::Method",
        AuthorizationType="NONE",
        ApiKeyRequired=True,
        RestApiId=ref("Api"),
        ResourceId=ref("Hook"),
        HttpMethod="POST",
        Integration=dict(
            Type="AWS_PROXY",
            IntegrationHttpMethod="POST",
            Uri=sub(
                "arn:aws:apigateway:us-east-1:lambda:path/2015-03-31/functions/${Receiver.Arn}/invocations"
            ),
        ),
    )
    add("Stage", "ApiGateway::Deployment", RestApiId=ref("Api"), StageName="lab")
    r["Stage"]["DependsOn"] = "Post"
    add("Key", "ApiGateway::ApiKey", Enabled=True)
    add(
        "Plan",
        "ApiGateway::UsagePlan",
        Throttle=dict(BurstLimit=3, RateLimit=2),
        Quota=dict(Limit=100, Period="DAY"),
        ApiStages=[dict(ApiId=ref("Api"), Stage="lab")],
    )
    r["Plan"]["DependsOn"] = "Stage"
    add(
        "Attach",
        "ApiGateway::UsagePlanKey",
        KeyId=ref("Key"),
        KeyType="API_KEY",
        UsagePlanId=ref("Plan"),
    )
    return dict(
        Parameters={"Secret": dict(Type="String", NoEcho=True)},
        Resources=r,
        Outputs={
            k: {"Value": ref(k)}
            for k in ("Api", "Key", "Orders", "Worker", "Flow", "Inbox")
        },
    )
