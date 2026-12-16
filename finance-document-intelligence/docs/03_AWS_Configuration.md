# 03. AWS Configuration

> Verified in Milestone 2 and re-checked by the 13 live tests since: every item below was checked against the live AWS account with **read-only** calls, using
> the application's own guarded clients. Nothing in AWS was created, changed or deleted (timestamps of the Agent
> Context, Knowledge Base, data source, ontology and connection were compared before and after).
> Re-run the checks any time with `python scripts\verify_aws.py --online`.

## Existing resources (reused, never created or modified)

| Resource | Value | Verified |
|----------|-------|----------|
| AWS Region | `us-east-1` | yes |
| AWS account | `106611079163` | yes (`sts:GetCallerIdentity`) |
| S3 bucket | `finance-document-agent-poc-106611079163`, region `us-east-1` | yes (`ListObjectsV2`, bucket region header) |
| S3 prefix | `finance-document-agent-poc/` | yes |
| Documents | 12 PDF files, 3 in each of 4 folders (see below) | yes |
| Bedrock Knowledge Base | `SW7YW3JPGC`, name `finance-document-agent-kb`, type **MANAGED**, status `ACTIVE` | yes |
| Bedrock Data Source | `JUP9M9R26N`, name `finance-documents-s3`, managed S3 connector for the same prefix, status `AVAILABLE` | yes |
| Latest ingestion job | `COMPLETE`, 12 documents scanned, 0 failed | yes |
| AWS Context Agent Context | `ac-d318c6d551fd4834a2fc66c68cea1c24`, name `finance-document-agent-context-v2`, status `ACTIVE` (the first context, `finance-document-agent-context`, was deleted on 16 December 2026) | yes |
| AWS Context connection | `finance-document-connection` (`conn-fad9837ca724412dad9e394abd478365`), type `BEDROCK_KNOWLEDGE_BASE`, points at `SW7YW3JPGC`, status `ACTIVE` | yes |
| Ontology | `Finance-Document-Ontology` (`ont-0a40a6f2b788417f9d1b8d1256bf0e68`), v1.0.0, `PUBLISHED`, 11 node types, 27 edge types | yes |
| Trace analysis | `DISABLED` on the Agent Context. The app does not call Context agentic retrieval, so it stores no traces | yes |

### Documents in S3

| Folder (= document category) | Files |
|------------------------------|-------|
| `contracts/` | `CNT-001`, `CNT-002`, `CNT-003` (supplier contracts) |
| `invoices/` | `INV-001`, `INV-002`, `INV-003` (supplier invoices) |
| `payment_policies/` | `POL-001`, `POL-002`, `POL-003` |
| `payment_reports/` | `PAY-001`, `PAY-002`, `PAY-003` |

- Each PDF is 2.7 to 3 KB and one page. The first PDF checked had `Content-Type: application/pdf`, no forced-download header
  and SSE-S3 encryption; the preview test below confirmed the same headers for a second PDF.
- The prefix also contains five zero-byte folder-marker objects (the prefix root and four folders). Keys ending in `/`
  are ignored.
- The bucket holds nothing outside the prefix.
- Every page carries the footer "SYNTHETIC POC DATA - NOT A REAL FINANCIAL RECORD". The data is fictional.

## Application configuration

`backend/.env` (copied from `backend/.env.example`, git-ignored):

| Variable | Value | Notes |
|----------|-------|-------|
| `AWS_REGION` | `us-east-1` | |
| `S3_BUCKET_NAME` | `finance-document-agent-poc-106611079163` | |
| `S3_PREFIX` | `finance-document-agent-poc/` | A trailing `/` is added if missing |
| `BEDROCK_KNOWLEDGE_BASE_ID` | `SW7YW3JPGC` | |
| `BEDROCK_DATA_SOURCE_ID` | `JUP9M9R26N` | Needed by `GetDocumentContent` |
| `AWS_CONTEXT_AGENT_CONTEXT_ID` | `ac-d318c6d551fd4834a2fc66c68cea1c24` | |
| `AWS_CONTEXT_CONNECTION_NAME` | `finance-document-connection` | |
| `FRONTEND_ORIGIN` | `http://localhost:5173` | CORS origin (the `127.0.0.1` twin is allowed too) |
| `PREVIEW_URL_EXPIRY_SECONDS` | `300` (optional) | Allowed range 60 to 900 |

A unit test checks that `.env.example` matches the identifiers above exactly.

## The Agent Context and its readiness

The Agent Context id is configured in **one place**: `AWS_CONTEXT_AGENT_CONTEXT_ID` in `backend/.env` (`backend/.env.example` holds a
placeholder). Every Context call (search, traversal, change-set reads, `AgenticRetrieveStream`) takes it from `Settings`; no source
file contains an id, and a test fails if one does. After changing it, **restart the backend**: the settings are read once.

