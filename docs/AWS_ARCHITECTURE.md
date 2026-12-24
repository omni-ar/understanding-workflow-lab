# How this would run on AWS (architecture note, not deployed)

Nothing here has been built, deployed or billed. It maps the local system onto public AWS
services, so that the design choices can be discussed concretely. Each claim is marked:

- **[docs]** read in official AWS documentation on 24 December 2026, with the page named.
- **[unverified]** general understanding that I could not confirm against current
  documentation. Check it before relying on it.

## 1. The request path, locally and hosted

```
LOCAL (today)
  engineer at a terminal
    -> engflow agent run --as usr-mira          (identity: a saved demo session token)
    -> Strands Agent (model: Ollama / Gemini / Anthropic)
    -> MCP client --stdio--> engflow MCP server (one process per user)
    -> workflows -> SQLite

HOSTED (sketch)
  engineer in a web app
    -> sign-in (e.g. Amazon Cognito) -> access token (JWT)
    -> agent service running Strands, calling Amazon Bedrock (Converse API) for inference
    -> MCP over HTTP to a tool endpoint that checks the token on every request
       (AgentCore Gateway in front, or the MCP server hosted directly)
    -> engflow workflows -> a managed relational database
    -> logs and traces in CloudWatch
```

The one rule that must survive the move: **identity comes from the authenticated transport,
never from a tool argument.** Locally the process boundary gives us that for free. Hosted, every
request has to carry a token that the tool side verifies before any workflow runs.

## 2. Component by component

| Concern | Local today | Hosted option | Notes |
|---|---|---|---|
| User sign-in | Demo passcode, saved session token | Amazon Cognito user pool, or the company's identity provider through federation | **[unverified]** standard pattern |
| Model inference | Ollama / Gemini / Anthropic via Strands | Amazon Bedrock through Strands' `BedrockModel` | Strands uses boto3 for credentials and takes `model_id` and `region_name` (Strands docs) |
| Model permission | API key or local process | An IAM role allowed `bedrock:InvokeModel` (Converse) and `bedrock:InvokeModelWithResponseStream` (ConverseStream) | **[docs]** "Converse API" page in the Bedrock user guide |
| Tool access for agents | Stdio MCP server | AgentCore Gateway: "a fully managed AI gateway that provides a single, secure entry point for agentic traffic"; it "converts APIs, Lambda functions, and existing services into Model Context Protocol (MCP)-compatible tools" | **[docs]** AgentCore Gateway page. Its inbound side "manages OAuth authorization"; its outbound side "handles credential injection for each tool" |
| Running the agent | A Python process on a laptop | AgentCore Runtime | **[unverified]** a managed runtime for agents with isolated sessions. The Runtime pages did not render for me |
| Agent identity and outbound credentials | Environment variable to the server | AgentCore Identity | **[unverified]** |
| Logs and traces | `var/logs`, run records, the audit table | CloudWatch logs and metrics; OpenTelemetry traces (Strands emits OpenTelemetry) | **[unverified]** for AgentCore Observability specifics |
| Business data | SQLite file | A managed relational database (e.g. Amazon RDS / Aurora) | The engine's transactions and constraints carry over; SQLite triggers become database triggers or application checks |

## 3. Least-privilege permission for inference

The agent's role should be able to call exactly one model, and nothing else in Bedrock. The
Bedrock guide says: "To restrict access to a specific model, replace the InvokeModel statement's
Resource with the specific model and inference profile ARNs." **[docs]** ("Identity-based policy
examples" page). A sketch:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeOneModelOnly",
      "Effect": "Allow",
      "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      "Resource": [
        "arn:aws:bedrock:<region>::foundation-model/<model-id>",
        "arn:aws:bedrock:<region>:<account-id>:inference-profile/<profile-id>"
      ]
    }
  ]
}
```

ARN shapes from the same page: foundation models `arn:aws:bedrock:*::foundation-model/*`,
inference profiles `arn:aws:bedrock:<region>:<account-id>:inference-profile/*`. **[docs]**

An **inference profile** "define[s] a model and one or more Regions to which the inference profile
can route model invocation requests"; with cross-Region inference it "distributes model
invocation requests across these Regions". **[docs]** ("Inference profiles" page). That is why
a policy may need both the profile ARN and the model ARNs in each Region it can route to.

What this policy does **not** give the agent: any engflow permission. The model can call Bedrock;
only the tool service can touch engineering data, and only for the user in the token.

## 4. What would change in the code

| Area | Change | Why |
|---|---|---|
| `tools/client.py`, `tools/server.py` | Stdio launcher replaced by an HTTP MCP endpoint; the server validates a JWT on every request and maps it to a user before any tool runs (`MCPServer` already has a `token_verifier` hook) | One long-lived server serves many users; the process can no longer be the identity boundary |
| `security/identity.py` | Demo passcodes replaced by token validation against the identity provider | Real authentication |
| `agent/models.py` | `BedrockModel` with an explicit region and model id | Already present; needs a role, not keys |
| `store/` | SQLite replaced by a managed database; migrations kept | Concurrency across many hosts |
| Audit | Also shipped to a log service that the application cannot rewrite | Today's audit table is append-only to the application, not tamper-evident |
| Nothing in `domain/` or `workflows/` | No change | The rules do not depend on where they run, which is the point of the layering |

## 5. Costs and risks to think about (no numbers)

- Bedrock bills per input and output token; agent loops multiply that by the number of model
  calls per request. The run records already count tokens per run, which is what a budget needs.
- AWS Budgets alarms notify; they do not stop spending.
- Hosted tool endpoints are reachable over a network, so rate limits, request size limits and
  per-user quotas move from "nice to have" to required.
- A hosted model sees whatever the tools return. Document text is still untrusted data.

## 6. Status

Not built. The local system was designed so that this move changes the edges (identity,
transport, storage, model provider) and leaves the rules in `domain/` and `workflows/` alone.
