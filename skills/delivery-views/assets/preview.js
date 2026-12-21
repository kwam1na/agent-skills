// A tab owns its proof in memory. No session storage, cookie, URL or shared delivery state carries a proposal.
(function () {
  "use strict";
  const byId = id => document.getElementById(id);
  const app = byId("app"), gate = byId("gate"), pair = byId("pair");
  const options = {
    intelligence: {
      economy: "Use the lowest reasoning level that meets each task’s requirements.",
      balanced: "Match the reasoning level to the role and the risk.",
      quality: "Use the strongest eligible option for each role."
    },
    autonomy: {
      supervised: "Ask before each assignment, as well as the plan and the merge.",
      guided: "Ask about exceptions between approval of the plan and the merge.",
      autonomous: "Proceed only within explicit delegation. Required decisions still apply."
    },
    assurance: {
      standard: "Keep the project’s required checks and reviews.",
      thorough: "Add an independent assessment of the riskiest change.",
      critical: "Also require an adversarial assessment and a person’s decision on the evidence."
    }
  };
  const title = text => text ? text[0].toUpperCase() + text.slice(1) : "Unknown";
  const say = text => { byId("spoken").textContent = text; };
  let access = null, expires = 0, pending = null, epoch = 0, serial = 0, reading = false;
  let draft = null, revision = null, timer = null, checking = false, hidden = false;
  let selected = {}, visit = 0;
  // The private decision service alone loads this companion. All tabs use the same proof and lifecycle.
  const question = window.privateDecision?.({app, element, paragraph, button, details, say, submit});
  let submitting = false;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }
  function paragraph(text) { return element("p", "note", text); }
  function button(id, text) {
    const b = element("button", "link", text);
    b.id = id;
    b.setAttribute("data-key", page.key("action", id));
    return b;
  }
  function details(key, text, lines) {
    const part = element("details"), toggle = element("summary", "", text);
    const list = element("div", "detail");
    for (const line of lines.filter(Boolean)) list.append(element("p", "", line));
    part.append(toggle, list);
    return page.fold(part, {key: page.key("preview-" + visit, key)});
  }
  function comparison(before, now) {
    const p = paragraph("");
    if (before && before !== now) {
      p.classList.add("change");
      p.append(element("del", "", before), " → ");
    }
    p.append(now);
    return p;
  }

  function controls(view, display) {
    const panel = element("section"), top = element("div", "heading");
    panel.setAttribute("aria-label", "Strategy choices");
    top.append(element("h2", "", "How it runs"), button("project", "Use project settings"));
    panel.append(top);
    selected = {};
    for (const [key, choices] of Object.entries(options)) {
      const proposed = new Set(view.stories.map(s => s.proposal?.choices?.[key]?.value).filter(Boolean));
      const choice = view.draft.preferences?.[key] || (proposed.size === 1 ? [...proposed][0] : null);
      if (choice) selected[key] = choice;
      const field = element("fieldset"), pick = element("div", "pick");
      field.append(element("legend", "", title(key)), pick);
      for (const value of Object.keys(choices)) {
        const label = element("label"), input = element("input");
        input.type = "radio";
        input.name = key;
        input.value = value;
        input.checked = choice === value;
        input.setAttribute("data-key", page.key(key, value));
        label.append(input, element("span", "", title(value)));
        pick.append(label);
      }
      const held = choice && [...proposed].some(value => value !== choice);
      const help = display.effects?.[key] || choices[choice] || (proposed.size ? "Current settings vary by task." : "No new assignment confirmed.");
      if (key === "assurance" && display.checks.length) {
        for (const check of display.checks) field.append(paragraph("For this delivery · " + check));
      } else field.append(paragraph(held ? help + " A mandatory requirement overrides this choice." : help));
      panel.append(field);
    }
    const bar = element("div", "actions"), discard = button("discard", "Discard draft");
    discard.disabled = !Object.keys(view.draft).length;
    const status = element("span", "meta", discard.disabled ? "Inherited settings" :
      view.draft.useRepositorySettings ? "Project settings" : "This draft only");
    status.id = "draft-state";
    status.tabIndex = -1;
    status.setAttribute("data-key", page.key("state", "draft"));
    bar.append(status, discard);
    panel.append(bar, paragraph("Other deliveries keep their settings. Close this tab to leave without starting work."));
    return panel;
  }

  function recommendation(proposal) {
    return proposal.execution === "inherited" && proposal.mode === "observe" ? "Recommended · " : "";
  }

  const rejectionReasons = {
    "surface-or-isolation": "unsupported interface or stale session",
    "operator-pin": "a different model is pinned",
    "unavailable-or-refused": "unavailable or refused",
    "capabilities": "missing required capabilities",
    "class-limit": "reasoning level outside the allowed range",
    "unconfirmed-inheritance": "current model settings unconfirmed",
    "effort-control": "effort cannot be set",
    "exact-effort": "effort does not match the requirement",
    "substitution-denied": "a lower reasoning level is not permitted",
    "unsupported-host": "unsupported host"
  };

  function extra(row, words) {
    const proposed = row.proposal;
    const lines = (row.criteria || []).map(criterion => criterion.text || criterion);
    if (words.reviews.length) lines.push("Additional reviews — " + words.reviews.join(", ") + ".");
    for (const check of words.fixed) lines.push("In-app evidence — " + check);
    lines.push(...row.waits);
    if (proposed?.choices) {
      lines.push("Required evidence — " + row.coverage.status);
      for (const check of row.coverage.checks) lines.push(check.name + " · " + check.status);
      lines.push(words.choices || Object.entries(proposed.choices).map(([key, choice]) =>
        title(key) + " — " + title(choice.value) + " (" + choice.source + ")").join(" · "));
      for (const role of proposed.roles) {
        const previous = row.before.roles.find(item => item.role === role.role)?.class;
        const change = previous && previous !== role.class ? title(previous) + " → " : "";
        const heading = (role.class ? recommendation(proposed) : "") + title(role.role);
        lines.push([heading, change + title(role.class || role.status), role.model, role.effort || "effort unknown",
          "minimum " + title(role.floor), role.reason].filter(Boolean).join(" · "));
        const reasons = new Set(role.rejected?.filter(code => code?.trim()));
        if (reasons.size) lines.push("Ineligible options — " +
          [...reasons].map(code => rejectionReasons[code] || code).join(" · "));
      }
      for (const key of row.unverifiedRoles) lines.push(title(key) + " unverified · minimum " + title(row.minimums[key]));
      for (const facts of row.capabilities) lines.push(title(facts.role) + " · " + facts.host + " · " + facts.surface +
        " · " + (facts.capabilities.join(", ") || "capabilities unknown"));
      lines.push("Current permissions — " + (proposed.permissions.join(", ") || "none confirmed"),
        "Capacity — " + (row.capacity?.join(", ") || (row.capacity ? "none available" : "unknown")));
      for (const issue of proposed.issues) lines.push(issue);
      for (const item of row.changes.filter(c => ["permissions", "concurrency"].includes(c.kind))) {
        const label = value => Array.isArray(value) ? value.join(", ") || "none" : value.value ?? "unknown";
        lines.push(title(item.kind) + " — " + label(item.before) + " → " + label(item.after));
      }
    }
    lines.push(row.subject + " · " + (row.lane || "Lane unknown"));
    return details(page.key("story", row.subject), "Why this step", lines);
  }

  function story(row, words) {
    const status = row.readiness.status, proposal = row.proposal;
    const label = {waiting: "Waiting", unknown: "Needs verification", unavailable: "Unavailable",
      blocked: "Blocked", active: "Already in progress", done: "Completed", draft: "Needs clarification"}[status];
    const step = element("li", "step");
    const direct = row.asks.assignment?.includes("assignment");
    const then = row.changes.find(change => change.kind === "assignment")?.before.includes("assignment") ?? direct;
    const mode = ask => ask ? "Needs assignment approval" : "No separate assignment approval";
    const decision = status === "eligible" ? (direct ? "Assignment approved · recheck before starting" : "Eligible for recheck") :
      row.pending.assignment?.includes("assignment") ? mode(true) :
      row.pending.assignment?.includes("strategy") ? "Waiting for strategy approval" : "Waiting for approval";
    const changed = !label && then !== direct;
    const marker = comparison(changed ? mode(then) : null, changed ? mode(direct) : label || decision);
    marker.classList.add("mark");
    step.classList.add(["blocked", "unavailable"].includes(status) ? "held" :
      ["unknown", "waiting", "draft"].includes(status) ? "wait" : label ? "active" : direct ? "ask" : "own");
    step.append(element("h3", "", row.title), marker);
    if (changed && decision !== mode(direct)) step.append(paragraph(decision));
    if (label && then !== direct) step.append(comparison(mode(then), mode(direct) + " once cleared"));
    if (words.reason) step.append(paragraph(words.reason));
    if (words.rules) step.append(paragraph(words.rules));
    if (proposal?.choices) {
      if (proposal.issues.some(issue => issue.startsWith("grant:"))) step.append(paragraph("Assignment authority unverified."));
      const executor = proposal.roles.find(role => role.role === "executor");
      const prior = row.before.roles.find(role => role.role === "executor");
      if (executor?.class) {
        const level = value => title(value) + " reasoning";
        const reasoning = comparison(prior?.class && level(prior.class), level(executor.class));
        reasoning.prepend(recommendation(proposal));
        step.append(reasoning);
      } else {
        step.append(paragraph("Executor " + (executor?.status || "unverified") + " · minimum " + title(row.minimums.executor)));
      }
      if (row.risks?.length) step.append(paragraph(title(row.risks.join(", ")) + " risk requires at least " + title(row.riskFloor) + "."));
      if (row.raiseTo) step.append(paragraph("Requested minimum " + title(row.raiseTo) + " — " + row.raiseReason));
      if (row.unverifiedRoles.includes("reviewer")) step.append(paragraph("Reviewer availability unverified."));
      for (const check of words.checks) step.append(paragraph(check));
    }
    step.append(extra(row, words));
    return step;
  }

  function route(view, display) {
    const panel = element("section"), top = element("div", "heading"), track = element("ol", "track");
    panel.setAttribute("aria-label", "Proposed work");
    top.append(element("h2", "", "Where you step in"), element("span", "meta", "Proposed · " + view.stories.length + " tasks"));
    const first = element("li", "step " + (view.status === "asks" ? "ask" : "wait"));
    first.id = "first-step";
    first.tabIndex = -1;
    first.setAttribute("data-key", page.key("step", "first"));
    first.append(element("h3", "", display.first));
    if (view.status !== "asks") first.append(element("p", "mark", "Next step"));
    if (display.rules) first.append(paragraph(display.rules));
    const outstanding = display.signoffs;
    for (const line of outstanding.slice(0, 2)) first.append(paragraph(line));
    if (outstanding.length > 2) {
      first.append(details("signoffs", (outstanding.length - 2) + " more pending", outstanding.slice(2)));
    }
    track.append(first);
    view.stories.forEach((row, index) => track.append(story(row, display.stories[index])));
    const fixed = element("li", "step fixed");
    fixed.append(element("h3", "", "Review the work before merging"), element("p", "mark", "Fixed rule"));
    fixed.append(paragraph("Independent correctness and adversarial reviews still apply."));
    if (view.gates.length || view.guards.length) fixed.append(paragraph([...new Set([...view.gates, ...view.guards])].join(" · ")));
    track.append(fixed);
    panel.append(top, track);
    return panel;
  }

  function constraints(view, display) {
    const panel = element("section", "constraints");
    const ready = view.stories.filter(r => view.ready.includes(r.subject)).map(r => r.title);
    const cost = view.cost, meter = cost.meter, estimate = cost.estimate;
    const evidence = ["Installation " + view.installation + " · Sign-in " + view.signIn,
      "Host · " + view.source.host, "Additional advice " + view.advice, display.choices,
      "Source revision · " + view.sourceRevision, "Strategy revision · " + view.revision,
      ...view.warnings, ...view.approvals.filter(item => item.state === "done").map(item => "Sign-off recorded — " + item.text),
      ...view.finish.map(item => "Goal — " + (item.label === item.text ? item.text : item.label + " — " + item.text))];
    if (meter.status === "measured") evidence.push("Measured " + meter.value + " " + meter.unit + " · " + meter.coverage + " coverage.");
    else evidence.push("Spending data " + meter.status + ".");
    if (!estimate) evidence.push("Missing estimate details — " + cost.missing.join(", "));
    panel.append(element("h2", "", "Readiness and limits"),
      paragraph(ready.length ? "Ready for a fresh check by the lead — " + ready.join(", ") : "No new assignment is confirmed ready."),
      paragraph(view.lanes.length + (view.lanes.length === 1 ? " planned lane." : " planned lanes.")),
      paragraph(view.concurrencyLimit ? "Concurrency limit — " + view.concurrencyLimit + " assignments." : "Concurrency limit unverified."),
      paragraph(estimate ? "Estimated " + estimate.range.join("–") + " " + estimate.unit + " · " + estimate.source + " · " + estimate.coverage : "Cost unknown."),
      paragraph("Notifications " + view.notifications.status + ". " + view.notifications.guidance),
      details("limits", "Sources, approvals and evidence", evidence));
    return panel;
  }

  function render(result, why) {
    const {view, presentation: display} = result;
    const restore = document.activeElement?.id === "discard" && !Object.keys(view.draft).length;
    const intro = element("div", "intro");
    intro.append(element("p", "eyebrow", "Preview · No work will start"), button("refresh", "Refresh"));
    const atAGlance = element("p", "glance", (view.ready.length ? view.ready.length + " ready for recheck" :
      "No new task confirmed ready") + (view.cost.estimate ? "" : " · Cost unknown"));
    const glance = element("div", "glance-row");
    glance.append(atAGlance, button("next", "See the first decision ↓"));
    const columns = element("div", "columns");
    columns.append(controls(view, display), route(view, display));
    const lede = {supervised: "You approve the plan, each assignment and the merge.",
      guided: "You approve the plan and the merge. The lead brings exceptions back to you.",
      autonomous: "The lead can proceed within your grants. Required checks and decisions stay in place."}[selected.autonomy];
    page.redraw(() => {
      app.replaceChildren(intro, element("h1", "", view.outcome.summary),
        element("p", "lead", lede || "The lead will recheck eligibility before work starts."), glance, columns, constraints(view, display),
        element("footer", "", "Starting work requires a separate request to the lead. This preview cannot start it."));
      app.hidden = false;
      gate.hidden = true;
      byId("identity").textContent = "Paired · Read only";
      if (why === "reader" && page.motion(true)) {
        for (const change of app.querySelectorAll(".change")) {
          change.animate?.([{opacity: .5}, {opacity: 1}], {duration: 350});
        }
      }
    }, why);
    if (restore) byId("draft-state").focus({preventScroll: true});
    if (why !== "push") say(restore ? "Draft discarded." : "Comparison updated. " +
      view.ready.length + " tasks ready for the lead to recheck.");
  }

  // Retire every outstanding draw on discard, sign-out or a change in visibility. Never restore a cached proposal.
  function hide() {
    epoch++;
    submitting = false;
    question?.clear();
    reading = checking = false;
    app.replaceChildren();
    app.hidden = true;
    app.removeAttribute("aria-busy");
    byId("identity").textContent = question ? "Private decision" : "Private preview";
    page.open(byId("conversation"), false);
    byId("request").textContent = "";
    byId("copy").disabled = false;
    byId("code").hidden = true;
    byId("code").textContent = "";
    say("");
  }
  function leave(kind) {
    hide();
    pending?.controller.abort();
    access = pending = revision = null;
    expires = 0;
    clearTimeout(timer);
    selected = {};
    if (kind !== "stale") draft = null;
    const reason = question ? question.reason(kind) : {
      stale: "The source changed. Your draft is stale. Ask the lead for a fresh preview.",
      denied: "Access ended or was refused. Pair this tab again in the original terminal.",
      unavailable: "The private preview is unavailable. Return to the lead to check the connection."
    }[kind];
    gate.hidden = hidden;
    pair.disabled = false;
    pair.hidden = kind === "stale";
    byId("gate-title").textContent = question ? "Decision unavailable" : "Private preview closed";
    byId("instruction").textContent = reason;
    say(reason);
  }
  async function request(path, body, signal) {
    const reply = await fetch(path, {method: "POST", mode: "same-origin", credentials: "omit",
      referrer: location.origin + "/", referrerPolicy: "same-origin", cache: "no-store", redirect: "error", signal,
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    if (reply.redirected || reply.status !== 200) {
      throw new Error(reply.status === 409 ? "stale" : reply.status === 403 ? "denied" : "unavailable");
    }
    return reply;
  }
  async function post(path, body) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const reply = await request(path, body, controller.signal);
      return await reply.json();
    } finally { clearTimeout(timeout); }
  }
  function failure(error, version = epoch, pairing = visit, latest = true) {
    // A denial clears the page immediately. A delayed conflict can still explain why that pairing ended.
    if (pairing !== visit || (error.message !== "stale" && (epoch !== version || !latest))) return;
    leave(["denied", "stale"].includes(error.message) ? error.message : "unavailable");
  }
  async function current(version, expected = revision) {
    if (epoch !== version || !access || hidden) return false;
    if (Date.now() >= expires) {
      leave("denied");
      return false;
    }
    const requested = Date.now(), remaining = await post("/access", access);
    if (epoch !== version) return false;
    if (!remaining.sourceRevision || (expected && remaining.sourceRevision !== expected)) {
      leave("stale");
      return false;
    }
    expires = Math.min(expires, requested + remaining.ttl * 1000);
    if (Date.now() >= expires || !(remaining.ttl > 0)) {
      leave("denied");
      return false;
    }
    return true;
  }
  async function refresh(why) {
    if (!access || hidden || submitting) return;
    const version = epoch, pairing = visit, id = ++serial;
    reading = true;
    updateRequest();
    app.setAttribute("aria-busy", "true");
    try {
      const result = await post("/read", {...access, serial: id, edit: draft});
      if (version !== epoch || id !== serial) return;
      // A valid response may have spent time in transit while the operator revoked this tab.
      if (!await current(version, result.view.sourceRevision) || id !== serial || epoch !== version) return;
      if (revision && revision !== result.view.sourceRevision) return leave("stale");
      revision = result.view.sourceRevision;
      draft = result.view.draft ?? null;
      if (question) {
        app.hidden = false;
        gate.hidden = true;
        byId("identity").textContent = result.view.unavailable ? "Paired · Read only" :
          result.view.control ? "Paired · Private controls" : "Paired · Private decision";
        question.draw(result.view, why, id);
      } else render(result, why);
    } catch (error) {
      failure(error, version, pairing, id === serial);
    } finally {
      if (version === epoch && id === serial) {
        reading = false;
        updateRequest();
        app.removeAttribute("aria-busy");
      }
    }
  }
  async function submit(payload) {
    if (!question || !access || hidden || submitting || reading || payload.serial !== serial) {
      say("Review the latest choices before confirming.");
      return;
    }
    const version = epoch;
    submitting = true;
    question.wait();
    try {
      await post("/answer", {...access, ...payload});
    } catch (error) {
      // A lost response can follow a confirmed write. Never repeat a write or infer the answer here.
      if (version === epoch && error.message === "stale") leave("stale");
    } finally {
      if (version === epoch) {
        submitting = false;
        await refresh("status");
      }
    }
  }
  function showCode() {
    byId("gate-title").textContent = "Confirm this tab";
    byId("instruction").textContent = question ?
      "In the original terminal type allow for read only or answer to record this decision, followed by your code. It expires in 90 seconds. Never approve someone else’s code." :
      "In the original terminal, allow the code below. It expires in 90 seconds. Never use a code from someone else.";
    byId("code").textContent = pending.code;
    byId("code").hidden = false;
    pair.hidden = true;
  }
  pair.addEventListener("click", async () => {
    if (access || pending || hidden || pair.disabled || pair.hidden) return;
    visit++;
    const attempt = {controller: new AbortController()};
    pending = attempt;
    pair.disabled = true;
    const timeout = setTimeout(() => attempt.controller.abort(), 95000);
    try {
      // The public code and the decision arrive on a single response. A new request starts over.
      const reply = await request("/pair", {}, attempt.controller.signal);
      const stream = reply.body.getReader(), decoder = new TextDecoder();
      let buffer = "";
      while (pending === attempt) {
        const {value, done} = await stream.read();
        if (pending !== attempt) return;
        if (done) throw new Error("unavailable");
        buffer += decoder.decode(value, {stream: true});
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) {
          const result = JSON.parse(line);
          if (!attempt.code) {
            if (!/^[0-9A-F]{4}-[0-9A-F]{4}$/.test(result.code)) throw new Error("unavailable");
            attempt.code = result.code;
            if (!hidden) showCode();
            continue;
          }
          if (result.status !== "approved") throw new Error(result.status);
          if (!result.grant || !result.scope || !result.proof || !(result.ttl > 0)) throw new Error("denied");
          access = {grant: result.grant, scope: result.scope, proof: result.proof};
          pending = null;
          expires = Date.now() + result.ttl * 1000;
          timer = setTimeout(() => leave("denied"), result.ttl * 1000);
          await refresh("first");
          return;
        }
      }
    } catch (error) {
      if (pending === attempt) failure(error);
    } finally { clearTimeout(timeout); }
  });
  app.addEventListener("change", event => {
    const item = event.target;
    if (!access || !app.contains(item) || item.type !== "radio" || !item.checked || item.matches(":disabled")) return;
    const prefs = draft?.useRepositorySettings ? selected : draft?.preferences;
    draft = {preferences: {...prefs, [item.name]: item.value}};
    byId("discard").disabled = false;
    refresh("reader");
  });
  app.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button || !access || !app.contains(button) || button.disabled) return;
    if (button.id === "next") return byId("first-step").focus();
    if (button.id === "discard") {
      draft = {};
      byId("draft-state").textContent = "Restoring inherited settings…";
    } else if (button.id === "project") {
      draft = {useRepositorySettings: true};
      // Only the project response can supply the values to retain on the next edit.
      for (const field of app.querySelectorAll("fieldset")) field.disabled = true;
      byId("discard").disabled = false;
      byId("draft-state").textContent = "Loading project settings…";
      say("Loading project settings.");
    } else if (button.id !== "refresh") return;
    refresh("reader");
  });
  byId("theme").addEventListener("click", () => {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
  });
  page.fold({button: byId("back"), region: byId("conversation")}, {key: "preview-back", onSettle: updateRequest});
  function updateRequest() {
    if (question) {
      byId("request").textContent = "Please check the current question and confirm which answer the lead has recorded before taking any action.";
      return;
    }
    byId("copy").disabled = reading;
    if (byId("conversation").hidden || reading) {
      byId("request").textContent = reading && !byId("conversation").hidden ? "Comparing choices…" : "";
      return;
    }
    let request = "Please recheck the plan";
    if (access) {
      const axes = Object.keys(options);
      const overrides = axes.filter(key => draft.preferences?.[key])
        .map(key => title(draft.preferences[key]) + " " + key);
      if (draft.useRepositorySettings) request += " using only the project settings";
      else if (!overrides.length) request += " using inherited settings";
      else {
        request += " with " + new Intl.ListFormat("en-GB").format(overrides);
        if (overrides.length < axes.length) request += ". Inherit all other settings";
      }
    }
    byId("request").textContent = request + ". Tell me what can start. Don’t start work yet.";
  }
  byId("copy").addEventListener("click", async () => {
    if (reading || hidden || byId("conversation").hidden) return;
    updateRequest();
    try {
      await navigator.clipboard.writeText(byId("request").textContent);
      say("Request copied. Paste it in your conversation with the lead.");
    } catch { say("Select the request above and copy it into the conversation."); }
  });

  function suspend() {
    hidden = true;
    hide();
    gate.hidden = true;
  }
  function resume() {
    if (!hidden || document.hidden) return;
    hidden = false;
    if (access) {
      refresh("read");
    } else {
      gate.hidden = false;
      if (pending?.code) showCode();
      else if (!pending) pair.disabled = false;
    }
  }
  window.addEventListener("pagehide", () => {
    if (pending) {
      pending.controller.abort();
      pending = null;
      pair.hidden = false;
      byId("gate-title").textContent = "Pair this tab again";
      byId("instruction").textContent = "The earlier request ended. Confirm a new code in the original terminal.";
    }
    suspend();
  });
  window.addEventListener("pageshow", resume);
  document.addEventListener("visibilitychange", () => document.hidden ? suspend() : resume());
  setInterval(async () => {
    if (!access || checking || hidden) return;
    const version = epoch, pairing = visit;
    checking = true;
    try { await current(version); }
    catch (error) { failure(error, version, pairing); }
    finally { if (epoch === version) checking = false; }
  }, 1500);
  setInterval(() => { if (!reading) refresh("push"); }, 12000);
}());
