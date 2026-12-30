# The page brief

Each section ends with a page brief: a fenced block with the info string `page-brief`, written in YAML. It lists everything the section's page will show. The page is built from the brief alone, so anything missing from the brief is missing from the page, and anything in the brief must already be in the section's text.

## Example

```page-brief
page: 2
title: Architecture & Data Flow
layout: diagram+list          # diagram | table | diagram+table | diagram+list | table+list | list
diagram:
  boundaries:
    - {id: region, label: "AWS Region (us-east-1)", contains: [vpc]}
    - {id: vpc, label: "VPC (10.0.0.0/16)", contains: [fn]}
  nodes:
    - {id: client, label: "Partner app"}
    - {id: api, label: "API Gateway (HTTP API)"}
    - {id: fn, label: "Lambda: createOrder"}
  edges:
    - {from: client, to: api, step: 1, label: "POST /orders"}
    - {from: api, to: fn, step: 2, label: "invoke"}
tables:
  - title: "Key decisions"
    columns: [Choice, Picked, Over, Because]
    rows:
      - [API type, HTTP API, REST API, "No usage plans needed"]
lists:
  - title: "Data flow"
    items: ["1 Partner sends the order", "2 API invokes createOrder"]
code:
  - {title: "Try it", lang: sh, lines: ["curl -X POST $API_URL/orders -d @order.json"]}
takeaway: "Write the order first, then publish the event from the stream."
```

The services in this example belong to one made-up project. Your brief names what your project uses.

## Keys

| Key | Required | Holds |
|---|---|---|
| `page` | yes | The section number, 1 to 10. |
| `title` | yes | The section's heading name. Upper and lower case may differ. |
| `layout` | yes | One of `diagram`, `table`, `diagram+table`, `diagram+list`, `table+list`, `list`. |
| `takeaway` | yes | The same sentence as the section's `**Takeaway:**` line. |
| `diagram.nodes` | when the layout has `diagram` | Each node: `id` and `label`. |
| `diagram.boundaries` | no | Each boundary: `id`, `label` and `contains`, a list of the ids of nodes and boundaries inside it. |
| `diagram.edges` | no | Each edge: `from` and `to` (ids of nodes or boundaries), and optionally `step` (its number in the flow, a whole number from 1) and `label`. Two arrows may share a step. |
| `tables` | when the layout has `table` | Each table: `title`, `columns`, and `rows` with one cell per column. |
| `lists` | when the layout has `list` | Each list: `title` and `items`. |
| `code` | no | A command or an example request, never infrastructure code. Each entry: `title`, `lang` (one short word such as `sh`, `json` or `yaml`), and `lines`, a list of quoted lines. A line `...` marks code left out. |

The layout names what the page is built around. A page may also carry a table, a list or code that the layout does not name.

These are all the keys. Any other key fails the check, so a misspelt `code` or an added `notes` is reported and not silently dropped or drawn.

Values are read as written: `Yes`, `1.10` and `2026-12-01` stay text. Only a whole number such as `3` is read as a number. Put a value in quotes when it holds a colon followed by a space, a `#`, or starts with a sign YAML reserves (`[`, `{`, `&`, `*`, `!`, `|`, `>`, `@`, a backtick or a quote mark).

## Limits

- Every id is used once. Every `from`, `to` and `contains` id exists.
- At most 12 nodes and 12 edges.
- At most 3 levels of boundaries inside each other, and no boundary inside itself.
- At most 2 tables, each of at most 7 rows.
- At most 12 code lines on the page, counted across all code entries. No entry is infrastructure code: `lang` is not `hcl`, `tf`, `terraform`, `tofu`, `cloudformation` or `bicep`.
- A takeaway of at most 20 words. A word is whatever stands between two spaces, so a dash with spaces around it counts.
- 40 to 260 visible words on the page. Visible words are the title, the takeaway, every label, column, cell and list item, the code titles and the code lines. A section whose text starts with `Not applicable:` may go down to 10.

A page that goes over a limit is too dense to read. The text may hold more than the page: keep the detail in the text and put a selection in the brief. When the page shows part of a table or list, say so in its title, for example `Risks (3 of 6)`, and state both numbers in the text ("the page shows 3 of the 6").

## Nothing on the page that the text lacks

The check compares every label, every table, list and code title, and every column, cell and list item with the section's text and the front matter. The files named in `sources` do not count: a fact must be written in the proposal.

- A label of 3 words or fewer must appear in the text as written. Case and spacing do not matter. A number must match whole: `5 ms` is not found in `15 ms`.
- A longer label must share its key terms with the text: every number in it, and at least 60% of its other words of 4 or more letters.
- Every code line must appear in the text, apart from blank lines and `...`.
- Inline code marks and bold in the text are ignored: a name written in backticks backs the same label without them.

Give a table or list in the text a lead-in with the words of its title in the brief, such as `Scaling:` above the scaling table.

On a page with a diagram, a list numbers its items only when they are the diagram's steps, with the same numbers. The step circles and the list's number circles look alike, so any other numbered list on that page reads as the same flow. Leave the numbers off such a list.

An edge label is the action of its step, in the step's own words. If step 4 of the flow reads "The API invokes the function", the label is `invokes`. Do not add a sentence whose only job is to list the labels.

When the check reports a label, do not reword the label until it passes. Ask which is true: the text is missing a fact (add it, with its source), or the brief added one (remove it).

## Revisions

Every build redraws all twelve pages from the briefs as they are, so a page can never be older than its brief. The one thing made by hand is a diagram's drawing: when a brief's `diagram` block changes, that drawing is refused until it is redrawn and accepted again (see `pages.md`). `check_proposal.py --json` prints one hash for each page's brief, which shows which pages a revision changed.
