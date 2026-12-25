# What each step of the caller rule proposes and loses

Written by `replay.py --write`; don't edit it by hand. The rule and its steps are in [the plan](../check-selection.md).

**Steps (a) and (b) are adopted; step (c) is not.** The lead decided that from this page, and the operator hasn't reviewed it.

- **Step (a)** counts a name or a command only in a test's code, never in a docstring, a comment or an unrelated string.
- **Step (b)** also counts a command only where it reaches the tool's entry point.
- **Step (c)** also stops counting the direct callers of what changed. It is measured here only.
- **Strict** leaves out programs held in strings and tests that read the source's own text, which decision 1 doesn't list. The strict columns show what those corrections keep.

## Proposals

Checks proposed for each story over the binding its base held, with every prerequisite and guard. Caller matches are in brackets.

| Story | today | a strict | a | b strict | b | c | Seconds, today and (b) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| V26-4245 | 51 (44) | 43 (34) | 43 (34) | 38 (26) | 38 (27) | 27 (15) | 2.2, 3.8 |
| V26-4326 | 39 (31) | 37 (28) | 37 (28) | 33 (23) | 34 (25) | 25 (16) | 1.6, 2.4 |
| V26-3527 | 19 (18) | 16 (14) | 16 (14) | 15 (13) | 15 (13) | 14 (12) | 1.0, 1.4 |
| V26-3741 | 39 (28) | 36 (24) | 37 (25) | 34 (22) | 36 (24) | 25 (13) | 1.2, 1.7 |
| V26-3616 | 33 (25) | 31 (21) | 31 (22) | 31 (21) | 31 (22) | 22 (12) | 1.4, 1.8 |
| V26-4240 | 66 (51) | 63 (46) | 63 (46) | 62 (43) | 62 (44) | 52 (33) | 3.7, 5.2 |
| V26-4345 | 70 (56) | 63 (46) | 64 (47) | 63 (43) | 64 (45) | 56 (34) | 3.2, 4.4 |
| V26-4113 | 16 (15) | 16 (15) | 16 (15) | 16 (15) | 16 (15) | 2 (0) | 0.3, 1.3 |
| V26-4164 | 32 (22) | 32 (21) | 32 (22) | 32 (21) | 32 (22) | 18 (8) | 1.6, 2.8 |
| V26-4213 | 27 (16) | 23 (12) | 25 (14) | 23 (12) | 25 (14) | 18 (7) | 1.8, 2.7 |
| V26-4189 | 22 (12) | 22 (11) | 22 (11) | 21 (10) | 21 (10) | 18 (6) | 1.9, 2.5 |
| V26-4169 | 16 (12) | 13 (8) | 14 (10) | 13 (8) | 14 (10) | 8 (3) | 1.6, 2.5 |
| V26-4231 | 16 (6) | 16 (5) | 16 (6) | 16 (5) | 16 (6) | 12 (2) | 1.7, 2.4 |
| V26-4356 | 24 (13) | 21 (10) | 24 (13) | 21 (10) | 24 (13) | 14 (3) | 1.7, 2.5 |
| V26-4096 | 27 (7) | 23 (3) | 25 (5) | 23 (3) | 25 (5) | 24 (4) | 2.2, 3.1 |
| V26-3821 | 14 (4) | 13 (2) | 14 (4) | 13 (2) | 14 (4) | 14 (4) | 1.7, 2.7 |
| V26-4179 | 14 (4) | 13 (2) | 14 (4) | 13 (2) | 14 (4) | 12 (1) | 1.8, 2.7 |
| V26-4165 | 14 (3) | 14 (3) | 14 (3) | 14 (3) | 14 (3) | 12 (1) | 1.7, 2.6 |
| V26-4412 | 15 (3) | 14 (2) | 14 (2) | 14 (2) | 14 (2) | 13 (1) | 1.7, 2.7 |
| V26-3861 | 10 (4) | 9 (3) | 9 (3) | 9 (3) | 9 (3) | 8 (2) | 1.5, 2.4 |
| V26-4008 | 9 (6) | 9 (6) | 9 (6) | 9 (6) | 9 (6) | 9 (6) | 0.3, 1.7 |
| V26-4190 | 13 (2) | 12 (1) | 13 (2) | 12 (1) | 13 (2) | 13 (1) | 1.4, 1.7 |
| V26-4384 | 8 (3) | 7 (1) | 7 (1) | 7 (1) | 7 (1) | 7 (1) | 1.5, 2.2 |
| All | 594 (385) | 546 (318) | 559 (337) | 532 (295) | 547 (320) | 423 (185) |  |