The current context is `finance-document-agent-context-v2` (`ac-d318c6d551fd4834a2fc66c68cea1c24`, us-east-1, account 106611079163). It uses the existing
connection `finance-document-connection` (`conn-fad9837ca724412dad9e394abd478365`, `BEDROCK_KNOWLEDGE_BASE`, ACTIVE) and the AWS
managed ontology `enterprise`, not the custom ontology the first context had. Check the id with
`aws context list-agent-contexts --region us-east-1`; a typed id that differs by one digit is reported as "not found".

Before a question is sent to AWS Context, `GET /api/context/readiness` logic (`app/services/context_readiness.py`) checks, in order, and
stops at the first that fails with a message that says what to do: the id is configured and shaped `ac-` + 32 hex digits; the context
exists and its ARN is in the configured region; its status is ACTIVE; a connection is mapped and every mapped connection is ACTIVE;
and the first ingestion is published (at least one PUBLISHED change set generated by the data-source extraction, or ingestion). A
not-ready context is shown in the AI Assistant as an error with that message, never as an empty answer, and no retrieval is sent. The
result is remembered for 60 seconds (10 seconds when not ready). Only `GetAgentContext`, `ListConnections` and `ListChangeSets` are used.

## Credentials

- The backend uses the standard AWS CLI credential chain. In this account the identity is an IAM Identity Center
  (SSO) `AdministratorAccess` role, with credentials from the shared credentials file.
- No access key, secret key or session token is stored in code, `.env`, logs or API responses.
- Temporary credentials expire. When they do, API calls return `503 aws_credentials_unavailable`. Run `aws login`
  (or `aws sso login`), then restart the backend so it picks up the new credentials.
- Presigned preview URLs are signed with the same temporary credentials (they contain `X-Amz-Security-Token`), so a
  preview link also stops working when those credentials expire, even before its own 5-minute expiry.

## Read-only enforcement

Because the current role is an administrator, IAM alone would not stop a mistaken write. The rule is therefore
enforced inside the application: `app/aws/read_only_guard.py` registers a check on every boto3 client that rejects
any operation not on an explicit allowlist, **before** the request is built or signed. This was tested by removing the
guard and pointing the SDK at a closed local port: with the guard `put_object` is blocked, without it the SDK
attempts the request.

The allowlist is the exact inventory of AWS operations the application uses. Each one was checked against the official
AWS service authorization reference, and none authorizes a write-level IAM action:

| Client | Operation | IAM action(s) |
|--------|-----------|---------------|
| sts | `GetCallerIdentity` | none required |
| s3 | `ListObjectsV2` | `s3:ListBucket` |
| s3 | `HeadObject`, `GetObject` (and the presigned `GET`) | `s3:GetObject` |
| bedrock-agent | `GetKnowledgeBase`, `GetDataSource`, `ListIngestionJobs`, `GetIngestionJob`, `ListKnowledgeBaseDocuments` | `bedrock:<same name>` (resource: the knowledge base ARN) |
| bedrock-agent-runtime | `Retrieve` | `bedrock:Retrieve` |
| bedrock-agent-runtime | `AgenticRetrieveStream` | `bedrock:AgenticRetrieveStream` and `bedrock:Retrieve` |
| bedrock-agent-runtime | `GetDocumentContent` | `bedrock:GetDocumentContent` |
| context | `GetAgentContext`, `ListConnections`, `ListOntologies`, `GetOntology` | `context:<same name>` |
| context | `SearchAgentContext`, `TraverseAgentContext` | `context:SearchAgentContext`, `context:TraverseAgentContext` (resource: the Agent Context ARN) |
| context | `ListChangeSets`, `ListChangeSetOperations` | `context:ListChangeSets`, `context:ListChangeSetOperations` (List access level; resource: the Agent Context ARN). Approved in Milestone 3 to see how a document reached the graph |

The list is pinned by a test, so adding an operation requires editing the test as well.

Deliberately blocked:

- `RetrieveAndGenerate`: the IAM reference classifies `bedrock:RetrieveAndGenerate` as write-level, and the SDK documents
  that it cannot be used with managed knowledge bases.
- `context:AgenticRetrieve` and `context:AgenticRetrieveStream`: read-level, but they store a trace unless `emitTrace` is
  disabled, and the assistant uses the Bedrock Knowledge Base API instead.
- `ExecuteSql`: queries Glue Data Catalog tables only.
- `HeadBucket`: needs a prefix-less `s3:ListBucket`, which a prefix-scoped policy would not grant.
- Every `Create*`, `Update*`, `Delete*`, `Put*`, `Start*`, `Cancel*`, `Accept*`, `Reject*`, `Tag*` and `Untag*` operation,
  except the approved writes below.

### Approved writes

The upload workflow needs a small number of writes. Each is listed by name in `APPROVED_WRITE_OPERATIONS`
(`app/aws/read_only_guard.py`), pinned by `tests/test_read_only_guard.py`, and nothing else is allowed:

