# Demo transcript: demo

## 00:00  Architecture

Project five of the series: durable agents. A customer refund is a Temporal workflow. It hands the work to four agents that speak the A2A protocol: triage, ledger, policy and comms. They run on the platform from the earlier projects: the MCP gateway for data, the LLM door for models, Presidio for personal data. Large refunds wait for a person on a durable timer. The refund itself is an activity that heartbeats and is idempotent, so a worker can die at any step and the money still moves exactly once.

## 00:36  A2A agents

Each agent publishes an A2A agent card that declares a bearer token scheme. The SDK declares it but does not enforce it, so each agent checks the Keycloak token itself. No token: four oh one. A valid token without the orchestrator role: four oh three. And a network policy lets only the Temporal workers open a connection.

## 00:56  An automatic refund

On the refund desk, a customer says order eighty one arrived with a cracked screen. Opening the case starts a workflow. Triage masks the email before the model sees it and classifies the request as damaged. The ledger agent reads the order through the MCP gateway. Policy is code: within thirty days and under five thousand dollars, so it approves, and the model only writes the explanation. The refund is paid, and comms drafts the reply. The workflow puts the customer's name back in; no model ever saw it.

## 01:31  A person decides

Order four seventy seven is over nine thousand dollars. Policy says a person must decide. The workflow parks on a durable timer. Nothing is held in a worker's memory, and every minute a reminder is recorded. Alice, an admin, reads the reasons and approves. That approval is a signal into the workflow, which picks up exactly where it stopped.

## 02:03  Kill the paying worker

Now the failure that matters. A new case is auto approved, and the payment provider is slow. The moment the refund row is written, the money has moved, the drill force deletes the worker that wrote it. No graceful shutdown. Temporal misses the heartbeats and, after eight seconds, retries the activity on the other worker. The retry finds the row for this case and returns it instead of paying again. One refund, two attempts, and the workflow finishes as if nothing happened.

## 02:45  Temporal Web UI

Temporal's own Web UI, behind the same Keycloak sign-in, shows the timeline: each A2A call as an activity, the timer and the reminder, the signal, the refund, and every event that a new worker replays to carry on.

## 03:02  Wrap-up

In the repository: the workflow and its time skipping tests, the agents and the A2A kit, the desk, the Helm values, the kill drill, and the lessons, including a self call in Temporal's frontend that timed out through its own service. The pattern: durable steps, idempotent side effects, rules for money and models for words. Next in the series: voice. Thanks for watching.
