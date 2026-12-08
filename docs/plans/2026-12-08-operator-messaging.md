---
reviewSlug: operator-messaging
title: "feat: Reach the operator through a messaging channel, and hear the answer there"
type: feature
status: approved
approved: 2026-12-08
date: 2026-12-08
execution_posture: test-first
context: A lead brings the operator a question only in its own session, and "Needs you" is shown only where the operator is already looking, so a lead that needs a person waits until that person comes back. This plan records the lead's question as a fact, carries it to a messaging channel, and brings the operator's reply back as a fact the lead wakes on. Discord is the first provider and Slack the second.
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
   posted, in the kind registry's words. The loop's own three automatic replies (Inbound, below) are journal facts
   like any other, journalled before they are posted. Inbound, a message becomes a journal entry. No agent posts to or
   reads the channel itself, through a host connector or otherwise; the supervisor's messaging loop is the only path.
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
6. **Message text is kept in the journal, bounded and checked.** At most `keepCharacters` (default 2,000) are stored,
   so the text reaches archives and the hosted view. A message holding a configured secret's value anywhere in its
   full text is journalled with its text withheld, and the sender is asked to revoke it.
7. **An asleep lead is not woken.** A message that arrives while the lead has not been listening is journalled, and
   the loop replies once that the lead isn't listening. Waking a host session is out of scope.
8. **The neutral contract carries no provider shape.** Core names no messaging provider and none of its fields. The
   machine contract, `messaging-adapter/1`, speaks of a conversation, a post, a reply and a sender, each an opaque
   reference; every provider field lives in its adapter.
9. **Lanes never message.** A lane escalates to its lead as today, and a message meant for a lane reaches it through
   the lead.
10. **On a shared record only the `delivery` holder runs the loop.** The ledger, which holds the home post and the
    cursor, travels with a `delivery` handover, as the tracker's position does.

## In scope

### Core: the question as a fact

