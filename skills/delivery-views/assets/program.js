// The program hub: every delivery under a program plan as one network map. Each member is a line in its lane colour
// with its stories as stops; a line cut from another branches off it; lines converge on each QA station and then main.
// A mark's shape is its line's state, and colour is spent only on trouble: Needs you and Waiting. Above the map the
// program's headline; under it a strip (deliveries closed, where it is, what needs you) and the Lines list, each row
// opening that delivery's live view or its plan preview. Built on the page controller: location, focus and redraws
// are page.js's, as are the corner's theme switch and Go to.
(function () {
  "use strict";
  var app = document.getElementById("app");
  if (!app) { return; }
  function read(id) {
    try { return JSON.parse(document.getElementById(id).textContent); } catch (error) { return null; }
  }
  var VIEW = read("delivery-view") || {};
  page.corner({ themeKey: typeof VIEW.themeKey === "string" ? VIEW.themeKey : null });

  var SVG = "http://www.w3.org/2000/svg";
  var STATES = ["Running", "On main", "In QA", "Ended", "Closed", "Ready", "Planning", "Proposed"];
  var PLAN_STATES = { Proposed: true, Planning: true, Ready: true };
  var CLOSED_STATES = ["Closed", "Ended", "In QA", "On main"];
  // A mark's shape for each state: the state sheet's marks, drawn in ink.
  var SHAPES = { Running: "live", "On main": "main", "In QA": "station", Ended: "ended", Closed: "closed",
    Ready: "ready", Planning: "planning", Proposed: "proposed" };
  var STATE_WORDS = { Running: "Running", "On main": "On main", "In QA": "In QA", Ended: "Ended", Closed: "Closed",
    Ready: "Ready", Planning: "Planning", Proposed: "Proposed" };
  // Where things sit on the map, in the map's own units: along the line, then across the lines.
  var STEP = 34, ROW = 56, LEAD = 40, TURN = 30, GAP = 64, EMPTY = 3, TICK = 6;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }
  function svg(tag, attributes) {
    var node = document.createElementNS(SVG, tag);
    Object.keys(attributes || {}).forEach(function (name) {
      if (attributes[name] !== null && attributes[name] !== undefined) { node.setAttribute(name, String(attributes[name])); }
    });
    return node;
  }
  function add(parent) {
    for (var i = 1; i < arguments.length; i += 1) {
      var child = arguments[i];
      if (child === null || child === undefined || child === false) { continue; }
      parent.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return parent;
  }
  function isObject(value) { return value !== null && typeof value === "object" && !Array.isArray(value); }
  function list(value) { return Array.isArray(value) ? value : []; }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

  /** The program document, or null when it can't be read as one: the page then shows its skeleton. */
  function readable(doc) {
    return isObject(doc) && doc.schemaVersion === "delivery-program/1" && isObject(doc.program) && Array.isArray(doc.lines) ? doc : null;
  }
  var shown = { doc: readable(read("delivery-program")), lines: read("program-lines") || {} };
  if (!isObject(shown.lines)) { shown.lines = {}; }

  /** A line's colour is its row's lane colour, so no line moving changes another's colour. */
  function colour(row) { return "var(--l" + (((Number(row) || 1) - 1) % 6 + 1) + ")"; }
  /** A started line takes its lane colour; a plan-side line, not yet started, stays in the edge colour. */
  function lineColour(line) { return line.dashed || PLAN_STATES[line.state] === true ? "var(--edge)" : colour(line.row); }
  function drawnOf(line) { return isObject(shown.lines[String(line.row)]) ? shown.lines[String(line.row)] : {}; }
  // A line opens a local live view or plan preview (`http://host:port/`), or, on the hosted hub, its member's hosted
  // delivery page (`https://host/d/<publicId>`).
  function linkOf(line) {
    var drawn = drawnOf(line);
    var live = drawn.live;
    if (typeof live !== "string") { return null; }
    if (drawn.opens === "hosted") { return /^https:\/\/[^\s/?#@]+\/d\/[a-f0-9]{64}$/.test(live) ? live : null; }
    return /^http:\/\/[^\s/]+\/$/.test(live) ? live : null;
  }
  function storyHref(line, subject) {
    var link = linkOf(line);
    return link && drawnOf(line).opens === "live" ? link + "?story=" + encodeURIComponent(subject) + "#line" : null;
  }
  /** The program's title: its name up to the first ": ", and the rest, its first letter raised, as a tagline. */
  function titleParts(title) {
    var at = String(title).indexOf(": ");
    if (at <= 0 || at + 2 >= String(title).length) { return { name: String(title), tagline: null }; }
    var rest = String(title).slice(at + 2);
    return { name: String(title).slice(0, at), tagline: rest.charAt(0).toUpperCase() + rest.slice(1) };
  }
  /** The meta line: the program plan, where the document names it, and how many of its deliveries have closed. */
  function metaOf(doc) {
    var closed = doc.lines.filter(function (line) { return CLOSED_STATES.indexOf(line.state) >= 0; }).length;
    var parts = typeof doc.program.plan === "string" && doc.program.plan ? [doc.program.plan] : [];
    return parts.concat([closed + " of " + plural(doc.lines.length, "delivery", "deliveries") + " closed"]).join(" · ");
  }
  function nameOf(line) { return line.key ? line.key + ": " + line.title : line.title; }
  function trouble(line) {
    var flags = list(line.flags);
    return flags.indexOf("Needs you") >= 0 ? "held" : flags.indexOf("Waiting") >= 0 ? "wait" : null;
  }

  /** Each line's stops: its stories when its record names them, else as many as its stops count, else none. */
  function stopsOf(line) {
    var stories = list(drawnOf(line).stories).filter(function (story) { return isObject(story) && typeof story.subject === "string"; });
    if (stories.length) { return stories; }
    var counted = Array.isArray(line.stops) ? line.stops : null;
    if (!counted) { return []; }
    var made = [];
    for (var i = 0; i < counted[1]; i += 1) { made.push({ subject: null, title: null, lane: null, landed: i < counted[0], landedAt: null }); }
    return made;
  }

  /**
   * Where every line runs, in map units: `start` and `end` along, `across` its row. A line cut from another starts where
   * that one's stops end, curving off it; a line drawn from the default branch starts at the map's left. Lines in QA
   * converge on their QA station and then main; lines on main run into main.
   */
  function layout(doc) {
    var lines = doc.lines;
    var byRow = {};
    lines.forEach(function (line, index) { byRow[line.row] = { line: line, index: index }; });
    var placed = {};
    function place(row, seen) {
      if (placed[row]) { return placed[row]; }
      var held = byRow[row];
      var line = held.line;
      var parent = line.from !== null && byRow[line.from] && !seen[line.from] ? line.from : null;
      seen[row] = true;
      var start = parent === null ? LEAD : place(parent, seen).end;
      var stops = stopsOf(line);
      var length = (stops.length || EMPTY) * STEP + (parent === null ? 0 : TURN);
      placed[row] = { line: line, stops: stops, parent: parent, start: start, end: start + length, across: held.index * ROW + ROW / 2 };
      return placed[row];
    }
    lines.forEach(function (line) { place(line.row, {}); });
    var furthest = Math.max.apply(null, lines.map(function (line) { return placed[line.row].end; }).concat([LEAD]));
    var stations = [];
    var named = {};
    lines.forEach(function (line) {
      if (line.state !== "In QA") { return; }
      var branch = isObject(line.release) && line.release.branch ? line.release.branch : "QA";
      if (!named[branch]) { named[branch] = { branch: branch, rows: [] }; stations.push(named[branch]); }
      named[branch].rows.push(line.row);
    });
    var qaAt = furthest + GAP;
    var mainAt = qaAt + (stations.length ? GAP + TURN : 0);
    var mean = function (values) { return values.reduce(function (sum, n) { return sum + n; }, 0) / values.length; };
    stations.forEach(function (station) {
      station.along = qaAt;
      station.across = mean(station.rows.map(function (row) { return placed[row].across; }));
    });
    var onMain = lines.filter(function (line) { return line.state === "On main"; }).map(function (line) { return placed[line.row].across; });
    var into = onMain.concat(stations.map(function (station) { return station.across; }));
    var main = { along: mainAt, across: into.length ? mean(into) : (lines.length * ROW) / 2 };
    return { placed: placed, stations: stations, main: main, length: mainAt + LEAD, breadth: Math.max(1, lines.length) * ROW };
  }

  // The phone's layout runs the map top to bottom: along is down, across is right.
  var phone = typeof matchMedia === "function" ? matchMedia("(max-width: 560px)") : null;
  function down() { return Boolean(phone && phone.matches); }
  function at(along, across) { return down() ? { x: across, y: along } : { x: along, y: across }; }
  function moveTo(along, across) { var p = at(along, across); return "M" + p.x + " " + p.y; }
  function lineTo(along, across) { var p = at(along, across); return "L" + p.x + " " + p.y; }
  /** A curve from one point to another, leaving and arriving along the line. */
  function curveTo(from, to) {
    var mid = (from[0] + to[0]) / 2;
    var a = at(mid, from[1]), b = at(mid, to[1]), c = at(to[0], to[1]);
    return "C" + a.x + " " + a.y + " " + b.x + " " + b.y + " " + c.x + " " + c.y;
  }

  var picked = page.state("program:picked");
  var tip = el("div", "map-tip");
  tip.hidden = true;
  tip.setAttribute("role", "status");

  function storyWords(story, line) {
    var said = [story.title || story.subject || "A story"];
    if (story.lane) { said.push(story.lane); }
    said.push(story.landed ? (story.landedAt ? "landed " + when(story.landedAt) : "landed") : "not landed");
    return said.join(" · ") + (line ? " (" + (line.key || "line " + line.row) + ")" : "");
  }
  function when(stamp) {
    var parsed = Date.parse(stamp);
    if (isNaN(parsed)) { return stamp; }
    var date = new Date(parsed);
    var months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    var two = function (n) { return (n < 10 ? "0" : "") + n; };
    return date.getUTCDate() + " " + months[date.getUTCMonth()] + " " + two(date.getUTCHours()) + ":" + two(date.getUTCMinutes()) + " UTC";
  }
  function point(node, words) {
    tip.textContent = words;
    tip.hidden = false;
    var holder = tip.parentNode;
    if (holder && typeof node.getBoundingClientRect === "function" && typeof holder.getBoundingClientRect === "function") {
      var box = node.getBoundingClientRect(), origin = holder.getBoundingClientRect();
      tip.style.left = Math.max(0, box.left - origin.left - 20) + "px";
      tip.style.top = (box.bottom - origin.top + 8) + "px";
    }
  }
  function unpoint() { tip.hidden = true; }

  /** One line on the map: its track, its stops, its mark, and where it runs into a station or main. */
  function drawLine(map, shape, held) {
    var line = held.line;
    var group = svg("g", { "class": "map-line", "data-row": line.row, "data-state": line.state });
    if (line.key) { group.setAttribute("data-key", page.key("line", line.key)); }
    var dashed = line.dashed || PLAN_STATES[line.state] === true;
    // Through the style object, never a style attribute: the hosted viewer's CSP refuses style attributes.
    group.style.setProperty("--line", lineColour(line));
    var parent = held.parent !== null ? shape.placed[held.parent] : null;
    var d = parent ? moveTo(held.start, parent.across) + curveTo([held.start, parent.across], [held.start + TURN, held.across])
      : moveTo(held.start, held.across);
    var runFrom = held.start + (parent ? TURN : 0);
    d += lineTo(held.end, held.across);
    var tail = null;
    if (line.state === "In QA") {
      var branch = isObject(line.release) && line.release.branch ? line.release.branch : "QA";
      var station = shape.stations.filter(function (one) { return one.branch === branch; })[0];
      tail = [station.along, station.across];
    } else if (line.state === "On main") {
      tail = [shape.main.along, shape.main.across];
    }
    if (tail) { d += curveTo([held.end, held.across], tail); }
    add(group, svg("path", { "class": "map-track" + (dashed ? " dashed" : ""), d: d }));
    held.stops.forEach(function (story, index) {
      var p = at(runFrom + STEP / 2 + index * STEP, held.across);
      // A stop is a tick across the line, in the line's own colour.
      var dot = down() ? svg("line", { "class": "map-stop " + (story.landed ? "done" : "todo"), x1: p.x - TICK, y1: p.y, x2: p.x + TICK, y2: p.y })
        : svg("line", { "class": "map-stop " + (story.landed ? "done" : "todo"), x1: p.x, y1: p.y - TICK, x2: p.x, y2: p.y + TICK });
      var href = story.subject ? storyHref(line, story.subject) : null;
      var holder = href ? svg("a", { href: href }) : svg("g", { tabindex: story.subject ? 0 : null });
      holder.setAttribute("class", "map-stop-at");
      if (story.subject) {
        holder.setAttribute("data-subject", story.subject);
        holder.setAttribute("data-key", page.key("stop", (line.key || line.row) + "/" + story.subject));
        holder.setAttribute("aria-label", storyWords(story, line));
        var words = storyWords(story, null);
        holder.addEventListener("mouseenter", function () { point(holder, words); });
        holder.addEventListener("focus", function () { point(holder, words); });
        holder.addEventListener("mouseleave", unpoint);
        holder.addEventListener("blur", unpoint);
      }
      add(group, add(holder, dot));
    });
    var end = at(held.end, held.across);
    var mark = svg("g", { "class": "map-mark " + (SHAPES[line.state] || "proposed") + (trouble(line) ? " " + trouble(line) : ""),
      transform: "translate(" + end.x + " " + end.y + ")", "data-shape": SHAPES[line.state] || "proposed" });
    markShape(mark, SHAPES[line.state] || "proposed");
    add(group, mark);
    var label = at(held.start + (parent ? TURN : 0), held.across - 14);
    add(group, add(svg("text", { "class": "map-label", x: label.x + (down() ? 10 : 0), y: label.y + (down() ? 14 : 0) }),
      (line.key || "Line " + line.row) + " · " + STATE_WORDS[line.state]));
    add(map, group);
  }
  function markShape(mark, shape) {
    if (shape === "live") { add(mark, svg("circle", { "class": "halo", r: 10 }), svg("circle", { "class": "ring", r: 6 })); }
    else if (shape === "closed" || shape === "main") { add(mark, svg("circle", { "class": "fill", r: 6 })); }
    else if (shape === "ended") { add(mark, svg("rect", { "class": "fill", x: -5.5, y: -5.5, width: 11, height: 11, rx: 1.5 })); }
    else if (shape === "station") { add(mark, svg("path", { "class": "fill", d: "M0 -7L7 0L0 7L-7 0Z" })); }
    else if (shape === "ready") { add(mark, svg("circle", { "class": "ring", r: 6 })); }
    else { add(mark, svg("circle", { "class": "ring faint", r: shape === "planning" ? 6 : 4.5 })); }
  }
  function drawStation(map, along, across, name, kind) {
    var p = at(along, across);
    var group = svg("g", { "class": "map-station " + kind, "data-branch": name, transform: "translate(" + p.x + " " + p.y + ")" });
    add(group, svg("rect", { "class": "plate", x: -9, y: -9, width: 18, height: 18, rx: kind === "main" ? 9 : 4 }),
      add(svg("text", { "class": "map-station-name", x: down() ? 16 : 0, y: down() ? 4 : 26 }), name));
    add(map, group);
  }

  function drawMap(doc) {
    var shape = layout(doc);
    var size = at(shape.length, shape.breadth + 24);
    var map = svg("svg", { "class": "program-map", viewBox: (down() ? "-8 -8 " : "0 -8 ") + size.x + " " + (size.y + 16),
      role: "group", "aria-label": "The program's lines", "data-orientation": down() ? "down" : "across" });
    // Released work runs on from each QA station into main.
    shape.stations.forEach(function (station) {
      add(map, svg("path", { "class": "map-trunk", d: moveTo(station.along, station.across) + curveTo([station.along, station.across], [shape.main.along, shape.main.across]) }));
    });
    doc.lines.forEach(function (line) { drawLine(map, shape, shape.placed[line.row]); });
    shape.stations.forEach(function (station) { drawStation(map, station.along, station.across, station.branch, "qa"); });
    drawStation(map, shape.main.along, shape.main.across, doc.program["default"], "main");
    return map;
  }

  /** The strip under the map: deliveries closed, where the program is, and what needs you. */
  function drawStrip(doc) {
    var members = doc.lines.filter(function (line) { return line.member; });
    var closed = doc.lines.filter(function (line) { return CLOSED_STATES.indexOf(line.state) >= 0; });
    var asking = doc.lines.filter(function (line) { return list(line.flags).indexOf("Needs you") >= 0; });
    var strip = el("div", "program-strip");
    var part = function (name, label, said) {
      return add(el("div", "strip-part"), el("span", "strip-label", label), el("span", "strip-said", said));
    };
    var parts = [
      part("closed", "Deliveries closed", closed.length + " of " + plural(doc.lines.length, "line", "lines")),
      part("where", "Where it is", doc.program.state),
      part("needs", "What needs you", asking.length ? asking.map(function (line) { return "Line " + line.row; }).join(", ") : "Nothing"),
    ];
    parts[0].setAttribute("data-part", "closed");
    parts[1].setAttribute("data-part", "where");
    parts[2].setAttribute("data-part", "needs");
    if (asking.length) { parts[2].classList.add("held"); }
    parts.forEach(function (one) { strip.appendChild(one); });
    strip.setAttribute("data-members", String(members.length));
    return strip;
  }

  function flagWords(line) {
    var flags = list(line.flags);
    return flags.length ? flags.join(" · ") : null;
  }
  function stopWords(line) {
    if (!Array.isArray(line.stops)) { return null; }
    return line.stops[0] + " of " + plural(line.stops[1], "stop", "stops");
  }

  /** The Lines list: a row per line, opening its live view or plan preview, and picking it on the map. */
  function drawLines(doc) {
    var section = el("section", "chapter program-lines-chapter");
    section.id = "lines";
    var inner = add(el("div", "inner"), el("h2", "program-section-title", "Lines"));
    var rows = el("ol", "program-lines");
    var now = picked.get();
    doc.lines.forEach(function (line) {
      var row = el("li", "program-line" + (trouble(line) ? " " + trouble(line) : ""));
      row.id = "line-" + line.row;
      row.setAttribute("data-row", String(line.row));
      row.setAttribute("data-state", line.state);
      row.style.setProperty("--line", lineColour(line));
      var pick = el("button", "line-pick");
      pick.type = "button";
      pick.setAttribute("data-key", page.key("pick", line.key || "row-" + line.row));
      pick.setAttribute("aria-pressed", String(now === line.row));
      pick.setAttribute("aria-label", (now === line.row ? "Show every line" : "Show line " + line.row + " alone") + ": " + nameOf(line));
      add(pick, el("span", "line-swatch"), el("span", "line-number", String(line.row)));
      pick.addEventListener("click", function () {
        picked.set(picked.get() === line.row ? null : line.row);
        page.redraw(draw, "reader");
      });
      var link = linkOf(line);
      var name = link ? el("a", "line-open") : el("span", "line-open");
      if (link) {
        name.setAttribute("href", link);
        name.setAttribute("data-key", page.key("open", line.key || "row-" + line.row));
        name.setAttribute("title", { live: "Open its live view", preview: "Open its plan preview", hosted: "Open its hosted page" }[drawnOf(line).opens] || "Open it");
      }
      add(name, line.key ? el("span", "line-key", line.key) : null, el("span", "line-title", line.title));
      var facts = add(el("div", "line-facts"), el("span", "line-state", STATE_WORDS[line.state] || line.state),
        isObject(line.release) && line.release.branch ? el("span", "line-release", "at " + line.release.branch) : null,
        stopWords(line) ? el("span", "line-stops", stopWords(line)) : null,
        flagWords(line) ? el("span", "line-flags", flagWords(line)) : null,
        line.member ? null : el("span", "line-note", "No key yet"));
      add(row, pick, add(el("div", "line-body"), name, facts));
      rows.appendChild(row);
    });
    add(inner, rows);
    if (list(doc.warnings).length) {
      var warned = el("ul", "program-warnings");
      doc.warnings.forEach(function (warning) { warned.appendChild(el("li", null, warning)); });
      add(inner, warned);
    }
    return add(section, inner);
  }

  function drawSkeleton() {
    var section = el("section", "chapter program-top");
    section.id = "program";
    var inner = add(el("div", "inner"), el("p", "kicker", "Program"),
      el("p", "program-skeleton-said", "The hub isn't built yet: program-view builds it from the program plan."));
    var bones = el("div", "program-skeleton");
    bones.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 3; i += 1) { bones.appendChild(el("span", "bone")); }
    add(section, add(inner, bones));
    return [section];
  }

  function draw() {
    var doc = shown.doc;
    unpoint();
    if (!doc) {
      app.replaceChildren.apply(app, drawSkeleton());
      app.setAttribute("data-state", "absent");
      return;
    }
    var top = el("section", "chapter program-top");
    top.id = "program";
    var headline = el("p", "program-headline", doc.program.headline);
    var titled = titleParts(doc.program.name);
    var inner = add(el("div", "inner"),
      el("p", "program-meta", metaOf(doc)),
      el("h1", "title program-name", titled.name),
      titled.tagline ? el("p", "program-tagline", titled.tagline) : null,
      headline,
      doc.program.note ? el("p", "program-note", doc.program.note) : null);
    var held = add(el("div", "program-map-holder"), drawMap(doc), tip);
    add(inner, held, drawStrip(doc));
    add(top, inner);
    app.replaceChildren(top, drawLines(doc));
    app.setAttribute("data-state", doc.program.state);
    var now = picked.get();
    var known = doc.lines.some(function (line) { return line.row === now; });
    app.classList.toggle("is-picked", known);
    Array.prototype.forEach.call(app.querySelectorAll(".map-line, .program-line"), function (node) {
      var row = Number(node.getAttribute("data-row"));
      if (known && row !== now) { node.classList.add("faded"); } else { node.classList.remove("faded"); }
    });
    document.title = doc.program.name;
  }

  // Go to: the program's lines, each opening its delivery, and this page's two parts.
  var launcher = page.launcher();
  launcher.add(function () {
    var doc = shown.doc;
    var parts = [
      { id: "part:program", group: "This page", lead: "01", title: "The map", keywords: ["map", "hub"], run: function () { page.go({ chapter: "program" }, "turn"); } },
      { id: "part:lines", group: "This page", lead: "02", title: "Lines", keywords: ["lines", "list"], run: function () { page.go({ chapter: "lines" }, "turn"); } },
    ];
    if (!doc) { return parts; }
    return parts.concat(doc.lines.filter(function (line) { return linkOf(line); }).map(function (line) {
      return { id: "line:" + line.row, group: "Deliveries", lead: String(line.row).padStart(2, "0"), title: nameOf(line),
        detail: STATE_WORDS[line.state], keywords: [line.key || "", String(line.row)],
        href: linkOf(line) };
    }));
  });
  var corner = document.querySelector(".corner");
  var themeSwitch = document.querySelector(".theme-switch");
  if (!corner && themeSwitch) {
    corner = el("div", "corner");
    themeSwitch.parentNode.insertBefore(corner, themeSwitch);
    corner.appendChild(themeSwitch);
  }
  if (corner) { corner.insertBefore(launcher.button(), corner.querySelector(".theme-switch")); }

  page.redraw(draw, "first");
  page.start({ chapters: function () { return ["program", "lines"]; }, show: function () {}, layout: function () { return "scroll"; } });
  if (phone && typeof phone.addEventListener === "function") {
    phone.addEventListener("change", function () { page.redraw(draw, "width"); });
  }

  // Live: the live server's adapter tells the page of every push; the page reads itself again from its own address,
  // where the server draws the hub afresh, and redraws from what it then embeds. Opened as a file, it shows the hub as
  // it was drawn.
  // What the page holds, as the two blocks it embeds: a re-read that finds the same draws nothing.
  function held(id) { var node = document.getElementById(id); return node ? node.textContent : ""; }
  var asking = false, again = false, lastRead = held("delivery-program") + "\n" + held("program-lines");
  function reread() {
    if (typeof fetch !== "function" || !location || !/^https?:$/.test(location.protocol)) { return; }
    if (asking) { again = true; return; }
    asking = true;
    var done = function () { asking = false; if (again) { again = false; reread(); } };
    fetch(location.href.split("#")[0], { cache: "no-cache" }).then(function (answer) {
      return answer.ok ? answer.text() : null;
    }).then(function (text) {
      if (!text) { return; }
      var found = /<script type="application\/json" id="delivery-program">([^<]*)<\/script>/.exec(text);
      var lines = /<script type="application\/json" id="program-lines">([^<]*)<\/script>/.exec(text);
      var read = (found ? found[1] : "") + "\n" + (lines ? lines[1] : "");
      if (read === lastRead) { return; }
      lastRead = read;
      var doc = null;
      try { doc = found ? readable(JSON.parse(found[1])) : null; } catch (error) { doc = null; }
      if (!doc) { return; }
      var drawn = {};
      try { drawn = lines ? JSON.parse(lines[1]) : {}; } catch (error) { drawn = {}; }
      shown = { doc: doc, lines: isObject(drawn) ? drawn : {} };
      app.setAttribute("data-source", "live");
      page.redraw(draw, "push");
    }).then(done, done);
  }
  // On the hosted hub the viewer hands the page each new cut, as the blocks it seeded the page with.
  var hosted = globalThis.deliveryProgramHosted;
  if (hosted && typeof hosted.subscribe === "function") {
    hosted.subscribe(function (doc, lines) {
      var read = readable(doc);
      if (!read) { return; }
      shown = { doc: read, lines: isObject(lines) ? lines : {} };
      app.setAttribute("data-source", "hosted");
      page.redraw(draw, "push");
    });
  }
  var store = globalThis.deliveryStateStore;
  if (store && typeof store.subscribe === "function") {
    try { store.subscribe(reread); } catch (error) { /* the page shows what it embeds */ }
  }
  // Any member's record may move, not only the one this server serves: served at /program/<folder>, the page asks its
  // own address every few seconds, which answers 304 while program.json, every member's record and the minute stand.
  if (typeof location === "object" && location && /^\/program\/[^/]+\/?$/.test(location.pathname || "")) {
    setInterval(reread, 3000);
  }
}());
