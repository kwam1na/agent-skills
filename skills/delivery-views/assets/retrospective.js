// One read-only, paired tab. Private history never enters navigation, the shared cache or browser storage.
(function () {
  "use strict";
  const byId = id => document.getElementById(id);
  const app = byId("app"), pair = byId("pair"), gate = byId("gate"), refresh = byId("refresh");
  const speak = message => { byId("spoken").textContent = message; };
  let access, pending, expiry, timer, revision, selected, resumeFocus;
  let serial = 0, visit = 0, epoch = 0, hidden = document.hidden, checking = false, reading = false;

  function el(tag, cls, value) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value != null) node.textContent = value;
    return node;
  }
  function duration(ms) {
    if (ms == null) return "unknown";
    if (ms < 1000) return ms + " ms";
    if (ms < 60000) return ms / 1000 + " s";
    const s = Math.round(ms / 1000);
    return Math.floor(s / 60) + " min" + (s % 60 ? " " + s % 60 + " s" : "");
  }
  const time = at => new Date(at).toISOString().slice(11, 19);
  function metric(list, label, value) {
    const row = el("div");
    row.append(el("dt", "", label), el("dd", "", value));
    list.append(row);
  }
  function fold(name, title, lines) {
    const details = el("details"), body = el("div", "detail");
    for (const text of lines) body.append(el("p", "", text));
    details.append(el("summary", "", title), body);
    return page.fold(details, {key:page.key("history-" + visit, name)});
  }
  function trace(task, timing) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "trace");
    svg.setAttribute("viewBox", "0 0 1000 18");
    svg.setAttribute("preserveAspectRatio", "none");
    function segment(cls, a, b, y, h) {
      const bar = document.createElementNS(svg.namespaceURI, "rect");
      for (const [key, value] of Object.entries({class:cls, x:a, y, width:b-a, height:h, rx:3})) {
        bar.setAttribute(key, value);
      }
      svg.append(bar);
    }
    const locate = stamp => 1000 * (stamp - timing.startedAt) / timing.elapsedMs;
    segment("track", 0, 1000, 6, 6);
    segment("work", ...task.interval.map(locate), 5, 8);
    for (const wait of task.waits) if (wait.interval) segment("pause", ...wait.interval.map(locate), 1, 16);
    return svg;
  }
  function timeline(timing) {
    const panel = el("section");
    panel.append(el("h2", "", "Where the time went"));
    const scale = timing.commonClock && timing.elapsedMs > 0 && timing.startedAt != null;
    const end = timing.startedAt + timing.elapsedMs;
    if (scale) {
      const ruler = el("div", "ruler");
      ruler.append(el("span", "", time(timing.startedAt) + " UTC"), el("span", "", "+" + duration(timing.elapsedMs/2)),
        el("span", "", time(end)));
      panel.append(ruler);
    } else panel.append(el("p", "note", "A shared timeline needs a known interval and matching clocks."));
    for (const task of timing.tasks) {
      const row = el("div", "task"), label = el("div", "measure");
      row.dataset.subject = task.task;
      label.append(el("h3", "", task.title), el("span", "length", duration(task.durationMs)));
      row.append(label);
      if (scale && task.interval && task.interval[0] >= timing.startedAt && task.interval[1] <= end) {
        row.append(trace(task, timing));
      }
      const at = task.interval ? " · " + task.interval.map(time).join("–") + " UTC" : " · Timing unverified";
      row.append(el("p", "mode", task.lane + at));
      for (const wait of task.waits) row.append(el("p", "note", wait.reason +
        (wait.interval ? " · " + wait.interval.map(time).join("–") + " UTC" : " · Duration unknown")));
      panel.append(row);
    }
    const summary = el("dl", "together");
    metric(summary, "To acceptance", duration(timing.elapsedMs));
    metric(summary, "Summed task time", duration(timing.taskMs));
    metric(summary, "Parallel work", duration(timing.parallelMs));
    metric(summary, "Time with a wait", duration(timing.waitMs));
    if (timing.publishedAt != null) metric(summary, "Final publication", time(timing.publishedAt) + " UTC");
    panel.append(summary);
    if (timing.overlapWaitMs > 0) panel.append(el("p", "note", "Waits overlapped for " +
      duration(timing.overlapWaitMs) + ". Each minute counts once."));
    return panel;
  }
  function study(view, words) {
    const report = view.comparison, panel = el("section", "study-wrap"), sheet = el("div", "study");
    panel.append(el("h2", "", "Would a different strategy help?"), sheet);
    sheet.append(el("h3", "", words.title), el("p", "note", words.reason));
    if (report?.inherited) {
      const totals = el("dl");
      for (const [label, arm] of [["Inherited", report.inherited], ["Proposed", report.selected]]) {
        const prices = arm.perAccepted && Object.entries(arm.perAccepted);
        metric(totals, label + " per acceptance", prices?.length === 1 && !report.reasons.includes("currency") ?
          prices[0].join(" ") : "Unknown");
      }
      sheet.append(totals);
    }
    for (const message of view.notes) sheet.append(el("p", "note warning", message));
    if (words.details.length) sheet.append(fold("evidence", "Compare quality and coverage", words.details));
    if (report?.recommendation && view.draft?.preferences.intelligence === report.recommendation) {
      sheet.append(el("p", "saved", "Private draft saved · " + report.recommendation));
      selected = null;
    } else if (report?.recommendation && report.recommendation !== view.defaults.intelligence) {
      const choice = report.recommendation;
      const button = el("button", "primary", "Draft " + choice[0].toUpperCase() + choice.slice(1));
      button.id = "choose";
      button.setAttribute("data-key", page.key("draft", choice));
      button.setAttribute("aria-controls", "save");
      const save = el("div");
      save.id = "save";
      save.append(el("p", "note", "In the original terminal, enter this line and refresh history to see the saved draft."),
        el("code", "", "save " + choice + " " + view.sourceRevision));
      function choose(active) {
        selected = active ? view.sourceRevision : null;
        save.hidden = !active;
        button.setAttribute("aria-expanded", String(active));
      }
      choose(selected === view.sourceRevision);
      button.onclick = () => {
        if (button.isConnected && revision === view.sourceRevision) choose(save.hidden);
      };
      sheet.append(button, save);
    } else selected = null;
    sheet.append(el("p", "note", "Current and future settings stay unchanged."));
    return panel;
  }
  function checkEvidence(checks, lines) {
    if (!checks.length) return el("p", "note", "No check results recorded.");
    const evidence = el("div", "check-evidence"), groups = new Map();
    const problems = [], overBudget = [], waivers = [];
    let failed = 0;
    for (const [index, check] of checks.entries()) {
      const result = check.result;
      const outcome = result.replace(/^lane evidence · /, "");
      const failure = ["failed", "failed · passed on retry", "candidate failed", "pre-existing failure"].includes(outcome);
      if (failure) failed++;
      if (check.waived) waivers.push(lines[index]);
      else if (outcome === "over-budget") overBudget.push(lines[index]);
      else if (failure || outcome === "timed out" || outcome === "unreadable") problems.push(lines[index]);
      else {
        if (!groups.has(result)) groups.set(result, []);
        groups.get(result).push(lines[index]);
      }
    }
    const counts = [checks.length + (checks.length === 1 ? " check record" : " check records")];
    if (failed) counts.push(failed + " failed");
    if (overBudget.length) counts.push(overBudget.length + " over budget");
    if (waivers.length) counts.push(waivers.length + " waived");
    evidence.append(el("h3", "", counts.join(" · ")));
    for (const line of [...problems, ...overBudget, ...waivers]) evidence.append(el("p", "warning", line));
    for (const [result, records] of groups) {
      const label = result.charAt(0).toUpperCase() + result.slice(1);
      const count = records.length + (records.length === 1 ? " record" : " records");
      evidence.append(fold("checks-" + result, label + " · " + count, records));
    }
    return evidence;
  }
  function details(view, words) {
    const more = el("div", "history details"), state = el("section"), measured = el("section");
    const outcomes = el("ul", "outcomes");
    state.append(el("h2", "", "What was confirmed"), outcomes);
    for (const text of words.status) outcomes.append(el("li", text.endsWith("· confirmed") ? "confirmed" : "", text));
    state.append(checkEvidence(view.timeline.checks, words.checks));
    measured.append(el("h2", "", "Work and measured use"));
    for (const text of [...words.activity, ...words.measured]) measured.append(el("p", "", text));
    more.append(state, measured);
    return more;
  }
  function render({view, presentation:words}, why) {
    const timing = view.timeline, intro = el("div"), body = el("div", "history report");
    const restore = document.activeElement?.id === "choose";
    intro.append(el("div", "eyebrow", view.delivery + " · Paired · Read only"),
      el("h1", "", view.headline), el("p", "lead", words.clock));
    for (const item of timing.accepted) intro.append(el("p", "note", item));
    body.append(timeline(timing), study(view, words));
    const choices = el("section", "constraints");
    choices.append(el("h2", "", "Strategy settings"));
    for (const [name, values] of [["Current project", view.defaults], ["Private draft", view.draft?.preferences]]) {
      if (values) choices.append(el("p", "note", name + " · " +
        Object.entries(values).map(([key, value]) => key + " " + value).join(" · ")));
    }
    if (view.draft) choices.append(el("p", "note", "The saved draft is inactive. A policy change needs a separate review."));
    page.redraw(() => {
      app.replaceChildren(intro, body, details(view, words), choices);
      app.hidden = false;
      gate.hidden = true;
      refresh.hidden = false;
    }, why);
    if (resumeFocus && document.activeElement === document.body) {
      const target = [...app.querySelectorAll("[data-key]")].find(node => node.getAttribute("data-key") === resumeFocus);
      (target || app.querySelector("summary") || refresh).focus();
    } else if (restore && !byId("choose")) (app.querySelector("summary") || refresh).focus({preventScroll:true});
    resumeFocus = null;
    const saved = app.querySelector(".saved");
    speak(words.title + ". " + words.reason + (saved ? " " + saved.textContent + ". Active settings are unchanged." : ""));
  }

  function clear(preserveFocus = false) {
    epoch++;
    resumeFocus = preserveFocus && app.contains(document.activeElement) ? document.activeElement.getAttribute("data-key") : null;
    app.replaceChildren();
    app.hidden = refresh.hidden = true;
    app.removeAttribute("aria-busy");
    selected = revision = null;
    reading = checking = false;
    speak("");
  }
  function leave(error) {
    clear();
    pending?.abort();
    pending = access = null;
    clearTimeout(timer);
    byId("code").hidden = true;
    byId("code").textContent = "";
    pair.hidden = pair.disabled = false;
    gate.hidden = hidden;
    byId("gate-title").textContent = "History closed";
    const reason = error === "denied" ? "Access ended or was refused. Pair this tab again." :
      error === "stale" ? "The delivery or installation changed. Reopen history from the original terminal." :
      "History is unavailable. Check the local connection or return to the lead.";
    byId("instruction").textContent = reason;
    speak(reason);
  }
  async function post(path, body, controller = new AbortController()) {
    const timeout = setTimeout(() => controller.abort(), path === "/pair" ? 95000 : 8000);
    try {
      const reply = await fetch(path, {method:"POST", mode:"same-origin", cache:"no-store", credentials:"omit",
        referrer:location.origin + "/", referrerPolicy:"same-origin", redirect:"error", signal:controller.signal,
        headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
      if (reply.redirected || reply.status !== 200) {
        throw new Error(reply.status === 403 ? "denied" : reply.status === 409 ? "stale" : "unavailable");
      }
      if (path !== "/pair") return await reply.json();
      const stream = reply.body.getReader(), decoder = new TextDecoder();
      let buffer = "", challenge = false;
      while (pending === controller) {
        const {value, done} = await stream.read();
        if (done || pending !== controller) throw new Error("unavailable");
        buffer += decoder.decode(value, {stream:true});
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) {
          const data = JSON.parse(line);
          if (challenge) return data;
          if (!/^[0-9A-F]{4}-[0-9A-F]{4}$/.test(data.code)) throw new Error("unavailable");
          challenge = true;
          pair.hidden = true;
          byId("gate-title").textContent = "Confirm this tab";
          byId("instruction").textContent = "Type allow and this code in the original terminal within 90 seconds.";
          byId("code").textContent = data.code;
          byId("code").hidden = false;
        }
      }
    } finally { clearTimeout(timeout); }
  }
  async function validate(version) {
    const requested = performance.now();
    const remaining = await post("/access", access);
    if (epoch !== version || hidden) return null;
    expiry = Math.min(expiry, requested + remaining.ttl * 1000);
    if (!(remaining.ttl > 0) || !(performance.now() < expiry) || !remaining.sourceRevision) throw new Error("denied");
    return remaining.sourceRevision;
  }
  async function read(why, retry = true) {
    if (!access || hidden) return;
    const version = epoch, id = ++serial;
    reading = true;
    app.setAttribute("aria-busy", "true");
    try {
      const result = await post("/read", {...access, serial:id, edit:null});
      if (epoch !== version || serial !== id) return;
      const fresh = await validate(version);
      if (epoch !== version || serial !== id || !fresh) return;
      if (fresh !== result.view.sourceRevision) {
        // An automatic read already hid the old report and kept the focused control's key.
        if (!app.hidden) clear(true);
        if (retry) return read("read", false);
        return leave("unavailable");
      }
      revision = fresh;
      render(result, why);
    } catch (error) {
      if (version === epoch && serial === id) leave(error.message);
    } finally {
      if (version === epoch && serial === id) {
        reading = false;
        app.removeAttribute("aria-busy");
      }
    }
  }
  pair.onclick = async () => {
    if (pending || access || hidden) return;
    visit++;
    const controller = pending = new AbortController();
    pair.disabled = true;
    try {
      const response = await post("/pair", {}, controller);
      if (pending !== controller || hidden) return;
      if (response.status !== "approved") throw new Error(response.status);
      const {grant, proof, scope, ttl} = response;
      if (!grant || !proof || !scope || !(ttl > 0)) throw new Error("denied");
      access = {grant, proof, scope};
      pending = null;
      byId("code").textContent = "";
      byId("code").hidden = true;
      expiry = performance.now() + ttl * 1000;
      timer = setTimeout(() => leave("denied"), ttl * 1000);
      await read("first");
    } catch (error) {
      if (pending === controller) leave(error.message);
    }
  };
  refresh.onclick = () => read("reader");
  byId("theme").onclick = () => {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
  };
  function hide() {
    hidden = true;
    if (pending) leave("denied");
    else clear();
    gate.hidden = true;
  }
  function show() {
    if (!hidden || document.hidden) return;
    hidden = false;
    if (access) read("read");
    else gate.hidden = false;
  }
  window.addEventListener("pagehide", hide);
  window.addEventListener("pageshow", show);
  document.addEventListener("visibilitychange", () => document.hidden ? hide() : show());
  setInterval(async () => {
    if (!access || checking || hidden) return;
    const version = epoch, prior = revision;
    checking = true;
    try {
      const fresh = await validate(version);
      if (epoch === version && fresh && prior && prior === revision && fresh !== prior && !reading) {
        clear(true);
        await read("push");
      }
    } catch (error) { if (version === epoch) leave(error.message); }
    finally { if (version === epoch) checking = false; }
  }, 1500);
}());