- **`skills/orchestrate-work/references/journal-kinds.json` and `schemas.json`.** Four kinds:
  - `question.asked`: `text`, `recommendation`, `reason` (one of `release-approval`, `scope-change`,
    `irreversible-action`, `access-grant`, `no-lane-can-start`, `ambiguous-intent`, the six cases Lead authority
    names), optional `options` (2 to 6, each an `id` and a `label`), `holding` (whether it holds the close) and an
    optional `subject`.
  - `question.answered`: the `question`'s journal id, `answer`, optional `choice` (an option id), `by` (a label) and
    `via`, `session` or `message` with that message's journal id.
  - `message.received`: `sender` (the roster label), `senderRef` and `messageRef` (opaque), `replyTo` (the opaque
    reference of the loop's own post it replied to), `text` or `withheld: secret`, `truncated`, optional `question`
    (the journal id it replies to) and `choice`.
  - `message.sent`: `text`, `inReplyTo` (a `message.received` or `question.asked` journal id), and an optional
    `auto`, one of `secret`, `session-only` or `not-listening`, on a reply the loop wrote itself.
  Each gets its narrator words and wait words, and a `messaging` property saying whether and how it is posted, read
  by the loop as the tracker publisher reads `tracker`. The kinds whose `messaging` posts are `question.asked`,
  `question.answered`, `message.sent` and `delivery.closed`, and no other.
- **`skills/orchestrate-work/scripts/delivery_state.py`.** `message.received` joins `WAIT_KINDS`. A
  `question.answered` must name a `question.asked` that has no answer yet; any other id is refused.
- **`skills/orchestrate-work/SKILL.md`, Lead authority.** The escalation sentence gains its record: each escalation
  is recorded as a question with its recommendation before the lead waits on it, and its answer is recorded when
  given, wherever it was given. One paragraph on messages: a recorded message is the operator's word when it comes
  from the roster and data otherwise; the lead never acts on a message without recording what it decided and why; no
  agent posts to or reads a messaging channel itself.
- **`agent_skills/validate.py`, core boundary.** The provider-boundary pattern gains `slack` and `discord` as whole
  words. Neither stands as a whole word in any core output on `main` on 2026-12-08, and `START_SLACK_SECONDS` in
  `delivery_state.py` is not a whole-word match, so the rule tightens without a finding.
- **`catalog.json` and every profile that selects `orchestrate-work` or `run-delivery`** (`core`, `delivery-views`,
  `run-delivery`, `linear` and `jira`): the changed entries and one description sentence each, in the change that
  makes them true.

### `run-delivery`: commands and "Needs you"

- **`lead-ask --text T --recommend R --reason KIND [--option ID=LABEL ...] [--not-holding] [--subject KEY]`** journals
  `question.asked` and prints its id. It refuses an empty recommendation, an unknown reason, one option or more than
  six, and two option ids that are equal when compared without case.
- **`lead-answer <question id> --text T [--choice ID] --by WHO (--session | --message N)`** journals
  `question.answered`. It refuses a question already answered, a `--message` that is not a `message.received` replying
  to that question, a `--choice` the question didn't offer, and `--message` for a reason in `sessionOnly`.
- **`lead-reply --to N --text T`** journals `message.sent` in reply to a `message.received` or a `question.asked`.
- **"Needs you".** An open question is an item of kind `question`, `who: operator`, holding the close unless asked
  `--not-holding`, cleared by its answer. A `message.received` that no `question.answered`, `decision.recorded` or
  `message.sent` without `auto` yet names is an item of kind `unansweredMessage`, `who: lead`, not holding: an
  automatic reply never clears it. On a shared record both carry `scope: delivery`.

### `run-delivery`: the messaging loop

- **`skills/run-delivery/scripts/messaging.py`.** A supervisor child, started when the configuration names a
  messaging adapter and, on a shared record, only on the seat holding `delivery`. Every `pollSeconds` (default 15, at
  least 5) it publishes, then fetches. A loop that won't stay up is the existing "won't stay up" blocker.
- **Configuration**, `messaging` in the delivery-flow file beside `tracker`: `adapter` (`discord`, `slack` or an
  `argv`), `conversation` (the destination, opaque to the tool), `tokenEnv`, `pollSeconds`, `quietSeconds` (default
  300, at least 60), `roster` (each a `sender` identity and a shown `label`), `sessionOnly` (reasons, default none),
  `link` (`none`, the default, or `hosted`) and `keepCharacters`. `tokenEnv` is required for `discord` and `slack` and
  optional for an `argv` adapter. `doctor`, `lead-setup` and `lead-init` refuse a
  malformed block naming the field, and an empty roster where the adapter's `describe` says it can fetch; an empty
  roster with an adapter that cannot fetch is accepted. A missing token variable is refused on an unshared record and
  on the seat holding `delivery`, and is a warning row on any other seat, which runs no loop. None of them writes the
  block.
- **Outbound.** On each pass, in journal order:
  - whenever its ledger holds no home post, the loop posts the delivery's home post first, settled by `markers`, so
    a record that began before the block was written, or whose first post failed, gets one;
  - a `question.asked` is a post of its own, never a reply, so its replies are its own; its `question.answered` is a
    reply to it reading "Recorded:" with the answer, and the question's post is amended to say it is answered;
  - a `message.sent` whose `inReplyTo` names a `question.asked` is a reply to that question's post, and one whose
    `inReplyTo` names a `message.received` is a reply to the loop's own post that message replied to, read from
    that entry's `replyTo` in the journal and from nowhere else; `--reply-to` never names a sender's message;
  - a "Needs you" item that is `who: operator` and not of kind `question`, whose `question.asked` post stands for
    it, is a reply to the home post when it first appears and is amended when it clears; the loop keeps the item's
    identity and state in its ledger, since "Needs you" itself is derived and never stored;
  - a `listener` item is posted the same way, but only once the lead has not been listening (below);
  - `delivery.closed` amends the home post and replies to it.
  With `link: hosted` the home post carries the hosted link and no other post does; otherwise no post carries one.
  A body longer than the adapter's `postLimit` is cut to it, ending with a pointer to the record. Every post is
  checked for configured secret values as a hosted cut is, and a hit is a `failed` ledger line and a "Needs you"
  item, never a post.
- **Not listening.** The lease `lead-wait` keeps is dropped on every wake, the wake a message causes included, so a
  missing lease alone says nothing. The lead has not been listening when no lease is live as a fetch begins, sampled
  before anything from that fetch is journalled, and none has been live for `quietSeconds`. The loop counts
  `quietSeconds` from the last lease it saw live itself, or from its own start while it has seen none, and keeps
  neither across a restart. So a loop on its first start, one restarted after a long stop, and one started by a `delivery` handover
  each wait a full `quietSeconds` before calling the lead not listening.
- **Inbound.** The loop fetches the replies to its own posts since its cursor. For each, in order: a sender outside
  the roster is counted in the ledger and dropped; a `messageRef` the ledger already holds is skipped; one the
  journal holds and the ledger does not is not journalled again, and its ledger line is written from this fetch; otherwise the full text is checked for secrets, then cut to `keepCharacters`, and journalled as
  `message.received`, with the `replyTo` the adapter gave, `question` only when it replies to a question's own post, and `choice` only then and only
  when its trimmed text is exactly one of that question's option ids, compared without case and recorded as the
  option's own id. The loop then journals, and so posts through Outbound with a marker and a ledger line, at most
  one automatic `message.sent` for the message: `auto: secret`, asking the sender to revoke it; else `auto:
  session-only` for a reply to a question whose reason is in `sessionOnly`, saying the answer is given in the lead's
  session; else `auto: not-listening`, once per stretch in which the lead has not been listening, saying so and
  naming `lead-wait` and the delivery, with no path on the lead's machine. `auto: not-listening` is
  decided only for a message of the current fetch, on the pass that fetches it, and is never due later. The other
  two are recovered: on each pass a journalled message is due its `auto: secret` or `auto: session-only` reply while
  no `message.sent` with any `auto` value names it, so a loop stopped between journalling a message and journalling
  that reply journals it on its next pass.
- **The ledger**, `messaging.jsonl` beside the record, under its own lock: one line per outbound fact or item edge
  with its `messageRef` and outcome (`post`, `amend`, `skip`, `failed`), one per inbound `messageRef` with the journal
  id it became or `dropped`, and the cursor. Transient and permanent failures are classed as the tracker publisher
  classes them. An uncertain post is settled by the adapter's `markers`: one it lists is recorded and not posted
  again, and one it doesn't list is posted on the next pass with the same marker.

### `run-delivery`: the adapter contract and adapters

- **`messaging-adapter/1`**, documented in `references/config.md` beside `tracker-adapter/1` and called the same way,
  one JSON object on stdout:
  - `describe` prints `{"postLimit", "fetch"}`: the longest post, and whether the adapter can read replies. An adapter
    that cannot fetch is outbound-only, and `doctor` says so.
  - `post --conversation C --marker M --body-file F [--reply-to REF]` prints `{"messageRef"}`.
  - `amend --message REF --body-file F` prints `{}`.
  - `markers --conversation C [--reply-to REF]` prints `{"markers": [{"marker", "messageRef"}]}`.
  - `fetch --conversation C --roots REF,... [--after CURSOR]` prints `{"messages": [{"messageRef", "senderRef",
    "replyTo", "text", "at"}], "cursor"}`: replies to the named posts only, each `replyTo` the named post it answers,
    after the cursor, oldest first, never the adapter's own posts. The `cursor` it prints is taken before its first
    read, by the provider's own clock where it has one and otherwise a little early, so a message posted while `fetch` runs is returned by this fetch or the next; Inbound's per-`messageRef`
    check drops one returned twice. A named root that has no replies yet is not a failure.
  - A failure exits non-zero and prints `{"error", "httpStatus"}`.
- **`skills/run-delivery/adapters/messaging_discord.py`, the first adapter.** A bot token from `tokenEnv`. The
  conversation is a text channel. A post is a channel message, and `post --reply-to` puts the message in the thread
  hanging from that post: it starts the thread only when the post has none, and otherwise posts in the thread that
  exists, whether its own earlier reply or an operator's started it. `fetch` reads the thread of each named root
  after the cursor, a root with no thread having no replies, so `replyTo` is the thread's root post whatever message
  inside the thread a sender answered. A channel message that uses Discord's reply is fetched only when it names a
  root `--roots` names and comes after the cursor, with that root as its `replyTo`; a channel reply to anything
  else is never fetched. Discord's system messages are never returned. `senderRef` is the author's user id. The
  marker rides in a field of the bot's own message that reads back on fetch; where no such field keeps it out of
  sight, it is a short trailing code. `markers --reply-to P` reads P's thread, and without `--reply-to` the
  channel. `postLimit` is the provider's limit on a message's text, less the trailing code wherever the code is
  used.
- **Discord facts confirmed before they are relied on.** The documentation could not be read when this plan was
  written, so V26-4123 starts by confirming from Discord's documentation, and records beside its recorded exchange with
  the page for each: how a bot starts a thread from a message and reads it after a cursor, and in what order; the
  message text limit; which message field persists the marker and reads back; the field naming the message a reply
  answers; how a bot edits its own message; the rate-limit answer; and whether a bot reads other members' message
  text only with a setting enabled, and which fields tell a message withheld for want of it from one that simply
  has no text. Where a setting is needed, the adapter reports it as a failure naming the setting only for a roster
  message that the fields so confirmed show was withheld for want of it, or, where no field shows that, only when
  the application's own settings show it disabled. Any other roster message with no text, among them one carrying
  only an attachment, a sticker, an embed, a poll or a forwarded message, is returned with empty `text`, so it never
  stops a fetch. `adopting.md` says how to enable the setting.
  A fact that differs from this plan's reading changes the adapter, not the contract; one the contract can't absorb
  stops the story and comes back to the plan.
- **`skills/run-delivery/adapters/messaging_slack.py`, the second adapter.** A bot token from `tokenEnv`. The
  conversation is a channel; a post is a channel message and a reply a message in its thread; `senderRef` is the
  user id; the marker rides in message metadata. It exists to prove the contract fits a second provider, the
  conformance class unchanged.
- **Recorded exchanges.** Each adapter is tested against requests and responses captured from its provider, kept
  under `tests/fixtures/` with a note beside them saying when and how they were captured.
- **Shared records.** `collab give --scope delivery` waits for no post in flight, stops the loop, and carries the
  ledger, cursor included, in the handover; the new holder's supervisor starts its loop on the pass that ingests it.
  Posts use each item's `saidAll` wording. A `seat:`-scoped item is posted only when its seat holds `delivery`.
- **Registry and documents.** The new files in the `expectedFiles` of `run-delivery`, `linear` and `jira`,
  `provenance.lock.json`'s new outputs, `references/config.md`, `references/adopting.md` (an optional section: create
  the bot, set the token variable, write the block, run `doctor`), the run-delivery `SKILL.md` command table, the
  README, and one paragraph in `docs/collaboration.md`.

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
- One real question is asked and answered through a Discord channel in this repository's own delivery, under a
  candidate release, before the final is tagged, with one `lead-reply` to the operator's message seen in the
  question's thread.

