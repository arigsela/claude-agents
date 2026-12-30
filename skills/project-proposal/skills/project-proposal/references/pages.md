# Building the pages

`scripts/render_pages.py` turns the proposal into twelve pages: a cover, a contents page and one page for each section. It copies every word from the front matter and the page briefs, so a page holds exactly what its brief holds. You make two kinds of drawing by hand, and the script checks them before it uses them.

`<base>` in the commands is the skill's directory, as in `SKILL.md`.

## What goes where

All paths are inside the proposal's folder, `<project folder>/proposal/`.

| File | Made by | Holds |
|---|---|---|
| `diagrams/page-NN.drawio` | you | The diagram of page NN, editable in draw.io |
| `diagrams/page-NN.svg` | the draw.io app | The same diagram, exported |
| `diagrams/page-NN.hash` | `render_pages.py --stamp` | A record of the brief's diagram block and of the SVG as they were when you accepted the drawing. A change to either one makes the build ask again |
| `graphics/cover.svg` | you, optional | The cover illustration |
| `pages/index.html` | `render_pages.py` | The twelve pages in one file, with no outside links |
| `<slug>-proposal.pdf` | `render_pages.py` | The twelve pages, printed by Chrome, with text that can be selected |

`pages/index.html` opens from disk. Any static web server can also serve the `pages` folder as it is.

## Steps

1. **Draw each diagram.** Every section whose brief has a `diagram` block needs `diagrams/page-NN.drawio`, drawn by the rules below. Sections without one need nothing.
2. **Export and look.** For each diagram, from the proposal's folder:

   ```bash
   DRAWIO="/Applications/draw.io.app/Contents/MacOS/draw.io"   # `drawio` on Linux
   "$DRAWIO" -x -f svg -o diagrams/page-02.svg diagrams/page-02.drawio
   "$DRAWIO" -x -f png -o /tmp/page-02.png diagrams/page-02.drawio
   ```

   Write the PNG wherever temporary files go in your session. Open it and compare it with the brief, edge by edge: each arrow starts and ends at the right nodes and points the right way, each step circle sits on its own arrow, each node is inside the boundary that contains it, and nothing overlaps. Fix the `.drawio` file and export both files again until it is right. The script checks the words and nothing else: a drawing with every arrow reversed, or with no arrows, passes it. Only you can check the arrows.
3. **Accept the drawings.**

   ```bash
   python3 -I <base>/scripts/render_pages.py "<proposal.md>" --stamp
   ```

   It refuses a drawing whose words differ from the brief and says which words.
4. **Draw the cover illustration**, or leave it out (rules below).
5. **Build.**

   ```bash
   python3 -I <base>/scripts/render_pages.py "<proposal.md>"
   ```

   Exit 0 prints the paths of `pages/index.html` and the PDF. It also names any page it drew smaller to make it fit. Exit 1 prints what is wrong: fix that and run it again. When the problem is a page that holds more than fits, `pages/index.html` is still written so you can look at that page, and no PDF is: a PDF already in the folder is then from an earlier build. Such a page needs a shorter brief, not a smaller font.
6. **Look at the result.** Look at each of the twelve pages once at full size. One page as a PNG, where `N` is 0 for the cover, 1 for the contents page and 2 to 11 for sections 01 to 10:

   ```bash
   CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"   # or chromium
   "$CHROME" --headless=new --hide-scrollbars --force-device-scale-factor=1 --window-size=1456,1944 \
     --screenshot=/tmp/page.png "file://$PWD/pages/index.html?only=N"
   ```

   Then give the user both paths. Name a page to the user by its section, as the build does.

## Diagram rules

The brief is the only source. Draw every node, boundary and edge it lists, and nothing it does not list.

