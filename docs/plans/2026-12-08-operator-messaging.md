---
reviewSlug: operator-messaging
title: "feat: Reach the operator through a messaging channel, and hear the answer there"
type: feature
status: draft
date: 2026-12-08
execution_posture: test-first
context: A lead brings the operator a question only in its own session, and "Needs you" is shown only where the operator is already looking, so a lead that needs a person waits until that person comes back. This plan records the lead's question as a fact, carries it to a messaging channel, and brings the operator's reply back as a fact the lead wakes on. Slack is the first provider and Discord the second.
---

# Reach the operator through a messaging channel, and hear the answer there

## Outcome

A lead's question to the operator becomes a journalled fact with its recommendation, and its answer another. Where a
repository configures a messaging channel, the delivery's supervisor posts those facts and the few "Needs you" items
only a person clears, reads the operator's replies, and journals each as a fact that wakes the lead. A message never
runs anything: the lead reads it, decides, records the decision and replies. With no channel configured, questions and
answers are still recorded and shown in "Needs you", and nothing else changes.

## Decisions

The operator settled these on 2026-12-08, before the plan was written.

1. **The channel is a projection of the journal, both ways.** Outbound, only journal facts and "Needs you" edges are
   posted, in the kind registry's words. Inbound, a message becomes a journal entry. No agent posts to or reads the
   channel itself, through a host connector or otherwise; the supervisor's messaging loop is the only path.
2. **A message is data, never a command.** An inbound message wakes the lead and nothing more. The lead stays the
   only actor: what it does in response is a `decision.recorded` or a `question.answered` naming the message.
3. **A channel answer counts for every operator reason by default.** The configuration's `sessionOnly` lists the
   reasons whose answer must be given in the lead's session; a channel reply to such a question is journalled and
   answered with where to give it, and `lead-answer` refuses to record it as the answer.
4. **Only roster senders are heard.** The configuration lists the operators' provider identities. A reply from
   anyone else is counted and never journalled, and wakes nothing.
5. **An answer is bound by structure, not by reading.** A reply counts toward a question only when the provider says
   it replies to that question's own post. Where the question offered options, a reply that is exactly one option's
   id is that choice; anything else is free text for the lead to read.
6. **Message text is kept in the journal, bounded and checked.** At most `textLimit` characters (default 2,000) are
   stored, so the text reaches archives and the hosted view. A message holding a configured secret's value is
   journalled with its text withheld, and the sender is asked to revoke it.
7. **An asleep lead is not woken.** A message that arrives while no `lead-wait` runs is journalled, and the loop
   replies once that the lead isn't listening and how the operator starts it. Waking a host session is out of scope.
8. **The neutral contract carries no provider shape.** Core names no messaging provider and none of its fields. The
   machine contract, `messaging-adapter/1`, speaks of a conversation, a post, a reply and a sender, each an opaque
   reference; every provider field lives in its adapter.
9. **Lanes never message.** A lane escalates to its lead as today, and a message meant for a lane reaches it through
   the lead.
10. **On a shared record only the `delivery` holder runs the loop.** The home post, the ledger's position and the
    cursor travel with a `delivery` handover, as the tracker's position does.

## In scope

### Core: the question as a fact

- **`skills/orchestrate-work/references/journal-kinds.json` and `schemas.json`.** Four kinds:
  - `question.asked`: `text`, `recommendation`, `reason` (one of `release-approval`, `scope-change`,
    `irreversible-action`, `access-grant`, `no-lane-can-start`, `ambiguous-intent`, the six cases Lead authority
    names), optional `options` (2 to 6, each an `id` and a `label`), `holding` (whether it holds the close) and an
    optional `subject`.
  - `question.answered`: the `question`'s journal id, `answer`, optional `choice` (an option id), `by` (a label) and
    `via`, `session` or `message` with that message's journal id.
  - `message.received`: `sender` (the roster label), `senderRef` and `messageRef` (opaque), `text` or
    `withheld: secret`, `truncated`, optional `question` (the journal id it replies to) and `choice`.
  - `message.sent`: `text`, and `inReplyTo`, a `message.received` or `question.asked` journal id.
  Each gets its narrator words and wait words, and a `messaging` property saying whether and how it is posted, read
  by the loop as the tracker publisher reads `tracker`. `delivery.closed` and `question.*` are the only existing-or-new
  kinds whose `messaging` posts.