| Client | Operation | IAM action | Added in | What it does |
|--------|-----------|------------|----------|--------------|
| s3 | `DeleteObject` | `s3:DeleteObject` on `finance-document-agent-poc/*` | Document deletion | Deletes **one** existing document. The guard refuses the call unless it names the configured bucket and one key inside the configured prefix (not a folder, no `..`), with no version id or any other option, and the service refuses it unless `DOCUMENT_DELETION_ENABLED=true`. `DeleteObjects` stays blocked, and so does a presigned delete link. The bucket has no versioning, so the delete is permanent. |
| context | `CreateChangeSet`, `AcceptCurationProposal`, `RejectCurationProposal` | `context:CreateChangeSet`, `context:AcceptCurationProposal`, `context:RejectCurationProposal` | Graph cleanup | Delete operations on named business nodes only, held for review and accepted separately. Off unless `CONTEXT_GRAPH_DELETION_ENABLED=true`; see "Graph cleanup and reconciliation". |
| s3 | `PutObject` | `s3:PutObject` on `finance-document-agent-poc/*` | Milestone 1 | Stores a **new** document. The request carries `If-None-Match: *`, so S3 refuses it when the key exists: an existing object is never overwritten. It carries a SHA-256 that S3 verifies. |

A presigned URL for `PutObject` is refused by the guard, so no one can be handed a link that writes to the bucket.
Apart from the one-object delete listed next (off unless `DOCUMENT_DELETION_ENABLED=true`), no operation can delete, copy, tag or change the ACL of an object, and no bucket setting can be changed.
| bedrock-agent | `StartIngestionJob` | `bedrock:StartIngestionJob` on the knowledge base **and** `bedrock:AssociateThirdPartyKnowledgeBase` (resource `*`) | Milestone 2 | Asks the existing data source to read the S3 prefix again so a new document is indexed. It changes no configuration, and it is only called when the document is not already indexed and no job that includes it is running. |

`AssociateThirdPartyKnowledgeBase` is a permission-only IAM action with no resource type. The AWS authorization reference
lists it as required by `StartIngestionJob`; whether this managed connector really needs it was **not** tested under a
restricted role (the current role is an administrator). If a narrower role is denied, the error names the missing action.
Not approved and blocked by tests: `StopIngestionJob`, `IngestKnowledgeBaseDocuments`, `DeleteKnowledgeBaseDocuments`,
and every `Create*`, `Update*` and `Delete*` of a data source or knowledge base.

## Document deletion (off by default)

`DOCUMENT_DELETION_ENABLED` is `false` unless the operator sets it. While it is false, no delete request is accepted, the
Delete buttons are disabled and no S3 or ingestion call is made. When it is true, deleting a document runs these steps in a
background worker, and the screen follows them:

| Step | Calls (all through the guarded clients) | Success means |
|------|-----------------------------------------|---------------|
| 0. Check (read only) | `HeadObject`; `SearchAgentContext` and `TraverseAgentContext` to find the Document node and the entities connected only to it | The document is inside the configured prefix, the typed file name matches, and no other deletion of it is running |
| 1. S3 | `DeleteObject` for the one key, then `HeadObject` | The object no longer exists. A failure stops everything; S3 deletion is never retried |
| 2. Knowledge Base | `StartIngestionJob` (after waiting for a running job), `GetIngestionJob`, `ListKnowledgeBaseDocuments` | The job completed **and** the Knowledge Base no longer lists the document (limit `INGESTION_TIMEOUT_SECONDS`, then `INDEXING_GRACE_SECONDS`) |
| 3. AWS Context | `SearchAgentContext` until the Document node is gone (limit `CONTEXT_VERIFICATION_TIMEOUT_SECONDS`); `TraverseAgentContext` to find orphan candidates | The Document node is no longer in the graph |

The overall status is `completed` only when all three steps are verified. If the Knowledge Base step or the Context step does
not succeed, the status is `partially_completed`, never `completed`, and that step (only) can be retried from the screen or with
`POST /api/documents/deletions/{operation_id}/retry`. A retry is refused unless S3 is recorded as deleted, and it never calls S3.

**AWS Context and deletions (observed on 15 December 2026).** AWS Context has no document-level delete and no operation that
refreshes a connection (see "How a new document reaches the graph" below). The connection itself removes the **Document** node
of a deleted document, usually a few minutes after the ingestion job finished (the newest change sets were `DATA_SOURCE_EXTRACTION`
sets with one `delete` operation per Document node, plus the `canonical:` entity-resolution nodes). It does **not** remove the
entities extracted from the document (suppliers, contracts, payment policies, purchase orders...). They stay stored with no
relationship, so a search and traversal can no longer reach them: after every document was deleted the application's graph showed
116 entities, the AWS console showed 144, and a replay of the change-set history showed 26 such entities still stored. The
ontology schema (classes, properties and their `domain`/`range` links), the retrieval instruction and the API node are not
document data and stay.
The wait can be long (a new document once took 13 minutes), so the Context step may show `pending_reconciliation` for a
while; it checks again on retry. Once the Document node is gone, a **dry-run cleanup plan** is made for the document (see
"Graph cleanup" below). The deletion is `partially_completed` with the Context step `cleanup_pending` until that plan is approved
and verified; it is never reported `completed` while entities that only this document referenced are still stored.
Every operation, step result, error and retry is kept in `backend/data/operations.db` (SQLite; no credentials, no presigned
links). An operation that was running when the backend stopped is shown as interrupted and can be retried from the unfinished step.
## Graph cleanup and reconciliation (dry run by default)

