# Quiet Signal

Quiet Signal is the visual language every delivery view uses: the line map, the
history, the runs page and the program hub. Each page's stylesheet starts from
the line map's tokens in `line-map.css`, in the skill's assets. A page that follows these rules
reads as part of the same product, in both themes.

Three rules come before everything else:

- Work floats on sheets over the ground.
- A mark's shape is its state.
- Success is ink. Colour is spent only on trouble.

## Ground, ink and sheets

The ground is `--paper`. Work that can be picked, opened or read as one thing
sits on a sheet, `--lift` with `--shadow-sheet`. Anything not on a sheet, such
as pieces waiting their turn under a stop, sits flat in a `--well`. Text is
`--ink`, with `--soft` and `--faint` for what steps back. Rules are
`--hair` and `--edge`.

There are three faces. `--display` (Newsreader) is for names and headlines.
`--text` (Geist) is for everything read. `--mono` (Geist Mono) is for
identities: keys, branches, addresses and stop labels.

Keyboard focus is one ring everywhere, 2px of `--ink`. A row the page moves
focus to is tinted instead, since nothing was typed.

## Colour

- **Lanes.** `--l1` to `--l6` are the lane hues. A lane's thread, stops and
  owner take its hue. On the program hub, a line takes its row's hue from
  `--l1` to `--l6`, the six in turn, so moving one line never recolours
  another; the line's number, not its hue, identifies it.
- **Trouble.** `--held` is a stop, a failure or "Needs you", with
  `--held-wash` behind a standing setback. `--wait` is waiting: a candidate
  with a reviewer or a pipeline, or an open ship pull request. These two are
  the only colours that mean something is wrong or waiting.
- **Success.** Success is ink, and a done mark is filled ink. The one
  exception is `--landed`, the green of a story landing, because landing is a
  story's one good outcome. It is used only for landing and the way to it: the
  stories track under Now, a moving story's dot, and the merge glyph and
  landing chapter in what happened.
- **Themes.** Light and dark redefine the same tokens, under
  `prefers-color-scheme: dark` and under `data-theme`. A page uses only the
  tokens, so both themes hold without their own rules.

## Marks

A mark's shape says its state, so a page can be read without its colours.

On the line map, a stop is an 18px mark in its lane's hue:

| Shape | State |
| --- | --- |
| Dotted ring | Not started |
| Ring with a ripple pulsing out | Being built or reviewed |
| Ring whose arc turns | Being checked |
| Half filled | Ready |
| Hollow diamond | Waiting on the lead |
| Filled | Landed |
| Triangle, in `--held` | Stopped |

On Now, the status row draws its marks on one thread: done is filled ink, live
is a ring with a halo, a stop is in the stop colour, and todo is a faint ring.
The thread is solid where the work has passed and dashed ahead of it.

On the program hub, a started line ends in a mark drawn in ink, and a plan-side
line in a 7px ring in `--edge`:

| Shape | Line state |
| --- | --- |
| Ring with a halo | Running |
| Filled circle | Closed, In QA or On main |
| Square | Ended |
| Ring | Ready |
| Dashed ring | Planning or Proposed |

Each line that has started is drawn in its row's lane hue, `--l1` to `--l6`, and
its stories are thick ticks across it in that hue: solid once merged, at 40%
while handed off, and short in `--edge` while still to come.
A Proposed, Planning or Ready line is drawn dashed in `--edge`, never a lane hue;
a started line with no integration branch yet is dashed in its own hue. A line's mark takes `--held` while
it needs you and `--wait` while it is waiting, over its lane hue.

Each line has its row and title above it, in the text face at 14px, and its key
and progress under it, in `--mono` at 11px in `--faint`, or in `--held` while it
needs you. A line cut from another leaves that line's end on an S-curve. A closed
line runs on as a thin stroke in its hue into its QA station or into main: solid
once merged, dotted while its ship pull request is open. A running line's mark
sits between the stories that have landed and those to come, which sit on a
`--hair` track after it as short ticks in `--edge`. A QA station is a ring with
an ink core once work has merged into it, or a ring in `--edge` before; main is
a ring in `--edge` on the first station's row. The map fills its holder from its
viewBox, never narrower than the boards' 1080 units, so its stations stay in view.

The hub's heading is the program's name in `--display` at weight 400, 44px,
line-height 1.1 and letter-spacing -0.01em. The plan title's rest, after its
first `: `, sits under it as a 17px tagline in `--soft`, and an eyebrow above it,
in `--mono` at 11.5px in `--faint`, says how many lines have closed ("8 of 30
closed"). A title with no `: ` is the heading whole. Under the heading, the
attention list's rows say their kind once in `--mono`, in `--held` or `--wait`,
and name each line as a numbered chip ringed in its lane hue.

The Lines list under the map draws each line as a row of four columns, its mark
at 16px, its number and title over its key, repository and faint health marks in
`--mono`, its stories as the same ticks over one count in `--mono`, and one
phrase for its state:

| Mark | Line |
| --- | --- |
| Filled ink dot | Closed, In QA or On main |
| Ink square | Ended |
| Ring, in ink | Merging, In review, Building or Idle |
| Ring, in `--wait` | Waiting on someone |
| Ring, in `--held` | Needs you |
| Dashed ring in `--edge` | Planning, Ready or Proposed |

The phrase is in `--soft` while running, `--faint` once closed or while
plan-side, and in `--wait` or `--held` for its trouble. A group the plan
declares is a label in `--mono` at 11px in `--faint`, in line with the titles
over its rows, with how many of its lines have closed at its right. Two or more
closed lines fold into one quiet row in `--faint`. The whole row opens the line's page; its mark picks the line.

A page served under a policy that refuses style attributes, as the hosted viewer
is, gets a line's hue only through its style object (`style.setProperty`), never
a `style` attribute.

## Motion

Motion marks only what is happening now. Everything rests under
`prefers-reduced-motion: reduce`. A mark that moves then keeps a still frame
that says the same thing: a ring with a faint halo, or the legend's frame of
the pulse.

There is one tempo, `--beat` (1.2s). Every loop keeps to it, counted from the
page's own clock, so loops stay in step with each other and through every
redraw:

- What turns, such as a check running or a queue stage at work, turns once a
  beat.
- What ripples, breathes or flows takes whole beats. The pulse of work in
  progress is two beats. A setback still standing breathes on the page's one
  slow pulse.

What moves once takes one of three lengths, `--quick` (.35s), `--move` (.7s)
or `--slow` (1.1s), on the one curve, `--ease`. A stop that lands grows past
its size and settles. A folded bar grows to take a landed story in. A chapter
that comes into view fades its rows in one after another, and never slides.