**The halving.** V26-4245's merged diff brings 51 checks today, not the 61 its lane recorded: that proposal was made at an earlier head, and this machine's archives don't hold it. Step (a) brings 43, step (b) 38 and step (c) 27. The target of 30 is missed, and the 61 couldn't be reproduced. The lead accepts the number as measured. Over the story's own binding, the reader entry V26-4418 adds for `test_run_delivery_tool_commits` makes it 39. Over the whole binding `integrate/code-readers` held on 2026-12-25 it is 40, because that binding's core boundary entry applies too. Neither is the rule's own number.

Over all 23 stories the adopted rule proposes 547 checks where today's proposes 594, which is 8% fewer.

## Readers lost

A lost reader is a check today's rule proposes and a step doesn't, that failed when the story ran or goes red under a planted fault.

### Step a strict

| Story | Module | Shown by | How the module mentions what changed |
| --- | --- | --- | --- |
| V26-4096 | test_delivery_views_adopter | program-2 | part of a program in a string: child_transport line 393 |
| V26-3821 | test_planning_record | program-1 | part of a program in a string: rebuild_preview line 738 |
| V26-4190 | test_run_delivery_peers | source-text-1 | string in a Dict: lead_sync line 958 |
| V26-4190 | test_run_delivery_peers | source-text-2 | string in a Dict: lead_sync line 958 |
| V26-4384 | test_run_delivery | local-2 | local variable: close_out line 17760 |

### Step a

| Story | Module | Shown by | How the module mentions what changed |
| --- | --- | --- | --- |
| V26-4384 | test_run_delivery | local-2 | local variable: close_out line 17760 |

### Step b strict

| Story | Module | Shown by | How the module mentions what changed |
| --- | --- | --- | --- |
| V26-4245 | test_run_delivery_tool_commits | form-1 | string in a Compare: "run" line 59 |
| V26-4096 | test_delivery_views_adopter | program-2 | part of a program in a string: child_transport line 393 |
| V26-3821 | test_planning_record | program-1 | part of a program in a string: rebuild_preview line 738 |
| V26-4190 | test_run_delivery_peers | source-text-1 | string in a Dict: lead_sync line 958 |
| V26-4190 | test_run_delivery_peers | source-text-2 | string in a Dict: lead_sync line 958 |
| V26-4384 | test_run_delivery | local-2 | local variable: close_out line 17760 |

### Step b

| Story | Module | Shown by | How the module mentions what changed |
| --- | --- | --- | --- |
| V26-4245 | test_run_delivery_tool_commits | form-1 | string in a Compare: "run" line 59 |
| V26-4384 | test_run_delivery | local-2 | local variable: close_out line 17760 |

### Step c