**What it removes.** Only entities that were extracted from documents that no longer exist. An entity is deleted only when all
of these hold, each checked in code (`app/services/graph_cleanup.py`) and by tests (`tests/test_graph_cleanup.py`):

1. it is a business node (`<type>:<16 hex digits>`, for example `supplier:3ecd33af1f94bafb`) written **only** by the
   data-source extraction (an entity edited by hand is kept);
2. the change-set history shows at least one Document node it belonged to, and **every** such document is gone from S3 (a
   document that exists again, or belongs to another bucket, counts as live: the entity is kept);
3. it has no relationship to an entity that is kept (decided repeatedly until nothing changes);
4. a live `TraverseAgentContext` shows nothing the history does not explain, and its relationships could be read completely.

A missing Document node never means its entities can go: the node is only the starting point for looking at the history.
Never candidates, whatever is asked: ontology classes and properties, datatype nodes, the retrieval instruction, the API node,
`canonical:` nodes and Document nodes. The SDK guard refuses a request that names one (`ContextWriteScope`).
A plan is also **blocked** (it can be read, not executed) while a change set is in flight, a Knowledge Base ingestion job is
running, or a PDF in S3 has not been processed by AWS Context yet, because its entities could link to existing ones.

**How the graph is read.** There is no "list all nodes" call, so `ListChangeSets` and `ListChangeSetOperations` are replayed in
order (`app/services/graph_ledger.py`). The replay is an inference from the history, not a read of the store: that is why every
candidate is cross-checked with a live traversal and kept when the two disagree. Nothing is written to read it.

**The workflow (three explicit steps).**

| Step | Call | Writes to AWS? |
|------|------|----------------|
| Dry run: `POST /api/documents/cleanup/plans` (also made automatically for each deleted document) | change-set history, S3 listing, ingestion jobs, traversals | No. Lists what would be deleted and what is kept, with the reason for each, and a plan hash |
| Draft: `POST .../{plan_id}/draft` with the plan hash | writes a **backup file** (`GRAPH_BACKUP_DIR`, typed properties, edges, SHA-256, re-read to verify) and **then** `CreateChangeSet` with only `delete` operations | Yes, only with `CONTEXT_GRAPH_DELETION_ENABLED=true`. The change set is held for review |
| Publish: `POST .../{plan_id}/publish` with the plan hash | lists the held operations again, then `AcceptCurationProposal` | Yes, same switch. Only after you approve |