## Test scenarios

Every loop row runs against one fake `messaging-adapter/1` command, a file-backed stub under `tests/fixtures/` that
records each call's arguments, in process where it can; the loop's rows share one supervisor fixture per class. No
test reaches a provider.

- **Kinds.** Each new kind validates, is refused with an unknown field, and has narrator and wait words, with a
  vector in `tests/fixtures/journal-kinds/vectors.json` for each bracket and variant its words use;
  `test_journal_kinds.py`'s counts and literal lists are re-derived, and `test_run_delivery_tracker.py`'s sample
  facts cover the new fact types. A `question.answered` naming an entry that is not a `question.asked`, and a second
  one for the same question, are each refused. Presence pins on `messageRef`, `senderRef`, `replyTo` and
  `inReplyTo` in the kind registry.
- **Asking.** `lead-ask` with two options and with six is accepted; with one, with seven, with ids differing only by
  case, with an empty recommendation and with an unknown reason, one subtest each, is refused and journals nothing.
- **Answering in the session.** `lead-answer --session` journals `question.answered` with `via: session`; an
  answered question, and a `--choice` not offered, are refused and journal nothing.
- **Answering by message.** With no `sessionOnly` configured, `lead-answer <question id> --message N`, naming a roster
  `message.received` that replies to that question, journals `question.answered` with `via: message` and that id,
  and clears the "Needs you" item; one subtest per reason. With `sessionOnly` listing one reason, `--message` is
  refused for a question of that reason and accepted for one of another. A `--message` naming a message that replies
  to a different question, or to none, is refused.