| Story | Module | Shown by | How the module mentions what changed |
| --- | --- | --- | --- |
| V26-4245 | test_run_delivery_tool_commits | form-1 | string in a Compare: "run" line 59 |
| V26-4113 | test_cut_release | import-1 | import from another module: verify_release line 18; attribute of another object: verify_release line 425; string given to mock.patch.object: verify_release line 434; local variable: verify_release line 623 |
| V26-4113 | test_delivery_provider | import-1 | import from another module: verify_release line 17; local variable: verify_release line 871 |
| V26-4113 | test_delivery_views | import-1 | import from another module: verify_release line 24; local variable: verify_release line 614 |
| V26-4113 | test_jira_profile | import-1 | import from another module: verify_release line 14; local variable: verify_release line 253 |
| V26-4113 | test_lifecycle | import-1 | import from another module: verify_release line 20; docstring: verify_release line 827; part of a longer string: verify_release line 828; local variable: verify_release line 353 |
| V26-4113 | test_linear_profile | import-1 | import from another module: verify_release line 17; local variable: verify_release line 267 |
| V26-4113 | test_product_release | import-1 | import from another module: verify_release line 16; local variable: verify_release line 210 |
| V26-4113 | test_profile_inventory | import-1 | import from another module: verify_release line 11; local variable: verify_release line 39 |
| V26-4113 | test_provenance | import-1 | import from another module: verify_release line 12; local variable: verify_release line 222 |
| V26-4113 | test_provider_qualification | import-1 | string given to mock.patch.object: verify_release line 101 |
| V26-4113 | test_qualification | import-1 | import from another module: verify_release line 15; local variable: verify_release line 82 |
| V26-4113 | test_release_archive | import-1 | import from another module: verify_release line 17; local variable: verify_release line 45 |
| V26-4113 | test_release_integration | import-1 | import from another module: verify_release line 14; local variable: verify_release line 286 |
| V26-4113 | test_run_delivery | import-1 | import from another module: verify_release line 52; local variable: verify_release line 957 |
| V26-4113 | test_cut_release | import-3 | import from another module: verify_release line 18; attribute of another object: verify_release line 425; string given to mock.patch.object: verify_release line 434; local variable: verify_release line 623 |
| V26-4113 | test_delivery_provider | import-3 | import from another module: verify_release line 17; local variable: verify_release line 871 |
| V26-4113 | test_delivery_views | import-3 | import from another module: verify_release line 24; local variable: verify_release line 614 |
| V26-4113 | test_jira_profile | import-3 | import from another module: verify_release line 14; local variable: verify_release line 253 |
| V26-4113 | test_lifecycle | import-3 | import from another module: verify_release line 20; docstring: verify_release line 827; part of a longer string: verify_release line 828; local variable: verify_release line 353 |
| V26-4113 | test_linear_profile | import-3 | import from another module: verify_release line 17; local variable: verify_release line 267 |
| V26-4113 | test_product_release | import-3 | import from another module: verify_release line 16; local variable: verify_release line 210 |
| V26-4113 | test_profile_inventory | import-3 | import from another module: verify_release line 11; local variable: verify_release line 39 |
| V26-4113 | test_provenance | import-3 | import from another module: verify_release line 12; local variable: verify_release line 222 |
| V26-4113 | test_provider_qualification | import-3 | string given to mock.patch.object: verify_release line 101 |
| V26-4113 | test_qualification | import-3 | import from another module: verify_release line 15; local variable: verify_release line 82 |
| V26-4113 | test_release_archive | import-3 | import from another module: verify_release line 17; local variable: verify_release line 45 |
| V26-4113 | test_release_integration | import-3 | import from another module: verify_release line 14; local variable: verify_release line 286 |
| V26-4164 | test_delivery_key_collision | command-2 | string given to fx.flow: "lead-init" line 169 |
| V26-4164 | test_lead_add_lane | command-2 | string given to fx.flow: "lead-init" line 146 |
| V26-4164 | test_lead_plan_changes | command-2 | string given to fx.flow: "lead-init" line 33 |
| V26-4164 | test_planning_record | command-2 | string given to self.refused: "lead-init" line 335; string given to self.flow: "lead-setup" line 348 |
| V26-4164 | test_region_claims | command-2 | string given to fx.flow: "lead-init" line 502 |
| V26-4164 | test_run_delivery_gaps | command-2 | string given to cls.fx.flow: "lead-init" line 179; string given to fx.flow: "lead-init" line 364 |
| V26-4164 | test_run_delivery_hooks | command-2 | string given to fx.flow: "lead-init" line 83 |
| V26-4164 | test_run_delivery_hosted | command-2 | string given to self.command: "lead-init" line 1756; string in a For: lead_init line 1551; string given to SimpleNamespace: "lead-init" line 1591 |
| V26-4164 | test_run_delivery_plan_review | command-2 | string in a Assign: "lead-setup" line 499; string given to fx.flow: "lead-init" line 519 |
| V26-4164 | test_run_delivery_pr_review | command-2 | string given to self.ok: "lead-init" line 122 |
| V26-4164 | test_run_delivery_questions | command-2 | string given to fx.flow: "lead-init" line 181 |
| V26-4164 | test_run_delivery_review_wait | command-2 | string given to fx.flow: "lead-init" line 45 |
| V26-4164 | test_run_delivery_tracker | command-2 | string given to fx.flow: "lead-init" line 2386; string in a Assign: "lead-setup" line 2933; string given to self.assertIn: "lead-setup" line 2159 |
| V26-4164 | test_waits_review | command-2 | string given to fx.flow: "lead-init" line 50 |
| V26-4165 | test_run_delivery_plan_preview | direct-1 | string given to unittest.mock.patch.object: draft_delivery line 3130 |
| V26-4384 | test_run_delivery | local-2 | local variable: close_out line 17760 |

Steps (a) and (b) each lose a module that runs a whole delivery and never refers to what changed. Today's rule proposes it by accident:

- V26-4384 `test_run_delivery` closes a delivery, which reaches `full_health_step` through the supervisor. It is proposed today for a local variable called `close_out`. Step (a) drops it. The fault turned it red in both of two runs, and it passed without the fault both times.
- V26-4245 `test_run_delivery_tool_commits` starts a delivery through another test's fixture, which reaches `_init`. It is proposed today for the string "run", which it compares syntax-tree names with. Step (b) drops it.

Neither holds a reference the rule could recognise, and neither only reads a file's text, so decision 5 doesn't let an entry stand in for the step on this ground. The lead accepts the loss of `test_run_delivery` for V26-4384. The second module also polices `run_delivery.py`'s text, and the reader entry V26-4418 adds for it lists `skills/run-delivery/scripts/run_delivery.py`, so that entry brings it back for V26-4245.

## Planted faults