`POST .../{plan_id}/reject` discards a dry run or rejects the held change set. After publishing, the graph is read again: the
planned nodes must be gone, every node that was kept must still be there, and the ontology counts must be unchanged; otherwise the
plan is `failed` with the reason. `POST .../{plan_id}/verify` repeats that check (read only). Every step is in the audit trail
of the same operations database (`cleanup_plans`, `cleanup_events`, and mirrored into the deletion operation's history).

**DRAFT is not a state you can request.** `CreateChangeSet` returns `PENDING` (held for review by a curation policy) or
`PUBLISHED` (applied at once). Whether a change set is held depends only on the curation policies **associated with the agent
context**. The application reads them before any write (`ListCurationPolicies` with the agent context id, then
`GetCurationPolicy` at the published version) and accepts a policy only when it is ACTIVE, published, and has a Cedar `forbid`
rule for `PublishChangeSet` that names `DIRECT_MODIFICATION` (or has no condition at all), with no narrowed principal or
resource, no `unless`, no `!=` and no extra condition (`app/services/curation_policy.py`; anything it cannot read counts as "does
not hold"). `GET /api/documents/cleanup/readiness` shows the result, the plan carries it as `review_hold`, and the draft is
refused with `no_holding_policy` unless it says `held: true`; `CONTEXT_REVIEW_HOLD_CONFIRMED=true` is required as well.
**Read on 15 December 2026:** the only associated policy, `system-default-curation-policy`, holds only `TRACE_ANALYSIS` and
`ONTOLOGY_GROUNDING`. So **no policy holds direct changes today, and a cleanup change set would be applied at once**; the
application therefore cannot create one. Creating and associating a holding policy (`CreateCurationPolicy`,
`CreateCurationPolicyVersion`, `AssociateCurationPolicy`) is an AWS change this application never makes: the operator does it in
AWS. The policy text is a reading, not a Cedar evaluation, so the first held change set is the real proof: the draft step expects
`PENDING`, lists every operation of the held change set, compares them with the plan (any difference rejects it, never accepts it),
and a second, separate approval accepts it. If AWS applies a change set without holding it anyway, the plan records
`applied_without_review`, and the backup file lists what was deleted so that it can be restored with `put` operations.

**The dry-run report is kept in the project:** `docs/reports/graph-cleanup-dry-run.md` (every entity id, name, type, source
document and its Document node id, and the reason) and `docs/reports/graph-cleanup-dry-run.json` (the complete plan). Refresh
both, read only, with `cd backend; .\.venv\Scripts\python.exe scripts\export_cleanup_plan.py` (it refuses to run while graph
deletion is on).

**Documents deleted straight from S3.** The application cannot see a deletion made in the console or by a script.
`GET /api/documents/reconciliation` (read only) compares S3 with the Knowledge Base listing and the change-set history and lists
documents the Knowledge Base still indexes or whose Document node is still in the graph; `POST /api/documents/reconciliation/run`
(needs `DOCUMENT_DELETION_ENABLED=true`) runs the Knowledge Base and Context steps for them as an operation with origin
`s3_direct`. S3 is never touched for these: the object must already be absent. The run is idempotent, so an S3 `Object Deleted`
event through EventBridge, EventBridge Scheduler or a cron job can call it; those AWS-side pieces were not created. Choosing
between them: an event gives an immediate reaction but needs a rule, a target and a reachable endpoint; a schedule is simpler but
delayed; the on-demand scan needs nothing in AWS and is what the Documents page uses.

Settings (all off or conservative by default; see `backend/.env.example`):

| Variable | Default | Meaning |
|----------|---------|---------|
| `CONTEXT_GRAPH_DELETION_ENABLED` | `false` | Allows the draft and the approval. The guard blocks `CreateChangeSet`, `AcceptCurationProposal` and `RejectCurationProposal` while false |
| `CONTEXT_REVIEW_HOLD_CONFIRMED` | `false` | You confirm a policy holds direct changes for review |
| `GRAPH_BACKUP_DIR` | `data/graph_backups` | Where the backup is written before a change set is created |
| `GRAPH_CLEANUP_MAX_NODES` | `100` | A larger plan is refused, not truncated |

Added permissions (only when graph deletion is on): `context:CreateChangeSet`, `context:AcceptCurationProposal`,
`context:RejectCurationProposal`; reads: `context:GetChangeSet`, `context:ListCurationPolicies`, `context:GetCurationPolicy`,
`context:ListCurationProposals`, `context:GetCurationProposal`.

## Required IAM permissions (minimum policy for the application identity)

Everything above succeeded in this account because the role is an administrator, so **no missing permission was observed
here**. The list below is derived from the AWS reference. A narrower role has not been tested against it.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::finance-document-agent-poc-106611079163",
      "Condition": { "StringLike": { "s3:prefix": ["finance-document-agent-poc/*", "finance-document-agent-poc/"] } } },
    { "Effect": "Allow", "Action": ["s3:GetObject"],
      "Resource": "arn:aws:s3:::finance-document-agent-poc-106611079163/finance-document-agent-poc/*" },
    { "Sid": "UploadNewDocuments", "Effect": "Allow", "Action": ["s3:PutObject"],
      "Resource": "arn:aws:s3:::finance-document-agent-poc-106611079163/finance-document-agent-poc/*" },
    { "Sid": "DeleteOneDocumentOnlyWhenDeletionIsEnabled", "Effect": "Allow", "Action": ["s3:DeleteObject"],
      "Resource": "arn:aws:s3:::finance-document-agent-poc-106611079163/finance-document-agent-poc/*" },
    { "Effect": "Allow",
      "Action": ["bedrock:GetKnowledgeBase", "bedrock:GetDataSource", "bedrock:ListIngestionJobs", "bedrock:GetIngestionJob",
                 "bedrock:ListKnowledgeBaseDocuments", "bedrock:StartIngestionJob", "bedrock:Retrieve"],
      "Resource": "arn:aws:bedrock:us-east-1:106611079163:knowledge-base/SW7YW3JPGC" },
    { "Effect": "Allow",
      "Action": ["bedrock:GetDocumentContent", "bedrock:AgenticRetrieveStream"],
      "Resource": "*" },
    { "Sid": "StartIngestionNeedsThisToo", "Effect": "Allow",
      "Action": ["bedrock:AssociateThirdPartyKnowledgeBase"],
      "Resource": "*" },
    { "Effect": "Allow",
      "Action": ["context:GetAgentContext", "context:SearchAgentContext", "context:TraverseAgentContext",
                 "context:ListChangeSets", "context:ListChangeSetOperations"],
      "Resource": "arn:aws:context:us-east-1:106611079163:agent-context/ac-d318c6d551fd4834a2fc66c68cea1c24" },
    { "Effect": "Allow",
      "Action": ["context:ListConnections", "context:ListOntologies", "context:GetOntology"],
      "Resource": "*" }
  ]
}
```

Notes and unconfirmed points:

- The Bedrock blog on agentic retrieval also lists `bedrock:InvokeModelWithResponseStream` for the planner model. The
  assistant uses the service-managed model, and this was **not** tested with a restricted role, so it is unconfirmed whether
  that action is needed. If `AgenticRetrieveStream` returns `AccessDenied` for a narrower role, the error message names the
  missing action.
- Resource scoping in the policy follows the supported resource types in the AWS service authorization reference (checked in
  Milestone 2). `bedrock:GetDocumentContent`, `bedrock:AgenticRetrieveStream`, `context:ListConnections` and
  `context:ListOntologies` support no resource-level scoping, so they need `"Resource": "*"`; scoping them to a knowledge base
  ARN would make the call fail. `context:GetOntology` supports the `ontology` resource type, and `"*"` is used for it to keep
  the policy short. The policy itself was not run under a restricted role.
- The application never changes IAM roles or policies. If something is missing, it is reported to you for approval.

## How a new document reaches the graph (verified live on 13 December 2026)

There is **no API call that makes AWS Context process a document**, and none is needed. The connection's ingestion role is
the one the Knowledge Base (the "data producer") assumes to push data into the agent context. Observed with the test invoice
`INV-TEST-2026-004_supplier_invoice_clean.pdf`:

| Time (UTC) | Event |
|---|---|
| 17:21:51 | The PDF was uploaded to S3. Nothing else happened: S3 does not sync into the Knowledge Base on its own |
| 17:50:52 | `StartIngestionJob` (job `DXGYUXBJYK`) |
| 17:53:15 | The Knowledge Base lists the document as `INDEXED` |
| 17:53:21 to 17:53:23 | AWS Context publishes one `DATA_SOURCE_EXTRACTION` change set, `cs-9d9f1ae49ab5168606a6baf305b57ce9`: 5 `put` operations (1 Document node, 2 Supplier nodes, 2 `Related To` edges) |
| 17:53:24 | The ingestion job completes (scanned 13, indexed 1, modified 0, deleted 0, failed 0) |
| to 18:13 | No `ENTITY_RESOLUTION` change set. The first time (9 December) it followed extraction by about 9.5 minutes |

So Context extraction is automatic and happens **while the Knowledge Base indexes**, a few seconds before the job is reported
complete. The graph grew from 146 to 149 nodes and from 219 to 221 edges, which is exactly the five operations. The 146
existing nodes and 219 edges were not touched.

What the extraction produced for this invoice: the Document node, and two Supplier nodes with different spellings
("POC Demo Supplies" and "POC Demo Supplies Pvt"), each linked to the document. It produced **no Invoice and no Purchase Order
entity**, although the ontology defines both types. The same is true of the three existing invoices (the `Invoice` type
has no entity), so this is how the extraction behaves with this ontology and `extractionDepth: STANDARD`, not a failure.
The two supplier nodes were not merged: entity resolution had not run 20 minutes later. Whether and when it runs is decided by AWS Context.

Change sets can be read with `ListChangeSets` (one call per status: DRAFT, PENDING, AUTHORIZED, SUPPRESSED, PUBLISHED,
FAILED; newest first) and `ListChangeSetOperations`, which is how "Context has processed this document" is confirmed.
## Upload to graph: the stages the dashboard shows

Uploading does **not** start a Knowledge Base sync and the Knowledge Base does not sync on its own, so the application does each step
itself and reports a stage only after AWS has confirmed the step before it. `POST /api/documents/upload` only writes to S3 (it holds
no Knowledge Base or Context client). The Upload panel then calls `POST /api/documents/{id}/ingest`, and the Documents screen polls
`GET /api/documents/{id}/ingestion-status`, which shows one of these stages:

| Stage on screen | What AWS must have said |
|---|---|
| Uploaded | `PutObject` accepted, and `HeadObject` shows the same size and SHA-256. No sync started |
| Waiting for Knowledge Base sync | A job is `STARTING`, or a job that began before this upload is running and will not include it |
| Knowledge Base processing | A job that can include the document is running, or it finished and the document is still being indexed |
| Waiting for Context ingestion | `ListKnowledgeBaseDocuments` lists the document `INDEXED`, but its Document node is not in the graph yet |
| Extracting entities and relationships | The Document node is in the graph, but no entity or relationship is connected to it yet |
| Completed | The Document node **and** at least one connected entity or relationship are in the graph (the counts are shown). If none was extracted, nothing is in flight and `CONTEXT_EXTRACTION_GRACE_SECONDS` (default 180) have passed, it is Completed with 0 and says so in a warning colour |
| Failed | A failed or stopped job, a document the Knowledge Base cannot index, a context that cannot answer (see below), or a Document node that never appears within `CONTEXT_VERIFICATION_TIMEOUT_SECONDS` |

Before looking for the Document node, the status asks `ContextReadinessService` whether the context can answer at all. A deleted,
inactive, wrong-region or disconnected context fails **at once** with its own message and the node is not searched for. A context
that is ACTIVE and connected but has ingested nothing yet is the normal state before the first document, so it only waits. Extraction
is read with `TraverseAgentContext` on the Document node and `ListChangeSets` for anything still being processed; a temporary AWS
error is never read as "nothing was extracted". Completed fires the graph refresh, so the Knowledge Graph screen reads AWS again.

**What was and was not verified.** The stage logic is tested end to end with stubbed AWS clients (`tests/test_upload_workflow.py`:
every request is checked against the AWS service models). A live upload has **not** been run against the new context: it would write
to S3 and start an ingestion job. In the old context the Document node and the entities extracted from it were published in the
**same** change set, a few seconds before the job reported complete (see above); this is **not yet observed** for the new context, which
uses a different ontology. Until a document has been through it, "Completed" for the new context is verified by the checks above and not
by a past observation.

**The new context uses the AWS-managed `enterprise` ontology**, not the custom finance ontology of the deleted context. Its 20 node
types are generic (Organization, Person, Product, Service, Concept, Document, Event, Location, Metric, Decision...). There is no
Supplier, Invoice, Contract, Payment or Purchase Order type. A supplier will therefore appear, if at all, as an Organization, and the
screens show whatever types AWS Context returns: nothing is renamed or invented. If typed finance entities are needed, the context needs
a finance ontology; that is a change in AWS, which this application does not make.

## SDK compatibility (verified)

| Item | Result |
|------|--------|
| boto3 / botocore | 1.44.23 (`context` service present) |
| `context` service | protocol `smithy-rpc-v2-cbor`, API `2022-07-26`, 52 operations, signing name `context` |
| `bedrock-agent-runtime` | `Retrieve`, `AgenticRetrieveStream`, `GetDocumentContent` available |
| Docs vs SDK | The AWS Context docs mention a `compact` option for `SearchAgentContext`. It is **not** in SDK 1.44.23, so the app does not use it |

## Verification steps

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python scripts\verify_aws.py            # offline: SDK, configuration, clients, allowlist
python scripts\verify_aws.py --online   # live, read-only: identity, S3, Knowledge Base, Agent Context, graph, retrieval
```

