# 01. Project Overview

## Business problem

Finance teams keep invoices, contracts and policies as PDF files. Answering routine questions means
opening documents one by one:

- What is the due date and amount of this invoice?
- Which invoices are overdue, and which supplier has the highest outstanding amount?
- What payment terms apply?

Cross-document questions are slow because the answer is spread over several files. The links between
suppliers, contracts, policies and invoices are only implied by the text, so they are hard to see.

## Objectives

The application lets a user:

1. View the uploaded finance documents.
2. Retrieve invoice information: invoice number, supplier, invoice date, due date, amount.
3. Ask natural-language questions about the documents.
4. Receive AI-generated answers with references to the source documents.
5. Visualise the entities and relationships extracted by AWS Context.
6. Preview the original PDF.

## Scope

In scope:

- A FastAPI backend and a React dashboard with four screens: Overview, Documents, AI Assistant, Knowledge Graph.
- Reuse of the existing S3 bucket, Bedrock Knowledge Base and AWS Context Agent Context (see
  [03 AWS Configuration](03_AWS_Configuration.md)).
- Read-only access to all AWS resources.

Out of scope for this POC:

- Editing or deleting documents. (Uploading a new PDF to an existing folder was added later; see the README.)
- Creating or changing any AWS resource, the ontology or the AWS Context configuration.
- Changing IAM roles, policies or S3 permissions.
- Authentication for end users, multi-user support and deployment (the app runs on localhost).
- Any additional database. Docker, WSL, EC2, virtual machines and Glue are not used.

## Data principles

These rules apply to every screen and endpoint:

- Data comes from AWS. There are no dummy invoices, no hard-coded dashboard metrics and no artificial graph edges.
- A value that is not in the documents is `null` or reported as unavailable. It is never estimated.
- Every extracted value keeps its source reference. Fields that could not be extracted are listed.
- Totals (for example outstanding amount) are only calculated when the underlying data is complete and
  free of duplicates. Otherwise the metric is shown as unavailable.
- Assistant citations are the ones Bedrock returns. A retrieved passage is not described as "cited" unless
  Bedrock attached it to the answer.

## Expected outcome

A working POC that runs on a Windows 11 machine with PowerShell:

- backend at `http://127.0.0.1:8000` (Swagger at `/docs`), frontend at `http://localhost:5173`
- real document listing and PDF preview from S3
- invoice information extracted from the real documents through the Knowledge Base
- AI answers with source references
- an interactive graph of the entities and relationships stored in AWS Context
- automated tests and documentation

## Build plan and status

| # | Milestone | Status |
|---|-----------|--------|
| 1 | Project setup: structure, backend skeleton, Vite frontend, dependencies, README | Done and verified |
| 2 | AWS verification: identity, S3, Knowledge Base, Agent Context, permissions | Done and verified (read-only) |
| 3 | Backend AWS integration and endpoints | Done and verified against the real AWS resources |
| 4 | Frontend screens | Done and verified: in a real browser against recorded responses, against the real backend with expired credentials, and once against live AWS (29 checks). One health-check oddity is unexplained (see `05_Implementation_Guide.md`) |
| 5 | Integration and testing | Done and verified: the browser checks are project tests (`npm run e2e`, 343 checks in the final signed-in run, 0 failed), plus contract, safety and documentation checks |
| 6 | Final documentation | Done: the README, these five documents and the end-to-end README are consistent with each other and checked by `npm run docs` (links, file paths, PowerShell syntax) |

Each milestone was verified before the next one started.

## Where to find what

| You want to... | Read |
|----------------|------|
| Install and run it | `README.md` (sections 1 and 2) |
| Understand how it is built, and how a click becomes AWS calls | [02 System architecture](02_System_Architecture.md) |
| See which AWS resources are used, what permissions are needed, and what was found in AWS | [03 AWS configuration](03_AWS_Configuration.md) |
| Call the API, or see real example responses | [04 API documentation](04_API_Documentation.md) |
| Run the tests, fix a problem, or know what is not verified, what the limits are and what to improve next | [05 Implementation guide](05_Implementation_Guide.md) |
| Run or extend the browser checks | `frontend/e2e/README.md` |
