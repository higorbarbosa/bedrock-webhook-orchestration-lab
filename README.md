# Hands-on | Event-driven GenAI microservices with Amazon API Gateway, EventBridge and Amazon Bedrock

[Português (Brasil)](README.pt-BR.md) · **OrderPulse** · AIP-C01 · Task 2.3 · Skill 2.3.2

Adding AI to an existing application often starts with a decision about timing. Which part of the work does the user need to see right away, and which part can finish in the background?

## Meet OrderPulse

OrderPulse helps an online store triage cancellation requests. It identifies why a customer wants to cancel and helps support staff decide which cases to review first.

After waiting ten days for a delivery, a shopper wants confirmation that the store received the cancellation request. Should they also have to wait for the model to classify it?

We’ll send the same complaint through two routes. One waits for Nova Micro to classify it. The other returns a receipt while processing continues in the background. We’ll also replay the webhook and simulate a failure. No real orders are canceled.During deployment, we’ll also test a revised prompt in a new Lambda version.

![The local dashboard replays a real AWS run.](images/shot1.png)

*The local dashboard replays a real AWS run.*

**Time** 35–45 minutes · **Region** us-east-1 · **Estimated cost** under US$1 for one short run followed by cleanup. Six model calls used 702 tokens in this sample. Actual charges vary.

## From a signed webhook to a support alert

![The numbered path runs asynchronously. S marks the synchronous shortcut.](architecture/flow-en.png)

*The numbered path runs asynchronously. S marks the synchronous shortcut.*

1. CloudShell plays the legacy client. It signs the timestamp, a dot and the exact JSON bytes with HMAC-SHA256.

2. API Gateway checks the API key for usage tracking and throttling. Lambda verifies the signature, a five-minute clock tolerance and the payload.

3. The receiver conditionally inserts the event ID and body digest in DynamoDB. The order number can occur in multiple events.

4. The receiver publishes a Cancellation event and checks the individual PutEvents result before replying 202.

5. A rule matches lab.orderpulse and Cancellation, forwarding only the detail object to a Standard workflow.

6. Step Functions invokes the live alias. In path S the receiver invokes that alias directly and waits.

7. The worker sends only the reason as customer data to Bedrock Converse. The model proposes a category, sentiment and action.

8. The worker applies the priority policy and saves the classification in DynamoDB.

9. CloudWatch Logs records the event ID, model request ID, timing and tokens for correlation.

10. Only the asynchronous HIGH branch publishes the event ID to SNS. A temporary SQS queue receives it for inspection.

<details><summary>Compact view of the two paths</summary>

```mermaid
flowchart LR
 A[API Gateway] --> B[Lambda]
 B -->|sync| C[Worker]
 B -->|async| D[EventBridge] --> E[Step Functions]
 E --> C --> F[Bedrock]
 C --> G[DynamoDB]
 E -->|HIGH| H[SNS] --> I[SQS]
```
</details>

## Prerequisites

- An AWS sandbox account with CloudShell and access to Amazon Nova Micro in US East (N. Virginia).
- Permission to deploy and remove the services above with CloudFormation, create and pass IAM roles, read the API key and logs, inspect workflows and publish Lambda versions.
- CloudShell includes Python, boto3, Git and jq. No previous lab or local AWS credentials are needed.

### 1. Deploy the integration

#### Explore the project

