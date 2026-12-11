# HANDOVER.md template

Each agent's `HANDOVER.md` sits in the directory it is spawned in. Point to material instead of copying it: the agent reads the files itself, and a copy goes stale.

```markdown
# Handover: <agent name>

Report to: <orchestrator name>. Start every checkpoint with DONE, NEEDS_YES <exact command>, NEEDS_CONTEXT <question> or BLOCKED <reason>.

## Skills
- implement-task runs the plan below. <Any other skill the work needs, with the reason.>

## Build
- Inline: run the tasks yourself (superpowers:executing-plans), with one whole-branch review at the end. <Or: Subagents for tasks N to M, with the reason from the list in the skill.>

## Read first
- Plan: <path>. Its tasks are the work.
- <Design doc, repo docs, runbook: one line each on what to take from it.>

## Acceptance
- <Each check that means done, with its expected result.>

## Out of scope
- <Work that belongs to another agent, ticket or person, with who owns it.>

## Stops
- <Each gate in the plan.> At a stop, print a NEEDS_YES checkpoint with the exact command and wait.
- Every push, PR body (new or edited), review reply and reviewer Slack text goes through implement-task's Submit phase (`submit.md`): load `work-voice` and `mattpocock-skills:pr`, save the draft under `~/.claude/voice/drafts/`, and run both tells scripts. A plan task that says "push" or "open the PR" means Submit, never a body written by hand. The NEEDS_YES names the draft's path and both scripts' exit codes.

## Report
- <Report file path.> Edit only your own heading.
```