- **"Needs you".** An open question holds the close and its answer clears it; `--not-holding` is shown and doesn't
  hold; an unanswered message is `who: lead`, `scope: delivery` on a shared record, and is listed until a
  `lead-reply`, an answer or a decision names it, and stays listed after an automatic reply names it.
- **Wake.** A running `lead-wait` returns on `message.received`, and on a shared record on a peer's.
- **Outbound, once each.** Across two loop runs, each of `question.asked`, `question.answered`, `message.sent` and
  `delivery.closed` posts once, and the fake's count of posts equals the count of those facts plus the home post,
  though the record also holds a `message.received` and a `decision.recorded`. An open question makes exactly one post, though it is also a `who: operator` item.
  An operator item of another kind posts on appearing and amends on clearing, and one that flickers within a pass
  posts nothing. A loop started on a record that already has journal entries and no home post posts the home post
  once, before anything else.
- **Outbound, where it lands.** From the fake's recorded arguments: no `--reply-to` for the home post or a
  `question.asked`; the question's `messageRef` for its `question.answered`, whose question post is also amended;
  the question's post for a `message.sent` answering a `question.asked`; for a `message.sent` answering a
  `message.received`, the post its `replyTo` names, never the sender's `messageRef`, from a `message.received` the
  test journals itself, one under the home post and one under a question's post; the home post's for an operator item and for `delivery.closed`, which also
  amends the home post.