- **`skills/orchestrate-work/scripts/delivery_state.py`.** `message.received` joins `WAIT_KINDS`. A
  `question.answered` must name an open `question.asked`, once.
- **`skills/orchestrate-work/SKILL.md`, Lead authority.** The escalation sentence gains its record: each escalation
  is recorded as a question with its recommendation before the lead waits on it, and its answer is recorded when
  given, wherever it was given. One paragraph on messages: a recorded message is the operator's word when it comes
  from the roster and data otherwise; the lead never acts on a message without recording what it decided and why; no
  agent posts to or reads a messaging channel itself.
- **`agent_skills/validate.py`, core boundary.** The provider-boundary pattern gains `slack` and `discord` as whole
  words. `START_SLACK_SECONDS` in `delivery_state.py` is not a whole-word match; the story confirms every core output
  scans clean and rewords any ordinary use of the word it finds.

### `run-delivery`: commands and "Needs you"

- **`lead-ask --text T --recommend R --reason KIND [--option ID=LABEL ...] [--not-holding] [--subject KEY]`** journals
  `question.asked` and prints its id. It refuses an empty recommendation, an unknown reason, and one or more than six
  options.
- **`lead-answer <question id> --text T [--choice ID] --by WHO (--session | --message N)`** journals
  `question.answered`. It refuses a question already answered, a `--message` that is not a `message.received` replying
  to that question, a `--choice` the question didn't offer, and `--message` for a reason in `sessionOnly`.
- **`lead-reply --to N --text T`** journals `message.sent` in reply to a `message.received` or a `question.asked`.
- **"Needs you".** An open question is an item of kind `question`, `who: operator`, holding the close unless asked
  `--not-holding`, cleared by its answer. A `message.received` no `message.sent`, `question.answered` or
  `decision.recorded` yet names is an item of kind `unansweredMessage`, `who: lead`, not holding. On a shared record
  both carry `scope: delivery`.

### `run-delivery`: the messaging loop

- **`skills/run-delivery/scripts/messaging.py`.** A supervisor child, started when the configuration names a
  messaging adapter and, on a shared record, only on the seat holding `delivery`. Every `pollSeconds` (default 15, at
  least 5) it publishes, then fetches. A loop that won't stay up is the existing "won't stay up" blocker.
- **Configuration**, `messaging` in the delivery-flow file beside `tracker`: `adapter` (`slack`, `discord` or an
  `argv`), `conversation` (the destination, opaque to the tool), `tokenEnv`, `pollSeconds`, `roster` (each a `sender`
  identity and a shown `label`), `sessionOnly` (reasons, default none), `link` (`none`, the default, or `hosted`) and
  `textLimit`. `doctor`, `lead-setup` and `lead-init` refuse a malformed block naming the field, an empty roster where
  the adapter can fetch, and a missing token variable; none of them writes it.
- **Outbound.** `lead-init` has the loop post the delivery's home post. Afterwards:
  - a `question.asked` is a post of its own, so its replies are its own; its `question.answered` is a reply reading
    "Recorded:" with the answer, and the question's post is amended to say it is answered;
  - a `message.sent` is a reply to what it answers;
  - a "Needs you" item that is `who: operator`, or of kind `listener`, is a reply to the home post when it first
    appears and is amended when it clears; the loop keeps the item's identity and state in its ledger, since "Needs
    you" itself is derived and never stored;
  - `delivery.closed` amends the home post and replies to it.
  With `link: hosted` the home post carries the hosted link; otherwise no post carries one. Every post is checked for
  configured secret values as a hosted cut is, and a hit is a `failed` ledger line and a "Needs you" item, never a
  post.
- **Inbound.** The loop fetches the replies to its own posts since its cursor. For each, in order: a sender outside
  the roster is counted in the ledger and dropped; a `messageRef` already in the ledger is skipped; otherwise the
  text is cut to `textLimit`, checked for secrets, and journalled as `message.received`, with `question` when it
  replies to a question's post and `choice` when its trimmed text is exactly one option id, compared without case.
  Then: a secret hit gets a reply asking the sender to revoke it; a reply to a `sessionOnly` question gets a reply
  saying the answer is given in the lead's session; and when no `lead-wait` lease is live, one reply per quiet
  stretch says the lead isn't listening and prints the exact `lead-wait` command.