Each was planted in a story's changed function. *Proves* names a kind only when a red module is proposed through that kind alone: with the kind switched off, the replay finds the module gone.

| Fault | Story | Planted in | What it does | Ran | Red | Proves |
| --- | --- | --- | --- | --- | --- | --- |
| form-1 | V26-4245 | `_init` | an integration in the seed is refused | 13 | test_run_delivery_tool_commits 3 | - |
| form-2 | V26-4245 | `forge` | the forge is asked with no repository | 13 | none | - |
| form-3 | V26-3527 | `run` | a command that exits 1 counts as done | 4 | none | - |
| form-4 | V26-3527 | `git` | the answer keeps its newline | 4 | none | - |
| form-7 | V26-4240 | `takeable` | a held candidate is taken | 5 | none | - |
| form-8 | V26-4240 | `parked_by` | a queued row no wait holds counts as held | 5 | none | - |
| form-5 | V26-4345 | `_append_journal_locked` | an invalid entry is written | 7 | none | - |
| form-6 | V26-4345 | `Adapter.markers` | two messages may share a marker | 7 | none | - |
| import-1 | V26-4113 | `MAX_TOTAL_BYTES` | the cap refuses every archive | 15 | test_cut_release 15, test_delivery_provider 23, test_delivery_views 1, test_jira_profile 3, test_lifecycle 35, test_linear_profile 6, test_linear_qualification 20, test_product_release 9, test_profile_inventory 1, test_provenance 1, test_provider_qualification 6, test_qualification 9, test_release_archive 10, test_release_integration 1, test_run_delivery 17 | import: test_delivery_provider, test_delivery_views, test_jira_profile, test_lifecycle, test_linear_profile, test_product_release, test_profile_inventory, test_provenance, test_qualification, test_release_archive, test_release_integration, test_run_delivery; patch: test_provider_qualification; direct caller: test_cut_release, test_delivery_provider, test_delivery_views, test_jira_profile, test_lifecycle, test_linear_profile, test_product_release, test_profile_inventory, test_provenance, test_provider_qualification, test_qualification, test_release_archive, test_release_integration, test_run_delivery |
| import-2 | V26-4113 | `MAX_TOTAL_BYTES` | the cap refuses nothing | 15 | none | - |
| import-3 | V26-4113 | `MAX_TOTAL_BYTES` | the cap refuses an archive over 1 MiB | 13 | test_cut_release 15, test_delivery_provider 23, test_delivery_views 1, test_jira_profile 3, test_lifecycle 35, test_linear_profile 6, test_product_release 9, test_profile_inventory 1, test_provenance 1, test_provider_qualification 6, test_qualification 9, test_release_archive 8, test_release_integration 1 | import: test_delivery_provider, test_delivery_views, test_jira_profile, test_lifecycle, test_linear_profile, test_product_release, test_profile_inventory, test_provenance, test_qualification, test_release_archive, test_release_integration; patch: test_provider_qualification; direct caller: test_cut_release, test_delivery_provider, test_delivery_views, test_jira_profile, test_lifecycle, test_linear_profile, test_product_release, test_profile_inventory, test_provenance, test_provider_qualification, test_qualification, test_release_archive, test_release_integration |
| patch-1 | V26-4164 | `journal_held_before` | the function is renamed with its caller | 18 | test_program_state 1 | patch: test_program_state |
| patch-2 | V26-4164 | `journal_held_before` | the function takes an argument its caller passes | 18 | test_program_state 1 | patch: test_program_state |
| command-2 | V26-4164 | `journal_held_decisions` | it refuses, so lead-init does | 18 | test_delivery_key_collision 3, test_lead_add_lane 6, test_lead_plan_changes 7, test_merge_check 2, test_planning_record 2, test_region_claims 3, test_run_delivery_gaps 2, test_run_delivery_hooks 36, test_run_delivery_hosted 4, test_run_delivery_peers 7, test_run_delivery_plan_review 8, test_run_delivery_pr_review 64, test_run_delivery_questions 1, test_run_delivery_review_wait 1, test_run_delivery_tracker 37, test_waits_review 4 | command: test_delivery_key_collision, test_lead_add_lane, test_lead_plan_changes, test_merge_check, test_planning_record, test_region_claims, test_run_delivery_gaps, test_run_delivery_hooks, test_run_delivery_plan_review, test_run_delivery_pr_review, test_run_delivery_questions, test_run_delivery_review_wait, test_run_delivery_tracker, test_waits_review; direct caller: test_delivery_key_collision, test_lead_add_lane, test_lead_plan_changes, test_planning_record, test_region_claims, test_run_delivery_gaps, test_run_delivery_hooks, test_run_delivery_hosted, test_run_delivery_plan_review, test_run_delivery_pr_review, test_run_delivery_questions, test_run_delivery_review_wait, test_run_delivery_tracker, test_waits_review |
| command-1 | V26-4189 | `lead_wait` | the command ends at once, waiting for nothing | 6 | test_run_delivery_peers 1 | command: test_run_delivery_peers |
| command-3 | V26-4189 | `hold_lease` | the lease names another process | 6 | none | - |
| direct-2 | V26-4169 | `copy_latest` | it raises | 8 | test_run_delivery_hosted 1 | name: test_run_delivery_hosted |
| command-4 | V26-4231 | `record_focused` | it refuses under the focused posture | 3 | none | - |
| program-2 | V26-4096 | `child_transport` | the request child is given a method it refuses | 4 | test_delivery_views_adopter 1 | program: test_delivery_views_adopter |
| program-1 | V26-3821 | `preview_writer_step` | it raises, so rebuild_preview does | 4 | test_planning_record 2, test_run_delivery_plan_preview 20 | program: test_planning_record |
| direct-3 | V26-4179 | `build_preview` | it raises | 2 | none | - |
| direct-1 | V26-4165 | `setup_outcome` | it raises | 2 | test_run_delivery_plan_preview 32 | patch: test_run_delivery_plan_preview; direct caller: test_run_delivery_plan_preview |
| name-1 | V26-4412 | `member_slug` | the plan's review slug is dropped | 3 | test_run_delivery_plan_preview 4 | - |
| name-2 | V26-3861 | `needs_summary` | a missing holder counts as the operator's | 4 | test_run_delivery_supervisor 1 | - |
| name-3 | V26-4008 | `narrate` | no piece counts as landed | 3 | test_delivery_views_render 1 | name: test_delivery_views_render |
| name-4 | V26-4008 | `narrate` | it raises | 3 | test_collab_join 6, test_delivery_views_render 2, test_orchestration_render 11 | name: test_collab_join, test_delivery_views_render, test_orchestration_render |
| source-text-1 | V26-4190 | `switch_base` | its wait on the merge slot is said as a push | 1 | test_run_delivery_peers 1 | source: test_run_delivery_peers |
| source-text-2 | V26-4190 | `abandon_base_switch` | its wait on the merge slot is said as a push | 1 | test_run_delivery_peers 1 | source: test_run_delivery_peers |
| local-1 | V26-4384 | `full_health_step` | an over-budget run holds the close | 1 | none | - |
| local-2 | V26-4384 | `full_health_step` | a passed run holds the close | 1 | test_run_delivery 1 | - |