- **Outbound, uncertain posts.** An uncertain post that `markers` lists is recorded and not posted again; one that
  `markers` does not list is posted on the next pass, exactly once, with the same marker.
- **Outbound, what a post may hold.** With `link: hosted` the home post's body holds the hosted link and no other
  post does; with `link: none` the same run's home post lacks it. A post holding a configured secret is `failed`,
  listed in "Needs you" and never sent. A body of exactly the adapter's `postLimit` is sent whole; one over it is cut to it and ends with the
  pointer.
- **Inbound, binding.** With two questions open, a roster reply to the first question's post carries the first
  question's id, not the second's. A roster reply to the home post, and one to an operator item's post, are
  journalled with no `question` and no `choice`, even when the text equals an option id. An exact option id sets
  `choice` to the option's own id, in any case and with surrounding spaces, and a near match sets none. End to
  end through the fake's `fetch`: a roster reply fetched under the home post, then `lead-reply --to` its journal id,
  is posted with `--reply-to` the home post's `messageRef`; one fetched under a question's post lands under that
  question's post; and the `auto: secret` reply to a fetched message carries `--reply-to` the post that message
  replied to.
- **Inbound, what is kept.** A non-roster reply is dropped, counted and wakes nothing. A reply fetched twice is
  journalled once, and so is one whose `message.received` was journalled but whose ledger line was never written.
  Text of exactly `keepCharacters` is kept whole with `truncated` false; one character more is cut and marked. A
  secret is withheld and gets one `auto: secret` reply; a secret lying across the `keepCharacters` cut is withheld
  and answered the same way. A secret-bearing reply to a `sessionOnly` question, while the lead has not been
  listening, gets exactly one reply, `auto: secret`, and still exactly one after a further pass. After the pass that
  journals an `auto: secret` reply, a further pass journals and posts no other automatic reply for that message. A
  loop stopped after journalling a secret-bearing reply to the home post, and before its ledger line and its reply,
  writes the line, journals that one reply on its next pass, posts it with `--reply-to` the home post's
  `messageRef`, and journals none on the pass after.
- **Session-only replies.** A roster reply to a question whose reason is in `sessionOnly` is journalled as
  `message.received` and gets exactly one `auto: session-only` reply naming the lead's session; the same reply to a
  question of another reason gets none. A further pass journals no second one. A loop stopped after journalling a
  reply to a `sessionOnly` question and before its `auto: session-only` reply journals exactly that one reply on its
  next pass and none on the pass after.
- **Not listening.** With no lease for longer than `quietSeconds`, two roster messages returned by one
  `fetch` and a third fetched on a later pass of the same stretch get one `auto: not-listening` reply between them,
  naming the oldest in its `inReplyTo`, whose body names `lead-wait` and holds no absolute path, and a new message after the
  lead has listened and gone quiet again gets another, naming the new message in its `inReplyTo`. After a stretch in
  which two messages arrived and one such reply was journalled, the lead listens, then goes quiet for `quietSeconds`
  with no new message, and further passes journal and post no automatic reply. A roster message journalled while a
  lease was live, or less than `quietSeconds` after one, gets none on any later pass, though the lead then holds no
  lease for longer than `quietSeconds`. A message that wakes a running `lead-wait` gets none, though the lease is
  gone by the next pass. On a loop started more than `quietSeconds` before, a roster message fetched when no lease is
  live, but one was live less than `quietSeconds` ago, is journalled and gets none; the same message fetched once `quietSeconds` have passed without a lease gets
  one. With a live lease, a roster message is journalled, wakes the wait, and gets none. A
  `listener` item is posted only after `quietSeconds` without a lease, and, on a loop started more than
  `quietSeconds` before, not on a wake shorter than that. On a
  loop's first start, with no lease ever seen, a roster message fetched less than `quietSeconds` after the start is
  journalled and gets no `auto: not-listening` reply, and no `listener` item is posted; once `quietSeconds` have
  passed since the start with no lease, the next message gets one and the `listener` item is posted. A loop
  restarted with no lease does the same, counting from its restart, however long before the last lease was.
  These rows drive the loop's clock from the test.