- **The ledger**, `messaging.jsonl` beside the record, under its own lock: one line per outbound fact or item edge
  with its `messageRef` and outcome (`post`, `amend`, `skip`, `failed`), one per inbound `messageRef` with the journal
  id it became or `dropped`, and the cursor. Transient and permanent failures are classed as the tracker publisher
  classes them. An uncertain post is settled by the adapter's `markers`, never by posting again.

### `run-delivery`: the adapter contract and adapters

- **`messaging-adapter/1`**, documented in `references/config.md` beside `tracker-adapter/1` and called the same way,
  one JSON object on stdout:
  - `describe` prints `{"textLimit", "fetch"}`: the longest post, and whether the adapter can read replies. An adapter
    that cannot fetch is outbound-only, and `doctor` says so.
  - `post --conversation C --marker M --body-file F [--reply-to REF]` prints `{"messageRef"}`.
  - `amend --message REF --body-file F` prints `{}`.
  - `markers --conversation C [--reply-to REF]` prints `{"markers": [{"marker", "messageRef"}]}`.
  - `fetch --conversation C --roots REF,... [--after CURSOR]` prints `{"messages": [{"messageRef", "senderRef",
    "replyTo", "text", "at"}], "cursor"}`: replies to the named posts only, oldest first, never the adapter's own
    posts.
  - A failure exits non-zero and prints `{"error", "httpStatus"}`.
- **`skills/run-delivery/adapters/messaging_slack.py`.** A bot token from `tokenEnv`. The conversation is a channel;
  a post is a channel message and a reply a message in its thread; `senderRef` is the user id; the marker rides in
  message metadata.
- **`skills/run-delivery/adapters/messaging_discord.py`.** A bot token. A reply is a message referencing the post; the
  marker is the message nonce where it reads back, else a trailing code. It exists to prove the contract fits a
  second provider.
- **Shared records.** `collab give --scope delivery` waits for no post in flight, stops the loop, and carries the
  ledger and cursor in the handover; the new holder's supervisor starts its loop on the pass that ingests it. Posts
  use each item's `saidAll` wording. A `seat:`-scoped item is posted only when its seat holds `delivery`.
- **Registry and documents.** `catalog.json`, the `run-delivery`, `linear` and `jira` profiles' `expectedFiles` and
  descriptions, `provenance.lock.json`'s new outputs, `references/config.md`, `references/adopting.md` (an optional
  section: create the bot, set the token variable, write the block, run `doctor`), the run-delivery `SKILL.md`
  command table, and the README.

## Out of scope

- Waking a host session from a message, and any hosted service that receives provider events.
- Buttons, reactions, slash commands, files, direct messages and mentions of a person.
- Lanes posting or reading; agents using a host's messaging connector for a delivery.
- Posting the journal stream: story-level updates stay with the tracker.
- Any third provider, and any change to how seats, labels or `--granted-by` establish identity.

## Finish line

- Both plan lenses align.
- The tests below pass, the registry validates, and `update-provenance.py --check` is clean.
- The full local suite passes on macOS with Python 3.11 inside the suite budget:
  `.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json` exits 0, with no budget number
  raised.
- A delivery with no `messaging` block starts no loop and writes no ledger, and the existing run-delivery scenarios
  pass unchanged.
- One real question is asked and answered through a Slack channel in this repository's own delivery, under a
  candidate release, before the final is tagged.

## Test scenarios

Every loop and adapter row runs against one fake `messaging-adapter/1` command, a file-backed stub under
`tests/fixtures/`, in process where it can; the loop's rows share one supervisor fixture per class. No test reaches a
provider.

- **Kinds.** Each new kind validates, is refused with an unknown field, and has narrator and wait words;
  `test_journal_kinds.py`'s counts and literal lists are re-derived. A second `question.answered` for one question is
  refused.
- **Commands.** Each refusal above, one subtest each, journals nothing. `lead-answer --message` on a `sessionOnly`
  reason is refused and `--session` accepted.
