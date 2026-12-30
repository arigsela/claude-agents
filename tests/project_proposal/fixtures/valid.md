---
title: Event check-in API
slug: event-check-in-api
date: 2026-12-21
status: draft
author: ""
problem: Door staff record attendee check-ins on paper, so organisers see attendance a day late.
stack: [AWS Lambda, API Gateway HTTP API, DynamoDB, OpenTofu, GitHub Actions, Python 3.13]
sources:
  - infra/main.tf
  - .github/workflows/deploy.yml
  - docs/check-in-notes.md
version: 1
changes: []
---

# Event check-in API

<!-- Test fixture: a made-up project. Every name and figure here is invented. -->

## 01 · Problem & requirements

**Today:** Door staff tick names on a printed list. An organiser types the list into the events table the next day.

**Change:** A check-in API records each scan as it happens.

Requirements:

| Requirement | Target | Source |
|---|---|---|
| Record a check-in | POST /check-ins | docs/check-in-notes.md |
| Auth | Staff token | docs/check-in-notes.md |
| Latency | p95 under 300 ms | estimate |
| Peak load | 20 requests a second | estimate |
| Duplicate scans | Second scan is a no-op | docs/check-in-notes.md |

The peak load assumes 1,200 attendees arriving in 10 minutes.

Success: an organiser sees attendance within one minute of a scan.

**Takeaway:** Record each scan once, at the door, and show it within a minute.

```page-brief
page: 1
title: Problem & requirements
layout: table+list
tables:
  - title: Requirements
    columns: [Requirement, Target, Source]
    rows:
      - [Record a check-in, POST /check-ins, docs/check-in-notes.md]
      - [Auth, Staff token, docs/check-in-notes.md]
      - [Latency, p95 under 300 ms, estimate]
      - [Peak load, 20 requests a second, estimate]
      - [Duplicate scans, Second scan is a no-op, docs/check-in-notes.md]
lists:
  - title: Today
    items:
      - Door staff tick names on a printed list
      - An organiser types the list in the next day
takeaway: "Record each scan once, at the door, and show it within a minute."
```

## 02 · Architecture & data flow

**Today:** The events app has an API Gateway HTTP API with one Lambda function, listEvents, and an events table in DynamoDB. Nothing records attendance.

**Change:** One new route, one new function and one new table, all in the same AWS account.

Main path:

1. The door app sends POST /check-ins with the staff token.
2. The HTTP API checks the token and invokes recordCheckIn.
3. recordCheckIn writes the check-in to the check-ins table with a conditional put.
4. The organiser dashboard reads the count from the check-ins table.

Reused: the HTTP API, the authorizer and the AWS account. New: the recordCheckIn function and the check-ins table (proposed). The table is keyed by event and attendee and billed per request.

**Takeaway:** One new route, one function and one table; everything else is reused.

```page-brief
page: 2
title: Architecture & data flow
layout: diagram+list
diagram:
  boundaries:
    - {id: account, label: "AWS account", contains: [api, fn, table]}
  nodes:
    - {id: door, label: "Door app"}
    - {id: api, label: "HTTP API"}
    - {id: fn, label: "recordCheckIn"}
    - {id: table, label: "check-ins table"}
    - {id: dash, label: "Organiser dashboard"}
  edges:
    - {from: door, to: api, step: 1, label: "POST /check-ins"}
    - {from: api, to: fn, step: 2, label: "invoke"}
    - {from: fn, to: table, step: 3, label: "conditional put"}
    - {from: dash, to: table, step: 4, label: "reads the count"}
lists:
  - title: Main path
    items:
      - 1 Door app sends POST /check-ins with the staff token
      - 2 HTTP API checks the token and invokes recordCheckIn
      - 3 recordCheckIn writes the check-in with a conditional put
      - 4 Organiser dashboard reads the count
takeaway: "One new route, one function and one table; everything else is reused."
```

## 03 · Services & decisions

**Today:** The events app keeps its data in on-demand DynamoDB tables behind one HTTP API.

**Change:** The check-in path follows the same choices. Decisions:

| Choice | Picked | Over | Because |
|---|---|---|---|
| Data store | DynamoDB table | Postgres | Already used by the events app; no server to run |
| Duplicate handling | Conditional put | Read then write | One request; no race between two scanners |
| API type | Existing HTTP API | New REST API | The route fits the API already there |
| Billing mode | On-demand | Provisioned | Load comes in short bursts on event days |

Key design: partition key event_id and sort key attendee_id, so there is one item per attendee per event.

**Takeaway:** Reuse what the events app already runs; the conditional put removes the duplicate race.