`--online` makes exactly 14 read calls, one for each of these operations: `GetCallerIdentity`, `ListObjectsV2`, `HeadObject`,
`GetObject` (8 bytes), `GetKnowledgeBase`, `GetDataSource`, `ListIngestionJobs`, `Retrieve` (one query, 3 results),
`GetAgentContext`, `ListConnections`, `ListOntologies`, `GetOntology`, `SearchAgentContext` and `TraverseAgentContext`
(depth 1). On a failure it names the operation and the IAM action that is missing, and it stops early with a clear
instruction when credentials are missing or expired.

## Milestone 2 findings (all implemented in Milestone 3)

These are the measurements that the backend design rests on. `04_API_Documentation.md` describes the resulting API, and
the Milestone 3 live tests (`pytest -m integration`) re-check the same facts.

### Knowledge Base: managed type, so `RetrieveAndGenerate` is not usable

`SW7YW3JPGC` is a **MANAGED** knowledge base. The SDK documents that `RetrieveAndGenerate` "cannot be used with managed
knowledge bases" and points to `AgenticRetrieveStream` or `Retrieve`. Decision for the assistant:
`bedrock-agent-runtime.AgenticRetrieveStream` with `foundationModelType=MANAGED` (no model ARN to choose or permission),
`generateResponse=true`, `maxAgentIteration=3`.