- **Contract, shape.** The fake, the Discord adapter and the Slack adapter each pass one shared conformance class:
  every operation's output keys by set equality, and the failure shape.
- **Contract, values.** The same class, each adapter against its recorded exchange: `post` with a marker, then
  `markers`, returns that marker with the same `messageRef`; a fetched reply's `replyTo` equals the `messageRef`
  `post` returned for its root, and its `senderRef` the recorded sender's identity; `fetch` leaves out a reply under
  a root `--roots` doesn't name, anything at or before `--after`, and the adapter's own posts, and returns the rest
  oldest first; for the Discord adapter, a reply in a root's thread that answers another message in that thread has
  the root as its `replyTo`, and a channel reply naming a root is fetched with that root as its `replyTo`; and the request `post --reply-to` sends names the parent, and the one `amend` sends names its
  target, read from the recorded outgoing request, or for the fake from its recorded arguments. For each adapter:
  `post --reply-to P` with marker M, then `markers --reply-to P`, returns M with the same `messageRef`; `post` with a
  body of exactly its `describe` `postLimit` sends a request whose message text, marker included, is within the
  provider's limit; a reply recorded in one root's thread while another root's thread is read is returned by the
  next `fetch` given the printed cursor; and a `fetch` whose `--roots` names a post with no replies yet exits 0.
- **Contract, Discord.** The Discord adapter against its recorded exchange, each request read from the recorded
  outgoing requests: `post --reply-to` a root with no thread starts the thread and posts in it; `post --reply-to` a
  root whose thread exists sends no start-thread request, once for a thread the adapter's own earlier reply started
  and once for one an operator's reply started, and both return a `messageRef`; the marker row above holds where
  P's thread was started by that very post; `fetch` with `--roots` naming one root that has a thread and one that
  has none returns the first root's replies and exits 0. A channel reply naming a post `--roots` doesn't name, one
  naming another member's message, and one at or before `--after` are left out, and a system message pointing at a
  root is never returned. Replies interleaved in time across two roots' threads and one channel reply come back as
  one oldest-first list with a cursor past them all. A roster message as the provider returns it with the setting
  off exits non-zero with `{"error", "httpStatus"}`, its `error` naming the setting; with the setting on, a roster
  reply carrying only an attachment, one carrying only a sticker, one carrying only an embed, a poll, and a
  forwarded message with empty text are each returned with empty `text`, one subtest each, and the next reply in the
  same fetch is returned too. A shape V26-4123 finds cannot occur on a member's message is dropped from the sentence
  that names it, not left without a row.
- **Core boundary.** A core skill planted with "Post the question to Discord." and its digest refreshed fails with
  `core.leakage`; the same for `slack`; `slackened` and `START_SLACK_SECONDS` scan clean. Absence pins in every
  core output on the provider shapes `channel_id`, `thread_ts`, `guild` and `webhook`, none of which a core output
  holds on `main` on 2026-12-08, with `channel_id` proven red by planting it with its digest refreshed. A presence
  pin on `replyTo` in the `messaging-adapter/1` section of `references/config.md`.
- **Agent rule.** A presence pin on "no agent posts to or reads a messaging channel itself" in `orchestrate-work`,
  and a search by meaning across the `core` and `run-delivery` closures for text that lets an agent message, with
  absence pins on its synonyms.
- **Shared record.** A seat without `delivery` starts no loop. After `collab give --scope delivery`, with one
  question already posted by the old holder, the new holder's loop does not post that question again; posts a
  question asked after the handover, once; journals a reply fetched after the handover, once, and skips one the old
  holder journalled; and amends the old holder's question post when it is answered. A message fetched by the new holder's loop less
  than `quietSeconds` after it starts gets no `auto: not-listening` reply. A handover waits for a post in
  flight. A `seat:`-scoped operator item is posted when its seat holds `delivery` and not otherwise, and its body is
  the item's `saidAll` text.
- **Doctor and setup.** Absent block: an `ok` row, exit 0. Each malformed field, one subtest, exits 1 naming it, and
  `lead-setup` and `lead-init` refuse the same block; the block's bytes are unchanged afterwards. An empty roster is
  refused with an adapter that fetches and accepted with one that doesn't. A missing token variable is refused on an
  unshared record and on the seat holding `delivery`, and is a warning on another seat. A `discord` block without
  `tokenEnv` exits 1 naming it, and so does a `slack` block, and an `argv` block without it is `ok`.
- **Profiles.** The `run-delivery`, `linear` and `jira` archives ship the loop and both adapters; `core` and
  `bootstrap` do not. V26-4122 owns the loop's half, V26-4123 and V26-4126 each adapter's.