### Faults that turned nothing red

12 faults turned no module red among those today's rule proposes that ran. Each was planted again under the tests that should notice it. In each story every module step (b) drops ran, so none of these faults hides a reader step (b) loses.

| Fault | Story | Run again with | Red there | What the empty result means |
| --- | --- | --- | --- | --- |
| form-2 | V26-4245 | test_run_delivery_pr_review, test_run_delivery_peers, test_forge_adapters | test_run_delivery_pr_review 1 (the story changes it) | Expected: only the modules step (b) drops ran, and none of them reads the change. The fault is sound. |
| form-3 | V26-3527 | test_run_delivery_hosted, test_run_delivery_tracker | test_run_delivery_tracker 1 (step (b) proposes it) | Expected: only the modules step (b) drops ran, and none of them reads the change. The fault is sound. |
| form-4 | V26-3527 | test_run_delivery_hosted, test_run_delivery_tracker | test_run_delivery_hosted 2 (the story changes it); test_run_delivery_tracker 37 (step (b) proposes it) | Expected: only the modules step (b) drops ran, and none of them reads the change. The fault is sound. |
| form-7 | V26-4240 | test_merge_queue | test_merge_queue 2 (the story changes it) | Expected: only the modules step (b) drops ran, and none of them reads the change. The fault is sound. |
| form-8 | V26-4240 | test_run_delivery_supervisor, test_lead_wait | test_run_delivery_supervisor 2 (the story changes it) | Expected: only the modules step (b) drops ran, and none of them reads the change. The fault is sound. |
| form-5 | V26-4345 | test_journal_kinds, test_orchestration_state | test_journal_kinds 11 (the story changes it); test_orchestration_state 3 (step (b) proposes it) | Expected: only the modules step (b) drops ran, and none of them reads the change. The fault is sound. |
| form-6 | V26-4345 | test_run_delivery_messaging | test_run_delivery_messaging 1 (the story changes it) | Expected: only the modules step (b) drops ran, and none of them reads the change. The fault is sound. |
| import-2 | V26-4113 | test_release_archive | none | A bad plant: no test at this commit covers the limit (one was added later). import-3 replaces it. |
| command-3 | V26-4189 | test_lead_wait, test_run_delivery_messaging, test_collab_colead_runtime | test_lead_wait 6 (the story changes it) | The aimed-at module never reaches the planted line. The fault is sound. |
| command-4 | V26-4231 | test_run_delivery_supervisor | test_run_delivery_supervisor 14 (the story changes it) | The aimed-at module never reaches the planted line. The fault is sound. |
| direct-3 | V26-4179 | test_run_delivery_plan_preview | test_run_delivery_plan_preview 49 (the story changes it) | The aimed-at module never reaches the planted line. The fault is sound. |
| local-1 | V26-4384 | test_run_delivery_supervisor | test_run_delivery_supervisor 1 (the story changes it) | Expected for the dropped module: it closes no delivery over budget. local-2, in the same function, does turn it red. |

