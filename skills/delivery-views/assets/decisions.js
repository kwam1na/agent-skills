// This renderer receives the latest authorized projection. It never handles a pairing credential.
"use strict";
window.privateDecision = function ({app, element, paragraph, button, details, say, submit}) {
  let choice = null, last = null, control = false;
  const at = stamp => new Date(stamp).toLocaleString(undefined, {dateStyle: "medium", timeStyle: "short"});
  const via = {session: "original session", dashboard: "paired dashboard", message: "roster message"};
  const next = "The lead will record this answer. Starting or changing work requires a separate action.";
  const stale = view => view.status === "accepted" && !view.restricted && view.receipt.revision !== view.revision;

  function action(id, words, kind, run) {
    const control = button(id, words);
    control.className = kind;
    control.addEventListener("click", () => {
      if (app.contains(control) && !control.disabled) run();
    });
    return control;
  }

  function launchSummary(usage) {
    const section = element("section", "launch-summary");
    section.setAttribute("aria-labelledby", "launch-heading");
    const heading = element("h2", "", "Shared launches");
    heading.id = "launch-heading";
    if (usage.warning) heading.append(element("span", "notice", usage.warning + "% reached"));
    section.append(heading);
    if (usage.hold) section.append(element("p", "notice", usage.hold));
    if (usage.spent !== undefined) {
      const counts = element("dl", "");
      for (const [name, value] of [
        ["Spent", usage.spent + " of " + usage.allowance], ["Unconfirmed", usage.unconfirmed],
        ["Launches left", usage.remaining], ["Slots free", usage.free + " of " + usage.slots]
      ]) {
        const item = element("div", "");
        item.append(element("dt", "", name), element("dd", "", String(value)));
        counts.append(item);
      }
      section.append(counts, paragraph("Session messages · " + usage.messages + ". " + usage.guidance + "."));
    }
    section.append(paragraph(usage.monitor));
    return section;
  }

  function controlCard(view, serial) {
    const applied = view.status === "recorded", receipt = view.receipt;
    const panel = element("section", "decision" + (applied ? " resolved" : ""));
    panel.id = applied ? "receipt" : "decision";
    panel.tabIndex = -1;
    panel.setAttribute("data-key", page.key("control", view.number));
    const option = view.options[0];
    panel.append(element("p", "status", receipt ? receipt.status + " · " + at(receipt.settledAt || receipt.effectAt).replace(/ (AM|PM)$/, "\u00a0$1") : view.current),
      element("h1", "", receipt ? receipt.label : view.text), paragraph(view.title));
    if (view.parties) {
      panel.append(paragraph(view.effect));
      const attention = view.attention || view.members.flatMap(member =>
        (member.questions || []).map(question => ({...question, key: member.key})));
      for (const question of attention) {
        const {reference, key, subject, holding, since} = question;
        const title = [key, subject, holding && "Blocking", reference || question.label,
          since ? at(since) : "Age unknown"].filter(Boolean).join(" · ");
        if (!reference) {
          panel.append(paragraph(title));
          continue;
        }
        const destination = details(reference, title, [
          ({absent: "No notification route.", failed: "Notification failed.", held: "Notification thread unverified.",
            sent: "Posted · Recipient confirmation unknown."})[question.notice] || "Notification unconfirmed.",
          "Question " + question.number + " · Check " + reference + " in the original delivery.",
          view.membershipIncomplete ? null : question.private ? "In the member’s terminal run python3 -I -B .agent-skills/current/skills/run-delivery/scripts/decisions.py --delivery " +
            key + " --question " + question.number : "Return to the member’s lead to answer.",
        ]);
        panel.append(destination);
      }
      if (view.launches) panel.append(launchSummary(view.launches));
      if (Object.keys(view.parties).length) panel.append(element("h2", "", "Waiting on"));
      for (const [name, keys] of Object.entries(view.parties)) {
        const since = view.waitSince?.[name];
        panel.append(paragraph(name + " · " + keys.join(", ") + (since ? " · Since " + at(since) : " · Age unknown")));
      }
      const tasks = view.members.flatMap(member => (member.lead || []).map(task => member.key + " · " + task));
      if (tasks.length) panel.append(element("h2", "", "With the lead"), ...tasks.map(line => paragraph(line)));
      return panel;
    }
    if (view.members) {
      if (view.default) panel.append(paragraph("Saved future intelligence · " + view.default));
      if (receipt?.status === "Accepted") panel.append(element("p", "notice", "Check outstanding results with --recover in the original terminal. Use --retire-held to close unapplied requests."));
    }
    if (receipt) {
      panel.append(paragraph(receipt.reason), paragraph(view.current),
        details("evidence", "Decision details", [receipt.by + " · " + via[receipt.via], "Before · " + receipt.before,
          "Revision · " + receipt.revision]));
      return panel;
    }
    panel.append(paragraph(view.effect));
    if (view.continues.length) panel.append(paragraph("In progress · " + view.continues.join(", ")));
    for (const line of view.waiting) panel.append(paragraph(line));
    if (view.unavailable) panel.append(element("p", "notice", view.unavailable));
    if (applied || !Object.hasOwn(view.controls, option.id)) return panel;
    const actions = element("div", "choices");
    if (choice === option.id) {
      panel.append(paragraph("The lead records this change here. No session starts or stops automatically."));
      actions.append(action("confirm", "Confirm · " + option.label, "primary", () =>
        submit({question: view.number, revision: view.revision, serial, choice, confirmation: view.controls[choice]})),
        action("cancel", "Go back", "quiet", () => {
          choice = null;
          draw(view, "reader", serial);
          document.getElementById("review")?.focus();
        }));
    } else {
      actions.append(action("review", "Review " + ({pause: "pause", resume: "restart of new work"}[option.id] || "change"), "primary", () => {
        choice = option.id;
        draw(view, "reader", serial);
        document.getElementById("confirm")?.focus();
      }));
    }
    panel.append(actions);
    return panel;
  }

  function card(view, serial) {
    if (view.control) return controlCard(view, serial);
    const {receipt, status, number} = view;
    const recorded = status === "recorded";
    const panel = element("section", "decision" + (recorded ? " resolved" : ""));
    panel.id = recorded ? "receipt" : "decision";
    panel.setAttribute("data-key", page.key("question", number));
    panel.tabIndex = -1;
    panel.setAttribute("aria-labelledby", "question-title");
    const restricted = {open: "Private decision", accepted: "Answer pending", recorded: "Answer recorded"};
    const title = element("h1", "", view.restricted ? restricted[status] : view.text);
    title.id = "question-title";
    if (view.restricted) {
      panel.append(title, element("p", "notice", view.unavailable));
      return panel;
    }
    const label = recorded ? "Answer recorded · " + at(receipt.effectAt) :
      stale(view) ? "Earlier answer out of date · " + at(receipt.acceptedAt) :
      receipt ? "Awaiting confirmation · " + at(receipt.acceptedAt) : view.owner + " decision · " + at(view.at);
    panel.append(element("p", "status", label), title);
    if (receipt) {
      const selected = view.options.find(item => item.id === receipt.choice);
      panel.append(element("p", "answer", selected?.label || receipt.answer),
        paragraph("From " + receipt.by + " · " + via[receipt.via]));
      if (recorded) panel.append(paragraph("Recorded by " + receipt.appliedBy + ". No work was started by this answer."));
      else if (!stale(view)) panel.append(paragraph("Accepted by the lead. The record does not yet confirm the answer. Check the original request before continuing."));
      panel.append(details("evidence", "Receipt and evidence", ["Operation · " + receipt.operation,
        "Revision · " + receipt.revision, "Accepted · " + at(receipt.acceptedAt),
        receipt.actor && receipt.actor !== receipt.by ? "Respondent · " + receipt.actor : null,
        receipt.supersedes ? "Replaced pending answer · " + receipt.supersedes : null,
        receipt.via === "message" ? "Original reply · " + receipt.answer : null,
        recorded ? "Recorded · journal entry " + receipt.entry : null]));
      if (recorded) return panel;
    } else {
      panel.append(element("p", "", view.holding ? "This decision holds the delivery open." :
        "The delivery can close while this question is open."));
      if (view.title) panel.append(paragraph("Affected work · " + view.title));
      if (view.continues.length) panel.append(paragraph("Can continue · " + view.continues.join(", ")));
      if (view.recommendation) panel.append(paragraph("The lead recommends · " + view.recommendation));
    }
    if (view.unavailable) {
      panel.append(element("p", "notice", view.unavailable));
      if (!receipt) panel.append(details("options", "Review the choices",
        view.options.map(item => item.id + " · " + item.label)));
      return panel;
    }
    const options = view.options.filter(item => Object.hasOwn(view.controls, item.id));
    const selected = options.find(item => item.id === choice);
    const actions = element("div", "choices");
    if (selected) {
      panel.append(element("h2", "", selected.label), paragraph(next));
      actions.append(action("confirm", "Confirm this answer", "primary", () =>
        submit({question: number, revision: view.revision, serial, choice: selected.id,
          confirmation: view.controls[selected.id]})),
      action("cancel", "Back to choices", "quiet", () => {
        choice = null;
        draw(view, "reader", serial);
        document.getElementById("option-" + selected.id)?.focus();
      }));
    } else {
      if (!receipt) panel.append(paragraph("Choose an answer to review it before sending."));
      for (const item of options) {
        actions.append(action("option-" + item.id, receipt ? "Complete the original answer" : item.label, "quiet", () => {
          choice = item.id;
          draw(view, "reader", serial);
          document.getElementById("confirm")?.focus();
          say(item.label + ". " + next);
        }));
      }
    }
    panel.append(actions);
    return panel;
  }

  function work(view) {
    const section = element("section", "work"), heading = element("div", "heading");
    heading.append(element("h2", "", view.headline));
    const track = element("ol", "track"), recorded = view.status === "recorded";
    if (view.members) {
      for (const item of view.members) {
        const row = element("li", "step" + (["Eligible", "Confirmed"].includes(item.status) ? " active" : ""));
        row.append(element("h3", "", item.key + " · " + item.status));
        if (item.reason) row.append(paragraph(item.reason));
        if (item.report) row.append(paragraph("Report · " + at(item.report)));
        if (!view.membershipIncomplete && item.history && /^http:\/\/127[.]0[.]0[.]1:[0-9]{1,5}\/$/.test(item.history)) {
          const link = element("a", "link", "Open " + item.key + " history");
          link.href = item.history;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.setAttribute("data-key", page.key("history", item.key));
          row.append(link);
        }
        track.append(row);
      }
      section.append(heading, track);
      return section;
    }
    const step = element("li", "step " + (recorded ? "active" : "current"));
    step.append(element("h3", "", view.title || "Delivery decision"));
    if (view.subject) step.append(element("p", "meta", view.control ? view.current : view.subject));
    step.append(action("return", view.control ? (recorded ? "See receipt" : "Review this change") : recorded ? "See the recorded answer" : "Return to this decision", "link", () =>
      document.getElementById(recorded ? "receipt" : "decision")?.focus()));
    track.append(step);
    for (const title of view.continues) {
      const row = element("li", "step active");
      row.append(element("h3", "", title), paragraph("In progress"));
      track.append(row);
    }
    if (view.control) {
      for (const name of view.unaffected || []) {
        const row = element("li", "step");
        row.append(element("h3", "", name), paragraph("Unaffected by this change"));
        track.append(row);
      }
      section.append(heading, track, paragraph("Review and ownership stay with the current team."));
      return section;
    }
    const route = {sent: "Notification posted. Recipient confirmation is unknown.",
      absent: "No notification route is configured.", failed: "The notification failed.",
      held: "The question was posted earlier. The original thread cannot be verified now. Avoid replies there.",
      unconfirmed: "Notification delivery is unconfirmed."};
    const guidance = recorded ? "Return to the lead to discuss the next step." :
      stale(view) ? "Review the current decision in the original terminal." :
      view.status === "accepted" ? "Check the pending answer with the lead before continuing." :
      view.unavailable && view.notice.status === "held" ? "Check the decision in the original terminal." :
      view.unavailable ? view.notice.guidance : "Answer here or talk it over with the lead.";
    section.append(heading, track, paragraph(route[view.notice.status]), paragraph(guidance),
      details("scope", "Decision details", ["Delivery · " + view.source.delivery,
        "Question · " + view.number, "Revision · " + view.revision]));
    return section;
  }

  function draw(view, why, serial) {
    control = !!view.control;
    if (view.status === "recorded" || !Object.hasOwn(view.controls, choice)) choice = null;
    const prior = document.activeElement, inQuestion = prior?.closest("#decision, #receipt");
    const intro = element("div", "intro");
    intro.append(element("p", "eyebrow", view.parties ? view.source.delivery + " · Program" : view.control ? view.source.delivery + " · Work controls" : view.source.delivery + " · " + view.reference + " · Question " + view.number),
      button("refresh", "Refresh"));
    const grid = element("div", "decision-grid"), panel = card(view, serial);
    grid.append(panel);
    if (!view.restricted || view.members) grid.append(work(view));
    page.redraw(() => app.replaceChildren(intro, grid), why);
    if (inQuestion && !panel.contains(document.activeElement)) panel.focus({preventScroll: true});
    if (why === "reader" && page.motion(true)) panel.animate?.([{opacity: .7}, {opacity: 1}], {duration: 350});
    if (last !== view.status || why === "status") {
      say(view.control ? panel.textContent : view.restricted ? panel.textContent : stale(view) ? view.unavailable :
        view.status === "recorded" ? "Answer recorded. " + view.receipt.answer :
        view.status === "accepted" ? "Awaiting confirmation from the lead." :
        why === "status" ? "No answer is recorded yet. Check with the lead." : view.text);
    }
    last = view.status;
  }

  function wait() {
    const panel = document.getElementById("decision");
    panel.querySelectorAll("button").forEach(item => { item.disabled = true; });
    panel.append(paragraph("Checking with the lead…"));
    panel.focus({preventScroll: true});
    say("Checking with the lead.");
  }

  function reason(kind) {
    if (kind === "stale" && control) return "The decision changed. Ask the lead to reopen the latest work controls.";
    if (kind === "stale") return "The decision changed. Ask the lead to reopen the latest question in the original terminal.";
    if (kind === "denied") return "Access ended or was refused. Pair this tab again in the original terminal.";
    return "The lead’s record is unavailable. Check the answer in your conversation before trying again.";
  }
  return {draw, wait, reason, clear() { choice = last = null; }};
};
