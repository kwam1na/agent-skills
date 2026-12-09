# The Discord exchange: documented, then captured

These fixtures were first **derived from Discord's developer documentation on 2026-12-09**, when no bot token was
available. They were then **checked against a live exchange with Discord on 2026-12-09**, before the first real question
was asked through a Discord channel, and the shapes that exchange showed now carry every field Discord sent.

- `discord-capture-2026-12-09.json` is the live exchange. run-delivery's Discord adapter ran each operation against a
  test server's dedicated channel: a post at the top, a reply that started the post's thread, a second reply into the
  same thread, an amendment, both kinds of `markers`, a `fetch` before and after the operator replied `ok` in the thread,
  and an amendment of a message that doesn't exist. Every request it sent and every answer Discord gave is recorded,
  with what the adapter printed. Ids are renumbered in order, and user names and avatars replaced; no token or header
  is recorded.
- `discord-shapes.json` holds every object the fake answers with: users, the application, messages, threads,
  attachments, embeds, sticker items, polls, message snapshots, error bodies and the rate-limit body. Each shape names
  the page it was read from. A shape marked `captured` (the bot user, a member, a message, a thread and the error body)
  holds every field the live exchange showed; the rest were not seen live and hold only documented fields. A shape has
  `$` placeholders that the fake fills.
- `fake_discord.py` is a local HTTP server that answers the documented endpoints with those shapes and records every
  request the adapter sends: method, path, query and JSON body. The recorded requests are what the adapter tests read
  as "the recorded outgoing request". It follows only the behaviour the facts below confirm. Where the documentation is
  silent, it does what the adapter must survive either way, and says so.

## Discord facts, each with its source

All pages are on docs.discord.com, where discord.com/developers/docs redirects. Each was read on 2026-12-09.

1. **Starting a thread from a message, and reading it after a cursor.** `POST /channels/{channel.id}/messages/{message.id}/threads`
   takes a required `name` (1 to 100 characters) and returns a channel. "The id of the created thread will be the same as
   the id of the source message", so a message has at most one thread. A second attempt is error 160004. A message that
   started a thread carries it in its `thread` field, and has the `HAS_THREAD` flag (`1 << 5`), "with the same id as
   the message". A thread is a channel, read with `GET /channels/{channel.id}/messages`. That endpoint takes `before`,
   `after` or `around`, which are mutually exclusive, and `limit` (1 to 100, default 50). It "Returns an array of message
   objects from newest to oldest". It needs `VIEW_CHANNEL` and `READ_MESSAGE_HISTORY`.
   Sources: https://docs.discord.com/developers/resources/channel, https://docs.discord.com/developers/resources/message.
   *Differs from the plan's reading:* Discord lists messages newest first, and says nothing about which page `after`
   returns. So the adapter reads back from the newest page with `before` until it passes the cursor, then returns the
   messages oldest first itself. The contract is unchanged.
2. **The message text limit.** Create Message's `content` is "up to 2000 characters", and no other unit is stated.
   Source: https://docs.discord.com/developers/resources/message.
3. **The field that keeps the marker.** No field the sender sets reads back out of sight. `nonce` "will appear in the
   Message Create event", and the documentation does not say a later fetch returns it. So the marker rides in the
   message's own text as a short trailing line, `-# rd:<marker>`, Discord's small print. `postLimit` is 2,000 less that
   line's room. Source: https://docs.discord.com/developers/resources/message.
4. **The field naming the message a reply answers.** A reply is message type `REPLY` (19), and its `message_reference`
   has `message_id`, `channel_id`, `guild_id` and `type`: `DEFAULT` (0) for a reply, `FORWARD` (1) for a forward. A
   forward carries `message_snapshots`. The documentation does not say whether a reply may name a message in another
   channel. So a reply into a thread is made by posting in the thread, whose id is the root's, and a reference is set
   only for a reply to a message inside the same thread.
   Source: https://docs.discord.com/developers/resources/message.
5. **How a bot edits its own message.** `PATCH /channels/{channel.id}/messages/{message.id}`. "The fields content,
   embeds, flags and components can be edited by the original message author." Editing someone else's message is error
   50005. Sources: https://docs.discord.com/developers/resources/message,
   https://docs.discord.com/developers/topics/opcodes-and-status-codes.