### Tests that already failed

These failed with no fault planted, so no fault is credited with them.

| Story | Tests | Why |
| --- | --- | --- |
| V26-4008 | tests.test_merge_queue.MachineClaimQueueTests.test_a_candidate_accepted_as_the_waiting_turn_is_admitted_waits_for_the_next_turn | It failed once on a busy machine and passed three times of three alone. No fault ran it. |
| V26-4096 | tests.test_run_delivery.RunDeliveryLeadWorktreeTests.test_the_close_deletes_a_local_base_branch_merged_into_the_target_and_says_so; tests.test_run_delivery.RunDeliveryLeadWorktreeTests.test_the_close_keeps_a_local_base_branch_not_yet_merged_into_the_target_and_says_so; tests.test_run_delivery.RunDeliveryPlanFormatTests.test_a_delivery_joins_another_deliverys_integration_base_by_command_with_no_checkout_of_it | This machine's git 2.39.5: the fixtures relied on git 2.48 setting origin/HEAD on a fetch. Pull request 884 has fixed them on main since. |
| V26-3527 | tests.test_release_integration.ReleaseIntegrationTests.test_profiles_and_release_payload_include_exact_new_closure | It fails at the merged commit itself, alone too: its list of release files lacks three the story added. |

- `import-2` proved no kind, so `import-3` stands in for it.
- `name-1` proved no kind, so `name-3` stands in for it.
- `name-2` proved no kind, so `name-4` stands in for it.

The first twenty faults were written before any proposal of the new rule was read. The `form` ones, `name-4` and `import-3` came after, to cover the forms step (b) drops and to replace a fault that proved nothing. A story's three slowest modules, `test_run_delivery`, `test_run_delivery_supervisor` and `test_merge_queue`, mostly ran only where step (b) drops them, so step (c) may lose more than is shown.

## What the replay corrected

The readers a draft of steps (a) and (b) lost, each kept now and held by a test:

- a program held in a string that imports the source (`program-1`, V26-3821 `test_planning_record`);
- a test that reads the source's own text and looks a changed name up in it (`source-text-1` and `source-text-2`, V26-4190 `test_run_delivery_peers`);
- a program that loads the file an argument names (V26-4169 `test_run_delivery`);
- a module another source's function gives back, such as `tool._collab()` (V26-4345 `test_collab_join`, `test_planning_record`);
- a command run through a path a test function builds (V26-4345 `test_delivery_views_adopter`).

The last three were found by reading every dropped mention, not by a fault. A review then found two parser edits whose readers a later draft lost. Each reader fails under its edit and is proposed now:

- `writer-upgrade` in `skills/orchestrate-work/scripts/delivery_state.py`: `tests.test_orchestration_state` (red there: 3 of WriterGenerationTests) runs the "writer-upgrade" command, which the story changes in skills/orchestrate-work/scripts/delivery_state.py (tests/test_orchestration_state.py line 150).
- `validate` in `agent_skills/cli.py`: `tests.test_release_archive` (red there: test_archive_validates_outside_checkout) runs the "validate" command, which the story changes in agent_skills/cli.py (tests/test_release_archive.py line 389).

Faults that prove each kind: import 2, name 3, patch 5, command 2, program 2, source 2, direct caller 4.

## Recorded failures

This machine's archives hold 23 failed checks, naming 26 modules or checks. 3 were reached through the caller rule and nothing else, and no other failure can say anything about it:

- V26-3527: `tests.test_delivery_views_hosted`
- V26-3741: `tests.test_run_delivery`
- V26-3616: `tests.test_run_delivery_supervisor`

The others: the story changes it, 10; today's caller rule doesn't propose it, 4; it timed out, 4; no test module, 3; a declared reader or a guard brings it, 2.

A failed full-health or integration run is recorded for a batch of merges and names no module, so none is counted. The archives on the other machine, Olorin, weren't read: it was offline.

## What the steps drop

Every module a step drops, by the form its mentions of a changed name or command take.

### Step (a)