Tested live with the real documents:

| Question | Result |
|----------|--------|
| Outstanding balance on INV-002 | USD 2,200.00, matches the PDF; 2 citations |
| Outstanding amount for each supplier | all three suppliers, 15,000.00 / 2,200.00 / 0.00, matches the PDFs |
| Highest outstanding supplier | ABC Technologies Pvt. Ltd., USD 15,000.00, matches |
| "Initial release date" (not in the documents) | **declined to invent it**, said no document uses that term, listed the closest real date fields |

Response shape: the stream ends with a `result` event holding `generatedResponse.answer`,
`generatedResponse.citations[]` (`startIndex`, `endIndex`, `references[].resultIndex`) and `results[]` (chunk text,
`metadata._document_title`, `metadata._excerpt_page_number`, `sourceRetriever`). Citations index into `results[]`.
Every call returned 10 chunks, and the answers cited only some of them: 2 of 10 for the single-invoice question and 6 of 10
for each of the three multi-document questions. The assistant therefore lists only the chunks that a citation references, and
never presents the other retrieved chunks as sources. Latency was 5.5 to 8.7 seconds per question.

`context.AgenticRetrieveStream` (and the buffered `AgenticRetrieve`, which the docs call MCP-only but which the SDK
accepted) also answered the one question tried correctly. It took about 10 s and its retrieved context mixes ontology-schema
nodes with documents. It is not used, and its operations are not on the allowlist: those calls store a trace unless
`emitTrace` is explicitly disabled.

### Documents: deterministic invoice data from `GetDocumentContent`