- **Words.** Copy each label exactly. A long label may break over two or three lines; its words do not change. Put a line break in a label as `&#xa;`.
- **Plain-text labels.** Set `html=0` on every cell and do not use `whiteSpace=wrap`. Labels then export as SVG text, which the script can read. A drawing with HTML labels is refused.
- **Nodes.** When the stack is on AWS and the aws-architecture-diagram skill is installed, use it for the icons and their styles: its service icons for AWS services, and its generic server or client shape for everything else. No vendor's logo is drawn for a part outside AWS. Otherwise draw each node as a rounded box about 60 px high with its label centred inside: `rounded=1;html=0;fillColor=#FFFFFF;strokeColor=#1A2233;strokeWidth=2;fontColor=#1A2233;fontSize=17;`.
- **Boundaries.** A box with no fill, its label at the top left. With AWS icons, use that skill's group shapes. Otherwise: `rounded=0;html=0;fillColor=none;dashed=1;strokeColor=#5B6577;strokeWidth=1;fontColor=#1A2233;fontSize=16;fontStyle=1;verticalAlign=top;align=left;spacingLeft=10;`. A boundary listed in another's `contains` sits inside it. Every cell has `parent="1"` and boundaries come first in the file, so they sit behind the nodes: do not make them containers. An arrow may cross a boundary's border. When an arrow would cross a boundary's label, break the label over two lines or widen the boundary.
- **Edges.** One arrow for each edge, bound to its two nodes with `source` and `target`, with exit and entry points on the nodes' edges. Use `edgeStyle=orthogonalEdgeStyle;rounded=0;strokeWidth=2;strokeColor=#1A2233;endArrow=block;endFill=1`. Arrows run in horizontal and vertical segments, with one bend at most. No arrow passes through a node or a label. Give the edge no `value`. An edge whose `from` or `to` is a boundary is bound to the boundary's cell and stops at its border. Two arrows that leave one node use different exit points, so they do not share a line.
- **Steps.** A step is its own cell on the arrow: a 26 px circle, fill `#1D5FD1`, white bold number. An edge with no `step` gets no circle. Two edges with the same step each get a circle.
- **Edge labels.** The label is its own text cell beside the arrow: next to the circle when the edge has a step, beside the middle of the arrow when it has none. Font size 16, colour `#1A2233`, no background.
- **Icon labels out of the way.** An icon's label sits outside it. Put it on the side no arrow uses: above the icon when an arrow leaves below it, and the other way round.
- **Size.** The page gives the diagram 1264 by 820 px and scales the drawing to fit. The words come out at their font size times 1264 and divided by the canvas width, so a narrower canvas gives larger words: 17 px on a 1,000 px canvas reads as 21 px beside body text of 28 px. Aim for a canvas 900 to 1,100 px wide and never go past 1,300. Shape it about three wide to two high, so it fills the space it is given.

Where the aws-architecture-diagram skill says otherwise, these rules win for a proposal page: no title block, no grey background, no shortened edge labels and no companion guide. The page carries the title, and the brief's words are not cut.

`assets/diagram-example.drawio` is a finished example for a made-up project (a door app, an HTTP API, a function, a table and a dashboard), with `assets/diagram-example.svg` as its export. Copy its cell styles. Its services and words belong to that project, not to yours.

## Cover illustration rules

`graphics/cover.svg` is one flat line drawing that suits the proposal's `problem` line. It is optional: a cover without one is complete.

- An `<svg>` with a `viewBox` of about 900 by 640, written by hand: a few simple shapes for the things the problem is about.
- Lines in `#1A2233`, 3 to 4 px wide. Fills in white, `#F2F4F7` and `#EAF1FC`. The accent `#1D5FD1` on one or two parts.
- No words, numbers or logos, and no person's likeness. The script refuses a cover drawing that holds text.
- No gradient, shadow, glow or photograph.

## After a revision

Run the build again: it redraws all twelve pages from the proposal as it is now. When a brief's `diagram` block changed, or the SVG did, the build refuses that page's drawing until you have compared it with the brief and run `--stamp` again. A change to any other part of a brief needs no drawing.

## Drafts

Until `status` is `approved`, the cover reads `PROPOSAL · DRAFT` and every footer carries the word draft. Build again after approval to get pages without it.

## If a tool is missing

- **No draw.io app:** a page with a diagram cannot be built. Say so and stop. Do not swap the diagram for a table without asking the user.
- **No Chrome or Chromium:** the script says so. Set `PROPOSAL_BROWSER` to a browser's path. With `--no-pdf` it writes the HTML alone, and then nobody has checked that every page fits: say that when you hand it over.
- **No PyYAML:** run the script with another `python3` on the machine that has it. Install nothing.