| Form | Modules | The modules |
| --- | --- | --- |
| part of a longer string | 23 | V26-3527 test_lead_wait: run line 24; V26-3527 test_profile_inventory: run line 39; V26-3527 test_release_integration: run line 148; V26-3741 test_lane_rows: handoff line 781; V26-3741 test_linear_profile: handoff line 134; V26-4096 test_orchestration_render: watch line 3286; V26-4096 test_run_delivery: watch line 18522; V26-4213 test_lead_add_lane: joins line 228; V26-4240 test_orchestration_state: serve line 3882; V26-4240 test_profile_inventory: knowledge line 22; V26-4240 test_release_integration: knowledge line 48; V26-4245 test_lane_rows: forge line 262; V26-4245 test_linear_profile: handoff line 134; V26-4245 test_program_view: rows line 44; V26-4245 test_run_delivery_plan_review: ready line 332; V26-4326 test_linear_profile: handoff line 134; V26-4326 test_run_delivery_gaps: handoff line 284; V26-4345 test_compound_learning_corpus: decision line 46; V26-4345 test_messaging_adapters: checked line 499; V26-4345 test_messaging_contract: markers line 338; V26-4345 test_program_hub_docs: read line 91; V26-4345 test_program_state: question line 70; V26-4345 test_readme: checked line 74 |
| comment | 11 | V26-4096 test_orchestration_render: watch line 1990; V26-4096 test_run_delivery: watch line 20585; V26-4213 test_collab_partitions: joins line 1145; V26-4240 test_orchestration_state: serve line 6309; V26-4240 test_profile_inventory: knowledge line 25; V26-4240 test_release_integration: knowledge line 46; V26-4245 test_lane_rows: rows line 571; V26-4245 test_planning_record: rows line 383; V26-4245 test_program_view: forge line 82; V26-4345 test_program_hub_docs: decision line 87; V26-4345 test_program_state: ship line 84 |
| local variable | 10 | V26-3527 test_lead_wait: state_tool line 39; V26-3616 test_lead_add_lane: rows line 252; V26-4096 test_run_delivery: watch line 20587; V26-4240 test_release_integration: node line 265; V26-4245 test_collab_scopes: ready line 85; V26-4245 test_lane_rows: rows line 775; V26-4245 test_program_view: rows line 211; V26-4345 test_program_hub_docs: sys line 14; V26-4345 test_program_state: sys line 28; V26-4384 test_run_delivery: close_out line 17760 |
| argument or keyword | 7 | V26-3527 test_lead_wait: lanes line 64; V26-3527 test_profile_inventory: text line 64; V26-3527 test_release_integration: text line 240; V26-4240 test_release_integration: node line 264; V26-4245 test_collab_scopes: ready line 80; V26-4245 test_program_view: rows line 102; V26-4345 test_program_state: read line 38 |
| docstring | 7 | V26-3527 test_lead_wait: run line 255; V26-4240 test_orchestration_state: serve line 3289; V26-4245 test_plan_sync: forge line 1; V26-4245 test_program_view: forge line 1103; V26-4345 test_messaging_adapters: checked line 1; V26-4345 test_program_hub_docs: read line 1; V26-4345 test_program_state: read line 209 |
| attribute of another object | 6 | V26-3527 test_lead_wait: run line 55; V26-3527 test_profile_inventory: run line 59; V26-3527 test_release_integration: run line 240; V26-3741 test_lane_rows: handoff line 186; V26-4245 test_lane_rows: handoff line 186; V26-4412 test_program_view: member_slug line 287 |
| string in a Dict | 6 | V26-3527 test_lead_wait: lanes line 66; V26-4245 test_lane_rows: forge line 263; V26-4245 test_program_view: rows line 690; V26-4345 test_messaging_adapters: markers line 75; V26-4345 test_messaging_contract: markers line 256; V26-4345 test_program_state: question line 70 |
| string in a Subscript | 4 | V26-3527 test_lead_wait: lanes line 568; V26-4345 test_messaging_adapters: markers line 201; V26-4345 test_messaging_contract: markers line 94; V26-4345 test_program_state: rows line 510 |
| its own attribute | 4 | V26-3616 test_region_grants: one_pass line 251; V26-3861 test_run_delivery_messaging: write_needs line 440; V26-4169 test_region_claims: one_pass line 579; V26-4169 test_region_grants: one_pass line 251 |
| string given to self.assertEqual | 3 | V26-3527 test_release_integration: git line 163; V26-4240 test_release_integration: node line 249; V26-4245 test_release_integration: gh line 250 |
| string given to self.ok | 2 | V26-4345 test_messaging_adapters: markers line 201; V26-4345 test_messaging_contract: markers line 92 |
| import from another module | 2 | V26-4345 test_program_hub_docs: sys line 8; V26-4345 test_program_state: sys line 13 |
| its own definition | 2 | V26-3861 test_run_delivery_messaging: write_needs line 89; V26-4169 test_region_claims: one_pass line 550 |
| string given to self.assertIn | 1 | V26-4240 test_release_integration: harness line 350 |
| string given to self.channel.run | 1 | V26-4345 test_messaging_contract: markers line 248 |
| string in a Set | 1 | V26-4345 test_messaging_contract: markers line 93 |
| string given to self.adapter | 1 | V26-4345 test_messaging_adapters: markers line 472 |
| string given to discord_adapter.run | 1 | V26-4345 test_messaging_adapters: markers line 457 |