```page-brief
page: 3
title: Services & decisions
layout: table+list
tables:
  - title: Decisions
    columns: [Choice, Picked, Over, Because]
    rows:
      - [Data store, DynamoDB table, Postgres, "Already used by the events app; no server to run"]
      - [Duplicate handling, Conditional put, Read then write, "One request; no race between two scanners"]
      - [API type, Existing HTTP API, New REST API, The route fits the API already there]
      - [Billing mode, On-demand, Provisioned, Load comes in short bursts on event days]
lists:
  - title: Key design
    items:
      - Partition key event_id
      - Sort key attendee_id
      - One item per attendee per event
takeaway: "Reuse what the events app already runs; the conditional put removes the duplicate race."
```

## 04 · Networking & security

Not applicable: this change adds no new network path and no new way in. recordCheckIn runs outside any private network, as listEvents does today, and the new route sits behind the existing authorizer. Unchanged: the public endpoint and its token check. The one new permission, write access to the check-ins table, is shown in section 06.

**Takeaway:** No new way in: the route sits behind the existing authorizer.

```page-brief
page: 4
title: Networking & security
layout: list
lists:
  - title: Unchanged
    items:
      - Existing authorizer
      - No new network path
takeaway: "No new way in: the route sits behind the existing authorizer."
```

## 05 · Deployment / build order

**Today:** The events app deploys from the main branch with OpenTofu.

**Change:** Four steps, each one safe to stop after. Build order:

1. Add the check-ins table.
2. Add the recordCheckIn function and its role.
3. Add the POST /check-ins route.
4. Point the door app at the new route.

Try it once deployed (written here, not run):

```sh
curl -X POST $API_URL/check-ins -H "Authorization: Bearer $TOKEN" -d @check-in.json
```

A second identical request returns 200 and changes nothing.

**Takeaway:** Table first, route last, so nothing is reachable before it works.

```page-brief
page: 5
title: Deployment / build order
layout: list
lists:
  - title: Build order
    items:
      - 1 Add the check-ins table
      - 2 Add the recordCheckIn function and its role
      - 3 Add the POST /check-ins route
      - 4 Point the door app at the new route
code:
  - title: Try it
    lang: sh
    lines:
      - 'curl -X POST $API_URL/check-ins -H "Authorization: Bearer $TOKEN" -d @check-in.json'
takeaway: "Table first, route last, so nothing is reachable before it works."
```

## 06 · Infrastructure code & CI/CD

**Today:** infra/main.tf holds the HTTP API and listEvents. GitHub Actions applies it with OpenTofu from .github/workflows/deploy.yml.

**Change:** infra/main.tf gains the table from section 02, the function and its role (proposed). The role allows one action, dynamodb:PutItem, on the check-ins table and nothing else.

Pipeline stages:

| Stage | What it does |
|---|---|
| Plan | Runs on every pull request and posts the plan |
| Approve | A maintainer approves the plan |
| Apply | Runs on merge to main |
| Smoke test | One POST /check-ins against a test event |

Rollback: revert the pull request and let the pipeline apply.

**Takeaway:** The function may only put items into its own table.

```page-brief
page: 6
title: Infrastructure code & CI/CD
layout: table
tables:
  - title: Pipeline stages
    columns: [Stage, What it does]
    rows:
      - [Plan, Runs on every pull request and posts the plan]
      - [Approve, A maintainer approves the plan]
      - [Apply, Runs on merge to main]
      - [Smoke test, One POST /check-ins against a test event]
lists:
  - title: What the role allows (proposed)
    items:
      - One action, dynamodb:PutItem
      - On the check-ins table and nothing else
takeaway: "The function may only put items into its own table."
```

## 07 · Testing & observability

**Today:** listEvents has unit tests and no alarms.

**Change:** Tests:

| Kind | How |
|---|---|
| Unit | pytest on the handler with a fake table |
| Integration | One POST /check-ins against a test event after each apply |
| Duplicate | Send the same scan twice and expect one item |

Metrics and alarms:

| Metric | Alarm when |
|---|---|
| Function errors | More than 5 in 5 minutes |
| p95 latency | Over 300 ms for 10 minutes |
| Throttled writes | Any in 5 minutes |

Logs: one structured line per check-in, with event_id and the result.

**Takeaway:** The duplicate test is the one that proves the design.

```page-brief
page: 7
title: Testing & observability
layout: table+list
tables:
  - title: Tests
    columns: [Kind, How]
    rows:
      - [Unit, pytest on the handler with a fake table]
      - [Integration, One POST /check-ins against a test event after each apply]
      - [Duplicate, Send the same scan twice and expect one item]
  - title: Metrics and alarms
    columns: [Metric, Alarm when]
    rows:
      - [Function errors, More than 5 in 5 minutes]
      - [p95 latency, Over 300 ms for 10 minutes]
      - [Throttled writes, Any in 5 minutes]
lists:
  - title: Logs
    items:
      - One structured line per check-in
takeaway: "The duplicate test is the one that proves the design."
```