📂 **bedrock-webhook-orchestration-lab/**<br>
├─ 📄 [`receiver.py`](receiver.py) — accepts webhooks<br>
├─ 📄 [`worker.py`](worker.py) — processes events<br>
└─ 📄 [`stack.py`](stack.py) — defines the integration

☁️ **What will we create on AWS?**

Deployment starts with `lab.py deploy`. API Gateway and Lambda receive orders. EventBridge routes events, SQS buffers work, Step Functions coordinates processing and DynamoDB tracks orders.

Sign in to the AWS console, select **N. Virginia**, open **CloudShell** from the top bar and wait for the prompt. Run the commands below in the same terminal.

```bash
git clone https://github.com/higorbarbosa/bedrock-webhook-orchestration-lab.git op232
cd op232
ls -1
```

Check that the listing includes `receiver.py`. If it’s missing, check your directory with `pwd` before continuing.

```bash
python3 -u lab.py deploy
```

![Clone and start the deployment in CloudShell.](images/aws1.png)

*Clone and start the deployment in CloudShell.*

Wait for CREATE_COMPLETE. [stack.py](stack.py) defines a public regional REST endpoint with a required API key. The key meters usage. Authentication of the sender depends on the shared HMAC secret. Keep .orderpulse private and in place until cleanup.

```bash
python3 lab.py inventory
```

![Check Rule, Live and Attach before testing.](images/aws2.png)

*Check Rule, Live and Attach before testing.*

### 2. Run the legacy client

This command runs the whole test suite, including the burst. The next steps inspect the saved responses without resending them.

```bash
python3 -u lab.py run
```

![Eight test cases followed by twelve repeated submissions.](images/aws3.png)

*Eight test cases followed by twelve repeated submissions.*

```bash
jq '.cases[0].order' run.json
```

![The original event for OP-1042.](images/aws6.png)

*The original event for OP-1042.*

Open [lab.py](lab.py) and find examples(). The id identifies a delivery event. The order identifies the purchase. Mode changes the route and retry enables a controlled failure for one asynchronous test. Compare the two messages.

![A Plus customer reports a late delivery.](images/shot2.png)

*A Plus customer reports a late delivery.*

![A Standard customer found a lower price.](images/shot3.png)

*A Standard customer found a lower price.*

### 3. Compare what the caller receives

![The HTTP code alone cannot distinguish the two 200 responses.](images/shot4.png)

*The HTTP code alone cannot distinguish the two 200 responses.*

```bash
jq '.cases[0].body' run.json
```

![The synchronous response already contains a recommendation.](images/aws7.png)

*The synchronous response already contains a recommendation.*

![The client waited 2,951 ms for the completed response.](images/shot5.png)

*The client waited 2,951 ms for the completed response.*

```bash
jq '.cases[1] | {status,ms,body,processing_ms}' run.json
```

![The client adds processing_ms after reading DynamoDB.](images/aws8.png)

*The client adds processing_ms after reading DynamoDB.*

![The 221 ms receipt contains an EventBridge ID.](images/shot6.png)

*The 221 ms receipt contains an EventBridge ID.*

A 202 confirms acceptance here. To see how the order was classified, read the result stored later. The test client polls DynamoDB with consistent reads using its AWS permissions. A real partner would need a protected status API or callback.

```bash
jq '.cases[1].result' run.json
```

![The result carries the Bedrock request ID.](images/aws9.png)

*The result carries the Bedrock request ID.*

### 4. Separate redelivery from conflicting data

```bash
jq '.cases[2:4][] | {label,status,body}' run.json
```

![The receiver compares the raw body digest for an existing ID.](images/aws10.png)

*The receiver compares the raw body digest for an existing ID.*

![Same ID and bytes. The receiver returns the saved state.](images/shot7.png)

*Same ID and bytes. The receiver returns the saved state.*

![Changing 850 to 999 under the same ID yields 409.](images/shot8.png)

*Changing 850 to 999 under the same ID yields 409.*

Inspect [receiver.py](receiver.py). The conditional insert reserves an ID only after validation. Reformatting the JSON changes its bytes, so retries must preserve serialization. The five-minute signature window limits stale messages. The ID remains reserved while its record exists.

![A deliberately incorrect signature fails before persistence.](images/shot9.png)

*A deliberately incorrect signature fails before persistence.*

![An empty reason fails validation. The corrected event can reuse this ID.](images/shot10.png)

*An empty reason fails validation. The corrected event can reuse this ID.*

### 5. Read the burst and latency measurements

The usage plan targets two requests per second, a burst of three and 100 requests per day. Ten threads submit twelve duplicates. Six got 429 this time. These targets are best effort. A production sender should back off with jitter and reuse the event ID.

![Each position represents one submission in client order.](images/shot11.png)

*Each position represents one submission in client order.*

![The three intervals overlap.](images/shot12.png)

*The three intervals overlap.*

HTTP time starts at the client. Processing time runs from the receipt timestamp to the final write timestamp. The model path includes SDK setup and parsing. The first synchronous call may include cold starts. One pair illustrates the different contracts and cannot establish a speedup.

### 6. Inspect the triage policy

Open [worker.py](worker.py). A value of 500 or more triggers HIGH, as does a negative message from a Plus customer. If the model output fails validation, the worker assigns REVIEW and escalates it. The application decides priority and never executes the suggested action.

![The order value alone qualifies OP-1042 for escalation.](images/shot13.png)

*The order value alone qualifies OP-1042 for escalation.*

![OP-1051 stays on the standard path.](images/shot14.png)

*OP-1051 stays on the standard path.*

### 7. Try a second prompt and roll back

Run this once after the suite. The script publishes a second version of the worker and assigns it 10% of the live alias traffic. Both versions use the same model.

```bash
python3 -u lab.py canary
```

![The script restores the alias in a finally block.](images/aws4.png)

*The script restores the alias in a finally block.*

![Two of forty lightweight probes reached v2. Weights are probabilities.](images/shot19.png)

*Two of forty lightweight probes reached v2. Weights are probabilities.*

The probes stop before inference. To compare actual answers, the script then calls each version directly with the same complaint and a fresh event ID. Look at how the second prompt changes the wording.

![Version 1 asks for a concise recommendation.](images/shot20.png)

*Version 1 asks for a concise recommendation.*

![Version 2 asks for an action verb and the issue.](images/shot21.png)

*Version 2 asks for an action verb and the issue.*

![A final probe reaches v1. The rollback changes live and leaves $LATEST untouched.](images/shot22.png)

*A final probe reaches v1. The rollback changes live and leaves $LATEST untouched.*

### 8. Trace the workflow and confirm delivery

Run audit. If the logs have not arrived yet, repeat this command after a minute. Open **Step Functions → State machines**, choose the orderpulse machine and match the event ID in each execution input.

```bash
python3 -u lab.py audit
```

![Three workflows, four logged classifications and one distinct alert ID.](images/aws5.png)

*Three workflows, four logged classifications and one distinct alert ID.*

![The HIGH branch includes Notify.](images/shot15.png)

*The HIGH branch includes Notify.*

![The price case skips Notify.](images/shot16.png)

*The price case skips Notify.*

Select the execution ending in -retry by its input ID. Expand Classify. The worker changes RECEIVED to RETRY and raises TransientLabError before inference. Step Functions waits two seconds before trying again. A second retry would wait four seconds.

![One failed invocation and a successful execution in 2,924 ms.](images/shot17.png)

*One failed invocation and a successful execution in 2,924 ms.*

```bash
jq '.logs[] | {id,request,tokens}' run.json
jq '.alerts' run.json
```

![Match the async ID to the SQS message and its Bedrock request to the stored result.](images/shot18.png)

*Match the async ID to the SQS message and its Bedrock request to the stored result.*

The synchronous path bypasses SNS. The two pinned calls have separate IDs and fall outside the log filter. Audit samples SQS and lists distinct matching IDs, so a single entry cannot prove exactly-once delivery.

### 9. Explore your own run offline

Generate the same 22 interactive views shown here. In CloudShell choose **Actions → Download file**, paste the path printed by realpath and open the downloaded HTML locally. Select a section on the left or use Next. The dashboard reads a snapshot and makes no AWS calls.

```bash
python3 dashboard.py run.json
realpath orderpulse.html
```

For a free walkthrough, clone the repository locally and run **python3 dashboard.py** with Python 3.9+ to load [sample.json](sample.json). You can skip deployment entirely.

### 10. Delete the stack

```bash
python3 -u lab.py destroy
```

Wait for DELETE_COMPLETE and confirm the stack appears under **CloudFormation → Stacks → Deleted**. This removes the API, Lambda functions and versions, queues, topic, event bus, workflow, table, roles and dedicated log groups. Keep your report if you want to review it later. Remove the temporary clone when done.

## Troubleshooting and production considerations

- **Deployment failed** — run python3 lab.py events before destroy. Check IAM permissions and the selected account. If the local pointer is lost, delete the matching orderpulse stack from CloudFormation.
- **Unexpected 403 on the first request** — allow time for usage plan propagation. Verify the API key association and clock. A deliberate INVALID_SIGNATURE later is expected.
- **202 without a result** — check rule matches, failed invocations, workflow history and worker logs. A successful publish does not guarantee downstream execution.

The receipt and event publication are separate writes. A crash between them can leave RECEIVED stranded. A worker failure after claiming an event can leave RUNNING stranded. For production, consider a transactional outbox, timed leases, a dead-letter queue and reconciliation. Rotate secrets, restrict access to execution history and remove the retry test flag.

## Exam tips and takeaway

EventBridge routes events. Step Functions owns the decision and retry history. The usage plan meters the caller, while the Lambda alias controls release exposure. In this store, a receipt lets the shopper move on while support receives the triage result separately.

[PutEvents](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-putevents.html) · [Usage plans](https://docs.aws.amazon.com/apigateway/latest/developerguide/api-gateway-api-usage-plans.html) · [Lambda aliases](https://docs.aws.amazon.com/lambda/latest/dg/configuring-alias-routing.html) · [Step Functions](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html) · [Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html)