### Step (b)

| Form | Modules | The modules |
| --- | --- | --- |
| part of a longer string | 7 | V26-3527 test_delivery_posture_vectors: run line 31; V26-4240 test_plan_sync: committed line 250; V26-4245 test_collab_colead: handoff line 64; V26-4245 test_program_state: ship line 855; V26-4245 test_run_delivery_gaps: handoff line 284; V26-4326 test_program_state: ship line 665; V26-4326 test_waits: merging line 271 |
| string in a Dict | 6 | V26-4245 test_lead_add_lane: "start" line 120; V26-4245 test_program_state: "handoff" line 546; V26-4245 test_run_delivery_gaps: "followup" line 417; V26-4326 test_program_state: "handoff" line 357; V26-4326 test_run_delivery_plan_review: "merged" line 968; V26-4326 test_waits: "merged" line 81 |
| docstring | 6 | V26-3527 test_delivery_posture_vectors: git line 43; V26-4240 test_plan_sync: forge line 1; V26-4245 test_collab_colead: rows line 1; V26-4245 test_program_state: ship line 829; V26-4326 test_program_state: ship line 639; V26-4326 test_waits: merging line 241 |
| comment | 4 | V26-3527 test_delivery_posture_vectors: git line 28; V26-4240 test_plan_sync: committed line 557; V26-4245 test_program_state: ship line 131; V26-4326 test_program_state: ship line 84 |
| attribute of another object | 3 | V26-3527 test_delivery_posture_vectors: run line 47; V26-4245 test_collab_colead: handoff line 55; V26-4326 test_waits: handoff line 391 |
| string in a Subscript | 2 | V26-4245 test_program_state: rows line 699; V26-4245 test_run_delivery_gaps: "followup" line 419 |
| local variable | 2 | V26-4245 test_lead_add_lane: rows line 274; V26-4245 test_program_state: rows line 870 |
| argument or keyword | 2 | V26-3527 test_delivery_posture_vectors: text line 48; V26-4245 test_program_state: rows line 997 |
| string in a For | 2 | V26-4326 test_program_state: merging line 392; V26-4326 test_waits: merging line 484 |
| string given to m.get | 1 | V26-4245 test_run_delivery_gaps: "followup" line 420 |
| its own attribute | 1 | V26-4245 test_program_state: rows line 926 |
| string given to self.runner().run_command | 1 | V26-4245 test_collab_colead: "run" line 479 |
| string in a Compare | 1 | V26-4245 test_run_delivery_tool_commits: "run" line 59 |
| string in a Assign | 1 | V26-4326 test_waits: "merged" line 296 |
| string given to apply | 1 | V26-4326 test_waits: "merged" line 1453 |
| string given to self.sibling | 1 | V26-4326 test_waits: "merged" line 1502 |
| string given to run_git | 1 | V26-3527 test_delivery_posture_vectors: config line 89 |
| string in a BinOp | 1 | V26-3527 test_delivery_posture_vectors: lanes line 395 |
| string given to self.record.tool | 1 | V26-3741 test_lead_wait: "handoff" line 191 |
| string given to git | 1 | V26-4240 test_plan_sync: "add" line 108 |
| string given to original['text'].replace | 1 | V26-4189 test_delivery_views_hosted_projection: "lead-wait" line 229 |

## Reached only through a helper

18 test modules reach `run_delivery.py` only through a test helper and never name it. Neither rule proposes them; this is a finding, not a change: `test_collab_messaging`, `test_collab_two_machines`, `test_core_boundary`, `test_delivery_views_plan`, `test_delivery_views_plan_fixtures`, `test_handoff_listing`, `test_merge_queue`, `test_narrator`, `test_ownership_lock_race`, `test_review_grace`, `test_review_orchestration`, `test_run_delivery_compounding`, `test_run_delivery_finish`, `test_run_delivery_format`, `test_run_delivery_lens_request`, `test_run_delivery_pr_review_gates`, `test_shared_outputs`, `test_workflow_observation`.
