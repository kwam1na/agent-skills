- Never pass `--now` to `check`, `gate`, `claim` or `mutants`, and tell each lens prompt the same. Load-driven failures
  come from runs that skip the machine's queue.
- Once a story is handed off, start your next assigned story at once. Don't wait for a go from the lead.
- Measure before you change (characterization-first): record the base's numbers in the story's first commit.
- The watcher's ten-minute CPU measurement (finish line 1) runs under an exclusive claim, `claim --slots` set to the
  machine's whole capacity, so no suite runs beside it.