- **"Needs you".** An open question holds the close and its answer clears it; `--not-holding` is shown and doesn't
  hold; an unanswered message is listed until a reply, answer or decision names it.
- **Wake.** A running `lead-wait` returns on `message.received`, and on a shared record on a peer's.
- **Outbound.** Each posting kind posts once across two loop runs; a question's answer replies and amends; an
  operator item posts on appearing and amends on clearing, and one that flickers within a pass posts nothing; an
  uncertain post found by `markers` is not posted again; a post holding a configured secret is `failed`, listed in
  "Needs you" and never sent; no post carries the hosted link unless `link` is `hosted`.
- **Inbound.** A roster reply to a question is journalled with `question`; an exact option id sets `choice`, in any
  case and with surrounding spaces, and a near match doesn't; a non-roster reply is dropped, counted and wakes
  nothing; a reply fetched twice is journalled once; text over the limit is cut and marked; a secret is withheld and
  answered; a reply to nothing of the loop's is never fetched.
- **Not listening.** With no lease, one reply for several messages in a stretch, and another after the lead has
  listened and stopped again.
- **Contract.** The fake, the Slack adapter and the Discord adapter each pass one shared conformance class against
  recorded provider responses: every operation's output keys by set equality, the failure shape, and `fetch`
  excluding own posts.
- **Core boundary.** A core skill planted with "Post the question to Slack." and its digest refreshed fails with
  `core.leakage`; the same for `discord`; `slackened` and `START_SLACK_SECONDS` scan clean. Absence pins in every
  core output on the provider shapes `channel_id`, `thread_ts`, `guild`, `webhook` and `blocks`, paired with presence
  pins on `messageRef`, `senderRef` and `replyTo` in the kind registry. One absence pin is proven red with its digest
  refreshed.
- **Agent rule.** A presence pin on "no agent posts to or reads a messaging channel itself" in `orchestrate-work`,
  and a search by meaning across the `core` and `run-delivery` closures for text that lets an agent message, with
  absence pins on its synonyms.
- **Shared record.** A seat without `delivery` starts no loop; a handover carries the cursor so nothing is posted or
  journalled twice; a handover waits for a post in flight.
- **Doctor and profiles.** Absent block: an `ok` row, exit 0. Each malformed field, one subtest, exits 1 naming it.
  The three archives ship the loop and both adapters; `core` and `bootstrap` do not.

## Delivery

Story keys are placeholders until the epic is filed; `plan-rekey` replaces them.

1. **Two lanes.** Lane 1 holds the state tool, `run_delivery.py` and the loop; lane 2 the contract, the adapters and
   the documents.
2. **One owner of the registry files at a time.** `catalog.json`, `profiles/` and the provenance listing are lane 1's
   for MSG-3, which adds the loop's file, and pass to lane 2 when MSG-3 merges, for the adapters' files.
3. **Candidate first.** The record gains kinds, so the release goes out as a candidate, is applied here, carries the
   finish line's real question, and is then promoted on the same commit.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | MSG-1 | `skills/orchestrate-work/`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `tests/test_journal_kinds.py`, `tests/test_run_delivery_questions.py`, `tests/test_lead_wait.py` |
| 1 | 2 | MSG-2 | `skills/run-delivery/references/config.md`, `agent_skills/validate.py`, `tests/fixtures/messaging_adapter_fake.py`, `tests/test_messaging_contract.py`, `tests/test_core_boundary.py` |
| 2 | 1 | MSG-3, MSG-5 | `skills/run-delivery/scripts/messaging.py`, `catalog.json`, `profiles/`, `tests/test_run_delivery_messaging.py` |
| 3 | 2 | MSG-4, MSG-6 | `skills/run-delivery/adapters/`, `catalog.json`, `profiles/`, `tests/test_messaging_adapters.py` |
| 4 | 1 | MSG-7 | `tests/test_collab_messaging.py` |
| 4 | 2 | MSG-8 | `README.md`, `skills/run-delivery/references/adopting.md`, `tests/test_readme.py` |

## Stories

