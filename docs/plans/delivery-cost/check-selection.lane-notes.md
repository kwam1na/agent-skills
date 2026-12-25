# Lane notes

- Olorin is offline, so everything here runs on this 16-core machine: read only this machine's archives for the replay, say so in it, and never compare a time with tests/suite-budget.json.
- Planted-fault runs use detached checkouts under your own work folder and a machine claim (run_delivery.py claim).
- The operator has delegated the judgement calls of this delivery to the lead: bring the lead the halving, a reader steps (a) or (b) lose, and step (c), each with the replay's evidence, and never adopt step (c) or a declared lost reader without the lead's word.
- Never run the full suite in a lane.
- Run test modules through scripts/run-tests.py --workers 4.
- Never use bare git stash, and stop only processes you started, by pid.