`GetDocumentContent(outputFormat=EXTRACTED)` returns the knowledge base's parsed version of one whole document as JSON.
For an invoice this includes a labelled `Field | Value` table (invoice number, supplier ID, supplier, purchase order,
invoice date, payment due date, payment terms), a line-item table (subtotal, total due with currency) and a text block
"Current status: ... Amount paid: ... Outstanding balance: ...". The backend reads invoices from this by label, so no model
interprets the numbers. Top-k `Retrieve` is not used for totals because it can return the wrong or incomplete chunks.
The three synthetic invoices have exactly the same layout (checked in Milestone 3). A newly uploaded invoice does not
(`INV-TEST-2026-004`, 13 December 2026): its header block (invoice number, dates, supplier ID, purchase order, payment
terms, supplier name) and its totals (subtotal, total due, amount paid, outstanding amount, payment status) came back as
**running text**, and only the four-column line-item table (`Description | Quantity | Unit Price | Amount`) was a table. The
invoice parser reads such text under strict rules (see docs/04, `GET /api/invoices`). The extraction of that invoice is
kept as a test fixture, `backend/tests/fixtures/invoice_inv_test_2026_004_extraction.json`. It is the **recorded response**: the
content of one read-only `GetDocumentContent` (EXTRACTED) call for that document on 14 December 2026, stored with its
structure and values unchanged (three elements: text, the line-item table, text; `schemaVersionId` `v1`; 25 keys per
element). Only the indentation and line endings were normalised. The response contains no URL and no credential. The
URL that `GetDocumentContent` returns
is an `https` address on `fmkb-ing-extracted-text-prod-us-east-1.s3.amazonaws.com`, which is why the download is limited
to `https` on `*.amazonaws.com`.

### AWS Context graph: the real content is small

Counted by searching every node type and traversing one hop from every node found (the same census the API now returns:
30 nodes, 21 edges):

| Node type | Count | Notes |
|-----------|-------|-------|
| Supplier | 9 found by search | 3 real suppliers extracted several times (for example "Nova Industrial Components" and "... Pvt") |
| Supplier (`canonical:`) | 3 more, found only by traversal | created by entity resolution, reached by `SAME_AS` edges. The API therefore reports 12 Supplier nodes |
| Contract | 2 | |
| PaymentPolicy | 2 | |
| ApprovalRequirement | 1 | |
| `AWS::BEDROCK_KNOWLEDGE_BASE::DOCUMENT` | 12 | one per PDF |
| `AWS::CONTEXT::API` | 1 | found only by traversal |
| Invoice, PaymentReport, PaymentTerm, PurchaseOrder, Approval, Department, InvoiceLineItem | **0** | defined in the ontology but no entities extracted |

Edges found: 21 in total, 15 `AWS::CONTEXT::RELATED_TO` (entity to its source document) and 6 `SAME_AS` (duplicate supplier
to canonical node). **None of the ontology's 27 business edge types** (Supplier to Contract to Invoice and so on) has an
instance. The graph screen therefore shows what AWS Context actually extracted: entities attached to their source
documents and the supplier de-duplication. It does not draw invoice or contract chains, because none exist.

If you expect richer relationships, the cause is on the AWS Context side (extraction coverage), and re-running or tuning
extraction would be a change to AWS Context that needs your explicit approval. This project does not do that.

### AWS Context behaviours the backend must handle

- **No "list all nodes" operation.** `SearchAgentContext` needs a `query` and `searchType`. In Milestone 2, one search with
  `filter = {in: {key: nodeType, value: {stringListValue: [<all node types>]}}}` returned exactly the same 26 nodes as 12
  separate per-type searches, in 3 to 6 seconds. The backend nevertheless searches each type separately, so that every type
  has its own 5-page result limit and a large type cannot crowd out a small one.
- **Search returns ontology-schema nodes first.** An unfiltered search for "invoice" returned 138 nodes over 5 pages, mostly
  `AWS::CONTEXT::ONTOLOGY_CLASS` and `ONTOLOGY_PROPERTY` nodes (schema metadata), with the top results all schema. The graph
reads them too (AWS Context shows them), by searching every type that appears, schema types included, with a `nodeType` filter, which pages each type completely.
- **Paging.** Sparse pages can still carry a `nextToken`. A supplier search returned 9 items, then 3 empty pages with a token,
  then a final page without one. Keep paging until the token is absent. `SEMANTIC` and `AUTO` stop after 5 pages.
- **Empty first page.** When page 1 has zero items, its `nextToken` is **rejected** with `ValidationException: Invalid nextToken`
  (reproduced for Invoice and PaymentReport filters). Treat an empty first page as "no results" and do not follow its token.
- **Edges have no ID.** An edge is identified by `(from, to)` and its type is in `properties.edgeType`. The ontology has
  several near-duplicate edge types between the same node types, so the edge type must be part of the edge key.
- **Property values are typed unions** (`stringValue`, `longValue`, ...) and must be unwrapped.
- **Node types are namespaced** (`CUSTOM::AWS_AMAZON_COM_CONTEXT_INDUCED_OI_<id>::V::SUPPLIER`). The readable label is the last segment.
- **Traversal speed.** Depth-1 traversal takes about 0.8 s per node. A depth-2 traversal from one supplier took 13.7 s once,
  longer than the documented 10 s limit. The graph endpoint uses depth 1 and a small thread pool (4 workers, no throttling seen).

### Other observations

- `Retrieve` returns chunks for any query, even unrelated ones (policy chunks for an invoice question). Retrieved chunks are
  not treated as evidence unless a citation references them.
- "Overdue" depends on the current date. The documents state their own status ("Partially Paid and Overdue" for INV-002).
  The backend reports the status text from the documents and does not compute overdue itself.
- Available generation models in the account were listed (104 system inference profiles). None is needed for the chosen design.