### MSG-1. Record the lead's question to the operator, and its answer, as facts

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/wait-words.json`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/SKILL.md`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `tests/test_journal_kinds.py`,
`tests/test_run_delivery_questions.py` and `tests/test_lead_wait.py`. Scope: all four kinds and the `WAIT_KINDS`
change, the Lead authority text, `lead-ask`, `lead-answer --session`, `lead-reply`, both "Needs you" items, and the
Kinds, Commands, "Needs you", Wake and Agent rule scenarios.

### MSG-2. Define the messaging adapter contract, and keep its providers out of core

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/references/config.md`,
`agent_skills/validate.py`, `tests/fixtures/messaging_adapter_fake.py`, `tests/test_messaging_contract.py` and
`tests/test_core_boundary.py`. Scope: the `messaging-adapter/1` section, the fake adapter, the shared conformance
class, the boundary pattern, and the Core boundary scenarios.

### MSG-3. Post questions, answers and operator items to the channel

Lane 1, tier 2, after MSG-1 and MSG-2. Test-first. Files: `skills/run-delivery/scripts/messaging.py`,
`skills/run-delivery/scripts/run_delivery.py`, `catalog.json`, `profiles/run-delivery.json`, `profiles/linear.json`,
`profiles/jira.json` and `tests/test_run_delivery_messaging.py`. Scope: the configuration and its refusals, the
supervisor child, the home post, Outbound, the ledger, and the Outbound and Doctor scenarios.

### MSG-4. Ship the Slack adapter

Lane 2, tier 3, after MSG-3. Test-first. Files: `skills/run-delivery/adapters/messaging_slack.py`, `catalog.json`,
`profiles/run-delivery.json`, `profiles/linear.json`, `profiles/jira.json` and `tests/test_messaging_adapters.py`.
Scope: the Slack adapter against the conformance class, and the Profiles scenario for its file.

### MSG-5. Hear the operator's replies, and wake the lead on them

Lane 1, tier 2, after MSG-3. Test-first. Files: `skills/run-delivery/scripts/messaging.py`,
`skills/run-delivery/scripts/run_delivery.py` and `tests/test_run_delivery_messaging.py`. Scope: Inbound, the roster,
`lead-answer --message` with `sessionOnly`, the not-listening reply, and the Inbound and Not listening scenarios.

### MSG-6. Ship the Discord adapter

Lane 2, tier 3, after MSG-4. Test-first. Files: `skills/run-delivery/adapters/messaging_discord.py`, `catalog.json`,
`profiles/run-delivery.json`, `profiles/linear.json`, `profiles/jira.json` and `tests/test_messaging_adapters.py`.
Scope: the Discord adapter against the same conformance class, unchanged.

### MSG-7. Carry the channel across a `delivery` handover

Lane 1, tier 4, after MSG-5. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/scripts/messaging.py`, `skills/orchestrate-work/scripts/collab.py` and
`tests/test_collab_messaging.py`. Scope: Shared records and its scenarios.

### MSG-8. Document adopting a messaging channel

Lane 2, tier 4, after MSG-6. Sensor-only. Files: `README.md`, `skills/run-delivery/references/adopting.md`,
`docs/collaboration.md` and `tests/test_readme.py`. Scope: the adopting section, the README paragraph, and one
paragraph in the collaboration document.

## Risks

- **A roster account is taken over.** Its replies are then the operator's word. `sessionOnly` is the control, and the
  "Recorded:" reply makes a wrong answer visible in the channel before much rests on it.
- **Message text is public where the hosted view is.** Decision 6 keeps it; an adopter who can't accept that leaves
  the channel outbound-only by choosing an adapter setup that cannot fetch.
- **A provider drops or reorders replies.** The cursor and the per-`messageRef` ledger make ingest idempotent, not
  complete; a reply the provider never returns is never heard, and the open question stays in "Needs you".
- **Slack threads are flat.** A reply can be bound only to a thread's first post, which is why every question is a
  post of its own and not a reply to the home post.
- **`run_delivery.py` is one file.** Lane 1 holds it throughout, so no story in lane 2 touches it.
- **Polling cost.** One fetch covers the home post and the open questions; a delivery with many open questions makes
  a long `--roots` list, which the adapter pages.
- **Suite time.** The loop's tests start a supervisor; they share one fixture per class and use the in-process fake
  elsewhere, to stay inside the budget.