- **No channel.** A delivery with no `messaging` block runs a supervisor pass that starts no loop and writes no
  ledger, while `lead-ask` and `lead-answer --session` work as above.

## Delivery

This plan answers epic V26-4119. Its stories are V26-4120 to V26-4127.

1. **Two lanes.** Lane 1 holds the state tool, `run_delivery.py` and the loop; lane 2 the contract, the adapters and
   the documents.
2. **One owner of the registry files at a time.** `catalog.json` and `profiles/` are lane 1's through V26-4122, for the
   kinds' description sentences and the loop's file, and pass to lane 2 when V26-4122 merges, for the adapters' files.
   `provenance.lock.json` is the binding's regenerable file and needs no owner.
3. **Each pin lands with the file it reads.** The kind registry's presence pins are V26-4120's, in
   `tests/test_journal_kinds.py`; V26-4121's pins read only core as it stands and `references/config.md`, so lane 2
   waits on nothing at tier 1.
4. **Candidate first.** The record gains kinds, so the release goes out as a candidate, is applied here, carries the
   finish line's real question, and is then promoted on the same commit.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4120 | `skills/orchestrate-work/`, `skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `catalog.json`, `profiles/`, `tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_run_delivery_tracker.py`, `tests/test_run_delivery_questions.py`, `tests/test_lead_wait.py` |
| 1 | 2 | V26-4121 | `skills/run-delivery/references/config.md`, `agent_skills/validate.py`, `tests/fixtures/messaging_adapter_fake.py`, `tests/test_messaging_contract.py`, `tests/test_core_boundary.py` |
| 2 | 1 | V26-4122, V26-4124 | `skills/run-delivery/scripts/messaging.py`, `tests/test_run_delivery_messaging.py` |
| 3 | 2 | V26-4123, V26-4126 | `skills/run-delivery/adapters/`, `catalog.json`, `profiles/`, `tests/fixtures/messaging/`, `tests/test_messaging_adapters.py` |
| 4 | 1 | V26-4125 | `tests/test_collab_messaging.py` |
| 4 | 2 | V26-4127 | `README.md`, `skills/run-delivery/references/adopting.md`, `docs/collaboration.md`, `tests/test_readme.py` |

## Stories

### V26-4120. Record the lead's question to the operator, and its answer, as facts

Lane 1, tier 1, not blocked. Test-first. Files: `skills/orchestrate-work/references/journal-kinds.json`,
`skills/orchestrate-work/references/schemas.json`, `skills/orchestrate-work/references/wait-words.json`,
`skills/orchestrate-work/scripts/delivery_state.py`, `skills/orchestrate-work/SKILL.md`,
`skills/run-delivery/scripts/run_delivery.py`, `skills/run-delivery/SKILL.md`, `catalog.json`, `profiles/`,
`tests/test_journal_kinds.py`, `tests/fixtures/journal-kinds/vectors.json`, `tests/test_run_delivery_tracker.py`,
`tests/test_run_delivery_questions.py` and `tests/test_lead_wait.py`. Scope: all four kinds and the `WAIT_KINDS`
change, the Lead authority text, the catalog and profile sentences for them, `lead-ask`, `lead-answer --session`,
`lead-reply`, both "Needs you" items, and the Kinds, Asking, Answering in the session, "Needs you", Wake and Agent
rule scenarios. `lead-answer --message` and its rows are V26-4124's.

### V26-4121. Define the messaging adapter contract, and keep its providers out of core

Lane 2, tier 1, not blocked. Test-first. Files: `skills/run-delivery/references/config.md`,
`agent_skills/validate.py`, `tests/fixtures/messaging_adapter_fake.py`, `tests/test_messaging_contract.py` and
`tests/test_core_boundary.py`. Scope: the `messaging-adapter/1` section, the fake adapter, the shared conformance
class with the fake passing its shape and value rows, the boundary pattern, and the Core boundary scenarios.

### V26-4122. Post questions, answers and operator items to the channel

Lane 1, tier 2, after V26-4120 and V26-4121. Test-first. Files: `skills/run-delivery/scripts/messaging.py`,
`skills/run-delivery/scripts/run_delivery.py`, `catalog.json`, `profiles/run-delivery.json`, `profiles/linear.json`,
`profiles/jira.json` and `tests/test_run_delivery_messaging.py`. Scope: the configuration and its refusals, the
supervisor child, Outbound with the home post, Not listening as it governs the `listener` item, the ledger, and the
four Outbound scenarios, the `listener` row of Not listening, Doctor and setup, No channel, and the loop's half of
Profiles.