## 08 · Scale, HA & DR

**Today:** listEvents and the events table scale on demand. There is no stated recovery target.

**Change:** Scaling:

| Part | How it scales | Watch out |
|---|---|---|
| recordCheckIn | One instance per concurrent request | Concurrency limit is shared with listEvents |
| check-ins table | On-demand writes | A new table starts with a low burst ceiling |
| HTTP API | Managed | Default rate limit of the stage |

Highly available by default: the function, the table and the API run across several zones in one region. Not covered: a region outage, when the door app falls back to the printed list.

Recovery: point-in-time recovery on the check-ins table. Restore target 1 hour (estimate).

**Takeaway:** A region outage means the printed list; everything smaller is handled.

```page-brief
page: 8
title: Scale, HA & DR
layout: table+list
tables:
  - title: Scaling
    columns: [Part, How it scales, Watch out]
    rows:
      - [recordCheckIn, One instance per concurrent request, Concurrency limit is shared with listEvents]
      - [check-ins table, On-demand writes, A new table starts with a low burst ceiling]
      - [HTTP API, Managed, Default rate limit of the stage]
lists:
  - title: Recovery
    items:
      - Point-in-time recovery on the check-ins table
      - Restore target 1 hour (estimate)
      - "Region outage: fall back to the printed list"
takeaway: "A region outage means the printed list; everything smaller is handled."
```

## 09 · Cost & troubleshooting

**Today:** The events app costs about $3 a month (billing export, November 2026).

**Change:** Assumes 4 events a month with 1,200 check-ins each. Prices read from the provider's public price pages on 2026-12-01. Cost (estimate):

| Item | Estimate |
|---|---|
| Table writes and storage | Under $0.10 a month |
| Function requests | Under $0.10 a month |
| Logs | Under $0.50 a month |

Troubleshooting:

| Symptom | Likely cause | Fix |
|---|---|---|
| 401 on every scan | Staff token expired | Sign in again on the door app |
| 429 at the door | Stage rate limit reached | Raise the limit on the route |
| Count lower than the queue | Door app offline | Check the retry queue in the app |

**Takeaway:** Well under a dollar a month at this usage; these are estimates, not a quote.

```page-brief
page: 9
title: Cost & troubleshooting
layout: table+list
tables:
  - title: Cost (estimate)
    columns: [Item, Estimate]
    rows:
      - [Table writes and storage, Under $0.10 a month]
      - [Function requests, Under $0.10 a month]
      - [Logs, Under $0.50 a month]
  - title: Troubleshooting
    columns: [Symptom, Likely cause, Fix]
    rows:
      - [401 on every scan, Staff token expired, Sign in again on the door app]
      - [429 at the door, Stage rate limit reached, Raise the limit on the route]
      - [Count lower than the queue, Door app offline, Check the retry queue in the app]
lists:
  - title: Assumes
    items:
      - "4 events a month, 1,200 check-ins each"
      - Prices read on 2026-12-01
takeaway: "Well under a dollar a month at this usage; these are estimates, not a quote."
```

## 10 · Risks, open questions & rollback

**Today:** Nothing to undo: no check-in data exists yet.

**Change:** Risks:

- The door loses signal. Lowered by: the door app queues scans and retries.
- A staff token leaks. Lowered by: tokens expire after one event day.

Questions for reviewers:

- Should check-ins be kept after the event? Blocks the expiry setting on the table.
- Is one minute fresh enough for the dashboard? Blocks whether the dashboard polls or streams.

Rollback:

1. Point the door app back at the printed list.
2. Revert the pull request, so the pipeline removes the route and the function.
3. Export the check-ins table, then delete it.

Approval unlocks an implementation plan and the first pull request.

**Takeaway:** Two questions block the build: how long to keep check-ins, and how fresh the dashboard is.

```page-brief
page: 10
title: Risks, open questions & rollback
layout: list
lists:
  - title: Risks
    items:
      - "Door loses signal: the door app queues scans and retries"
      - "Staff token leaks: tokens expire after one event day"
  - title: Questions for reviewers
    items:
      - "Keep check-ins after the event? Blocks the expiry setting on the table"
      - "Is one minute fresh enough? Blocks whether the dashboard polls or streams"
  - title: Rollback
    items:
      - 1 Point the door app back at the printed list
      - 2 Revert the pull request
      - "3 Export the check-ins table, then delete it"
takeaway: "Two questions block the build: how long to keep check-ins, and how fresh the dashboard is."
```