6. **The rate-limit answer.** HTTP 429 with a JSON body of `message`, `retry_after` (a float, "The number of seconds to
   wait before submitting another request"), `global`, and sometimes `code`. The answer also carries the `Retry-After`
   and `X-RateLimit-*` headers. The adapter waits out a `retry_after` of up to five seconds, three times at most, and
   otherwise fails with `httpStatus` 429. Source: https://docs.discord.com/developers/topics/rate-limits.
7. **Reading members' text, and telling withheld from empty.** Message Content is a privileged intent. "An app will
   receive empty values in the content, embeds, attachments, and components fields" without it, and `poll` is omitted.
   The exceptions are the app's own messages, DMs, and messages that mention the app. **No field marks a message whose
   content was withheld.** So the adapter falls back to the plan's second test, the application's own settings:
   `GET /applications/@me` returns the application, and its flags `GATEWAY_MESSAGE_CONTENT` (`1 << 18`) or
   `GATEWAY_MESSAGE_CONTENT_LIMITED` (`1 << 19`) show the intent enabled. A member's message with nothing at all in it
   (no content, attachment, embed, component, poll, sticker or snapshot) makes the adapter read those flags. If neither
   is set, the fetch fails naming the Message Content Intent. Otherwise the message is returned with empty text.
   Sources: https://docs.discord.com/developers/resources/message, https://docs.discord.com/developers/events/gateway,
   https://docs.discord.com/developers/resources/application.
   *Differs from the plan's reading:* the adapter can't see the roster, so it applies this check to any member's
   message, not only a roster member's. That changes nothing in practice: when the intent is off, Discord withholds every
   member's text, roster or not.

## Other facts the adapter relies on

- **Snowflakes.** Bits 63 to 22 hold the milliseconds since the Discord epoch, 1420070400000, and "you can generate a
  snowflake ID for that time" to page by. The cursor is such a snowflake.
  Source: https://docs.discord.com/developers/reference.
- **The cursor's clock.** The documentation names no server clock. The adapter takes the earlier of the HTTP `Date`
  header, which HTTP servers send, and this machine's clock, at the first request of the run, less ten seconds.
- **Errors.** The body is `{"message", "code"}`. Codes used: Unknown Channel 10003, Unknown Message 10008.
  Source: https://docs.discord.com/developers/topics/opcodes-and-status-codes.
- **Base URL, version and User-Agent.** The base is `https://discord.com/api`, and v10 is available. The User-Agent must
  be `DiscordBot ($url, $versionNumber)`. Source: https://docs.discord.com/developers/reference.
- **The bot's own id.** `GET /users/@me` "Returns the user object of the requester's account".
  Source: https://docs.discord.com/developers/resources/user.
- **Mentions.** `allowed_mentions` with `{"parse": []}` suppresses every mention, so no post pings anyone.
  Source: https://docs.discord.com/developers/resources/message.
- **Archived threads.** "The API will helpfully automatically unarchive a thread when sending a message in that
  thread." Source: https://docs.discord.com/developers/resources/channel.

## What the live exchange confirmed

- Every field the adapter reads was present where the documentation put it. Discord sent more than the pages document
  (a message's `components`; a thread's `bitrate`, `user_limit`, `rtc_region`, `flags` and `member`; many user fields),
  and the adapter reads none of them.
- A thread's messages are listed newest first, and the thread begins with Discord's own starter message, type 21, which
  carries a `message_reference` and the `referenced_message` naming the post. Its id is not the thread's. The adapter
  returns no message of that type.
- Once a thread starts, the post carries `thread` and has the `HAS_THREAD` flag (32), so the second reply went into the
  same thread rather than starting another.
- Starting a thread from the post answered 201; the channel then held no system message for it.
- With the Message Content Intent on, the operator's reply was read with its text, `ok`, and its author's user id.
- An unknown message answered 404 with `{"message": "Unknown Message", "code": 10008}`.
- No rate-limit answer was met, so fact 6 rests on the documentation alone.

## Permissions

The live exchange ran with exactly View Channels, Send Messages, Send Messages in Threads, Create Public Threads and Read
Message History, and the Message Content Intent, and every operation it made succeeded. That is the list
`references/adopting.md` gives the operator.