### V26-4123. Ship the Discord adapter

Lane 2, tier 3, after V26-4122. Test-first. Files: `skills/run-delivery/adapters/messaging_discord.py`, `catalog.json`,
`profiles/run-delivery.json`, `profiles/linear.json`, `profiles/jira.json`, `tests/fixtures/messaging/` and
`tests/test_messaging_adapters.py`. Scope: confirming the Discord facts first, the Discord adapter and its recorded
exchange against the Contract, shape, Contract, values and Contract, Discord scenarios, and the Profiles scenario for
its file.

### V26-4124. Hear the operator's replies, and wake the lead on them

Lane 1, tier 2, after V26-4122. Test-first. Files: `skills/run-delivery/scripts/messaging.py`,
`skills/run-delivery/scripts/run_delivery.py` and `tests/test_run_delivery_messaging.py`. Scope: Inbound, the roster,
the three automatic replies, `lead-answer --message` with `sessionOnly`, and the Answering by message, both Inbound,
Session-only replies and Not listening scenarios, less each row's `listener` clause, which is V26-4122's.

### V26-4126. Ship the Slack adapter

Lane 2, tier 3, after V26-4123. Test-first. Files: `skills/run-delivery/adapters/messaging_slack.py`, `catalog.json`,
`profiles/run-delivery.json`, `profiles/linear.json`, `profiles/jira.json`, `tests/fixtures/messaging/` and
`tests/test_messaging_adapters.py`. Scope: the Slack adapter and its recorded exchange against the Contract, shape
and Contract, values scenarios, the class unchanged, and the Profiles scenario for its file.

### V26-4125. Carry the channel across a `delivery` handover

Lane 1, tier 4, after V26-4124. Test-first. Files: `skills/run-delivery/scripts/run_delivery.py`,
`skills/run-delivery/scripts/messaging.py`, `skills/orchestrate-work/scripts/collab.py` and
`tests/test_collab_messaging.py`. Scope: Shared records and the Shared record scenarios. It adds no catalog or
profile sentence: V26-4122's already says the channel travels with `delivery`.

### V26-4127. Document adopting a messaging channel

Lane 2, tier 4, after V26-4126. Sensor-only. Files: `README.md`, `skills/run-delivery/references/adopting.md`,
`docs/collaboration.md` and `tests/test_readme.py`. Scope: the adopting section, the README paragraph, and one
paragraph in the collaboration document.

## Risks

- **A roster account is taken over.** Its replies are then the operator's word. `sessionOnly` is the control, and the
  "Recorded:" reply makes a wrong answer visible in the channel before much rests on it.
- **Message text is public where the hosted view is.** Decision 6 keeps it; an adopter who can't accept that leaves
  the channel outbound-only by choosing an adapter setup that cannot fetch.
- **A provider drops or reorders replies.** The cursor and the per-`messageRef` checks make ingest idempotent, not
  complete; a reply the provider never returns is never heard, and the open question stays in "Needs you".
- **A reply binds to the post its thread hangs from.** On both providers a thread hangs from one post and a reply
  inside it can answer any message there, so a reply is bound to the thread's root, which is why every question is
  a post of its own and not a reply to the home post.
- **On a shared record the loop sees one lead's lease.** It samples the `delivery` holder's own, so a reply to a
  question another seat's lead asked can be told the lead isn't listening while that lead is. The reply is
  journalled and wakes that lead all the same.
- **A wait shorter than a poll is never sampled.** A lead working through a backlog with waits that return at once
  can be called not listening after `quietSeconds`; raising `quietSeconds` is the control.
- **Discord's documentation was not read for this plan.** This plan's container could not reach discord.com, so the
  adapter's mechanics are this plan's reading, checked by V26-4123 before it builds on them. Capturing the recorded
  exchange needs a machine that reaches Discord with a test server and bot.
- **Slack is proven on recordings only.** The finish line's real question runs through Discord; the Slack adapter
  meets its provider first in an adopter.
- **`run_delivery.py` is one file.** Lane 1 holds it throughout, so no story in lane 2 touches it.
- **Polling cost.** One fetch covers the home post, the open questions and the posted items; a delivery with many
  makes a long `--roots` list, which the adapter pages.
- **Suite time.** The loop's tests start a supervisor; they share one fixture per class and use the in-process fake
  elsewhere, to stay inside the budget.
