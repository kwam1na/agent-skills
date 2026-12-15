// The program hub: every delivery under a program plan as one network map. Each member is a line in its lane colour
// with its stories as stops; a line cut from another branches off it; lines converge on each QA station and then main.
// A mark's shape is its line's state, and colour is spent only on trouble: Needs you and Waiting. Above the map the
// program's headline; under it a strip (deliveries closed, where it is, what needs you) and the Lines list, grouped as
// the plan declares, each row opening that delivery's live view, its plan preview or its hosted page. Built on the page controller: location, focus and redraws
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
  // Where things sit on the map, in the map's own units, as direction A spaces them: rows 90 apart from 70, a stacked
  // line's S-curve 90 long, stops 32 apart from 30 in (10 after a curve) and 18 before the line's end, a 6-unit half
  // tick (4 for a stop to come), the QA station 70 past the furthest line and main 122 past QA.
  var TOP = 70, ROW = 90, LEAD = 40, TURN = 90, INSET = 30, INSET_TURNED = 10, PERIOD = 32, TAIL = 18, PLANNED = 150,
    GAP = 70, MAIN_GAP = 122, BEND = 100, MARK_GAP = 9, LABEL = 30, NOTE = 30, TICK = 6, TICK_TODO = 4,
    // A character's rough width in the label's 14px Geist and the note's 11px Geist Mono, and room after the words.
    LABEL_CHAR = 7.4, NOTE_CHAR = 6.7, WORDS_PAD = 24, PLAN_NOTE = 20,
    // The boards' own width: a shorter map is drawn at it, filling the page; a longer one is drawn at its own size,
    // never smaller, and scrolls sideways where the page is narrower than it.
    MAP_WIDTH = 1080;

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
    return isObject(doc) && doc.schemaVersion === "delivery-program/1" && isObject(doc.program) && Array.isArray(doc.lines) ? drawnAsBefore(doc) : null;
  }
  // A stopgap until the page draws one state per line: a running line's state reads as Running, and its flags and what
  // it asks come back from its state, its marks, its parties and the attention list. A document an earlier build wrote
  // keeps its own.
  var RUNNING_NOW = { "Needs you": true, Waiting: true, Merging: true, "In review": true, Building: true, Idle: true };
  function drawnAsBefore(doc) {
    var needs = isObject(doc.program.attention) ? list(doc.program.attention.needs) : [];
    return Object.assign({}, doc, { lines: doc.lines.map(function (line) {
      if (!isObject(line) || Array.isArray(line.flags)) { return line; }
      var kinds = list(line.marks).map(function (mark) { return isObject(mark) ? mark.kind : null; });
      var running = RUNNING_NOW[line.state] === true;
      var asked = needs.filter(function (need) { return isObject(need) && list(need.rows).indexOf(line.row) >= 0; })[0];
      var flags = [];
      if (line.state === "Needs you") { flags.push("Needs you"); }
      if (line.state === "Waiting" || line.state === "Merging" || list(line.waitingOn).length || (isObject(line.release) && line.release.waiting)) { flags.push("Waiting"); }
      if (running && kinds.indexOf("quiet") >= 0) { flags.push("Quiet"); }
      if (running && kinds.indexOf("stale") >= 0) { flags.push("Out of date"); }
      return Object.assign({}, line, { state: running ? "Running" : line.state, flags: flags,
        asks: line.state === "Needs you" && asked ? asked.text : null });
    }) });
  }
  var shown = { doc: readable(read("delivery-program")), lines: read("program-lines") || {} };
  if (!isObject(shown.lines)) { shown.lines = {}; }

  /** A line's colour is its row's lane colour, ten of them, so no line moving changes another's colour. */
  function colour(row) { return "var(--l" + (((Number(row) || 1) - 1) % 10 + 1) + ")"; }
  /** A started line takes its lane colour; a plan-side line, not yet started, stays in the edge colour. */
  function lineColour(line) { return PLAN_STATES[line.state] === true ? "var(--edge)" : colour(line.row); }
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
   * Where every line runs, in map units, as direction A draws it: `start` where the line leaves (the map's left, or
   * the end of the line it was cut from, which it leaves on an S-curve), `run` where its straight stretch begins, its
   * stops' places along that stretch, `end` where it stops, and `across` its row. A running line keeps a place for its
   * mark between the stops that have landed and the ones still to come.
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
      var run = start + (parent === null ? 0 : TURN);
      var stops = PLAN_STATES[line.state] === true ? [] : stopsOf(line);
      var first = run + (parent === null ? INSET : INSET_TURNED);
      var end = stops.length ? first + (stops.length - 1) * PERIOD + TAIL : run + PLANNED;
      // A line runs at least as far as its words above and under it, so no line leaves it beneath them.
      var words = Math.max(String(line.row + " · " + line.title).length * LABEL_CHAR,
        PLAN_STATES[line.state] === true ? 0 : noteOf(line, { stops: stops }).length * NOTE_CHAR) +
        (parent === null ? 0 : INSET_TURNED) + WORDS_PAD;
      end = Math.max(end, run + Math.round(words));
      // The stops spread evenly over the line, from its first place to just short of its end, as the boards space them.
      var period = stops.length > 1 ? (end - TAIL - first) / (stops.length - 1) : 0;
      var spots = stops.map(function (story, index) { return Math.round((first + index * period) * 10) / 10; });
      // A running line's mark sits in the gap between the last story that has landed and the first still to come.
      var markAt = null;
      if (line.state === "Running") {
        var next = stops.map(function (story) { return Boolean(story.landed); }).indexOf(false);
        markAt = next < 0 ? end : next === 0 ? run + (spots.length ? (spots[0] - run) / 2 : PLANNED / 2)
          : Math.round((spots[next - 1] + spots[next]) / 2 * 10) / 10;
      }
      placed[row] = { line: line, stops: stops, spots: spots, parent: parent, start: start, run: run, end: end,
        markAt: markAt, across: TOP + held.index * ROW };
      return placed[row];
    }
    lines.forEach(function (line) { place(line.row, {}); });
    // QA stands past the furthest line that has started; a plan-side line may run on under its row, as the boards draw it.
    var started = lines.filter(function (line) { return !PLAN_STATES[line.state]; });
    var furthest = Math.max.apply(null, (started.length ? started : lines).map(function (line) { return placed[line.row].end; }).concat([LEAD]));
    var stations = [];
    var named = {};
    lines.forEach(function (line) {
      if (line.state !== "In QA") { return; }
      var branch = isObject(line.release) && line.release.branch ? line.release.branch : "QA";
      if (!named[branch]) { named[branch] = { branch: branch, rows: [], started: true }; stations.push(named[branch]); }
      named[branch].rows.push(line.row);
    });
    // A closed line whose ship pull request is open runs on toward QA even before anything has merged into it: the
    // station is drawn then, not started, on the rows of the lines that are moving.
    if (!stations.length) {
      var waiting = lines.filter(function (line) { return !PLAN_STATES[line.state] && line.state !== "Running" &&
        list(line.flags).indexOf("Waiting") >= 0; });
      if (waiting.length) {
        var moving = lines.filter(function (line) { return line.state === "Running" || waiting.indexOf(line) >= 0; });
        var runningLine = moving.filter(function (line) { return line.state === "Running"; })[0];
        stations.push({ branch: isObject(waiting[0].release) && waiting[0].release.branch ? waiting[0].release.branch : "QA",
          rows: moving.map(function (line) { return line.row; }), started: false,
          // Not started, it stands on the running line's row, else the last moving line's, as StateUnderway sets it.
          row: (runningLine || moving[moving.length - 1]).row });
      }
    }
    var qaAt = furthest + GAP;
    var mainAt = qaAt + (stations.length ? MAIN_GAP : 0);
    var mean = function (values) { return values.reduce(function (sum, n) { return sum + n; }, 0) / values.length; };
    stations.forEach(function (station) {
      station.along = qaAt;
      station.across = station.started ? mean(station.rows.map(function (row) { return placed[row].across; })) : placed[station.row].across;
    });
    var onMain = lines.filter(function (line) { return line.state === "On main"; }).map(function (line) { return placed[line.row].across; });
    var closedRows = lines.filter(function (line) { return CLOSED_STATES.indexOf(line.state) >= 0; })
      .map(function (line) { return placed[line.row].across; });
    // Main sits on the first station's row, else among the lines on main, else on the last closed line's row.
    var main = { along: mainAt, across: stations.length ? stations[0].across : onMain.length ? mean(onMain)
      : closedRows.length ? closedRows[closedRows.length - 1] : TOP };
    return { placed: placed, stations: stations, main: main, length: mainAt + 60,
      breadth: TOP + Math.max(0, lines.length - 1) * ROW + 56 };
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
    said.push(story.landed ? (story.landedAt ? "landed " + when(story.landedAt) : "landed") : story.handed === true ? "handed off" : "not landed");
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
      // In the holder's own coordinates, which run on past its edge when the map scrolls sideways.
      tip.style.left = Math.max(0, box.left - origin.left + (holder.scrollLeft || 0) - 20) + "px";
      tip.style.top = (box.bottom - origin.top + 8) + "px";
    }
  }
  function unpoint() { tip.hidden = true; }

  /** The words under a line, in the mono face: its key and what it has done, or why it hasn't started. */
  function noteOf(line, held) {
    var key = line.key || "No key yet";
    var stops = Array.isArray(line.stops) ? line.stops : [held.stops.filter(function (s) { return s.landed; }).length, held.stops.length];
    var flags = list(line.flags);
    if (PLAN_STATES[line.state] === true) {
      var after = list(line.dependsOn).length ? " · depends on " + line.dependsOn.join(", ") : "";
      return (line.key ? line.key + " · " : "") + (line.state === "Proposed" ? "not planned" : line.state.toLowerCase()) + after;
    }
    var said = [key];
    if (line.state === "Running") { said.push(stops[0] + " of " + stops[1]); }
    else if (flags.indexOf("Waiting") >= 0) { said.push(line.state.toLowerCase()); }
    else { said.push(plural(stops[1], "story", "stories")); var span = spanOf(held.stops); if (span) { said.push(span); } }
    if (flags.indexOf("Needs you") >= 0) { said.push("needs you"); }
    else if (flags.indexOf("Waiting") >= 0) { said.push(line.state === "Running" ? "waiting" : "ship pull request open"); }
    return said.join(" · ");
  }
  /** How long a line took, from its first story's landing to its last: "3 h 49 min". */
  function spanOf(stops) {
    var times = stops.map(function (story) { return Date.parse(story.landedAt); }).filter(function (t) { return !isNaN(t); });
    if (times.length < 2) { return null; }
    var minutes = Math.round((Math.max.apply(null, times) - Math.min.apply(null, times)) / 60000);
    if (minutes < 60) { return plural(minutes, "min", "min"); }
    return Math.floor(minutes / 60) + " h " + (minutes % 60) + " min";
  }

  /**
   * One line on the map, as direction A draws it: a 3px track in its lane colour, its stories as thick ticks across it,
   * its number and title above and its key and progress under it, and a mark where it ends. A closed line runs on, thin,
   * into its QA station or main; a running line's stops still to come sit on a faint track after its mark; a plan-side
   * line is a dashed edge track ending in a dashed ring.
   */
  function drawLine(map, shape, held) {
    var line = held.line;
    var group = svg("g", { "class": "map-line", "data-row": line.row, "data-state": line.state });
    if (line.key) { group.setAttribute("data-key", page.key("line", line.key)); }
    var planned = line.dashed || PLAN_STATES[line.state] === true;
    var planSide = PLAN_STATES[line.state] === true;
    // Through the style object, never a style attribute: the hosted viewer's CSP refuses style attributes.
    group.style.setProperty("--line", lineColour(line));
    var parent = held.parent !== null ? shape.placed[held.parent] : null;
    var lead = parent ? moveTo(held.start, parent.across) + curveTo([held.start, parent.across], [held.run, held.across])
      : moveTo(held.start, held.across);
    var running = line.state === "Running";
    var lit = running ? held.markAt - MARK_GAP : held.end;
    add(group, svg("path", { "class": "map-track" + (planned ? " dashed" : ""), d: lead + lineTo(lit, held.across) }));
    if (running && held.markAt + MARK_GAP < held.end) {
      add(group, svg("path", { "class": "map-rest", d: moveTo(held.markAt + MARK_GAP, held.across) + lineTo(held.end, held.across) }));
    }
    var station = null, into = null;
    if (line.state === "In QA") {
      var branch = isObject(line.release) && line.release.branch ? line.release.branch : "QA";
      station = shape.stations.filter(function (one) { return one.branch === branch; })[0];
      into = station ? [station.along, station.across, 11] : null;
    } else if (line.state === "On main") {
      into = [shape.main.along, shape.main.across, 10];
    } else if (list(line.flags).indexOf("Waiting") >= 0 && !running && shape.stations.length) {
      into = [shape.stations[0].along, shape.stations[0].across, 11];
    }
    if (into) {
      var bend = Math.max(held.end + 6, into[0] - BEND);
      var d = moveTo(held.end + 6, held.across) + lineTo(bend, held.across);
      d += into[1] === held.across ? lineTo(into[0] - into[2], into[1]) : curveTo([bend, held.across], [into[0] - into[2], into[1]]);
      var waiting = line.state !== "In QA" && line.state !== "On main";
      add(group, svg("path", { "class": "map-run" + (waiting ? " waiting" : ""), d: d }));
    }
    held.stops.forEach(function (story, index) {
      var p = at(held.spots[index], held.across);
      var kind = story.landed ? "done" : story.handed === true ? "handed" : "todo";
      var half = kind === "todo" ? TICK_TODO : TICK;
      var dot = down() ? svg("line", { "class": "map-stop " + kind, x1: p.x - half, y1: p.y, x2: p.x + half, y2: p.y })
        : svg("line", { "class": "map-stop " + kind, x1: p.x, y1: p.y - half, x2: p.x, y2: p.y + half });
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
      // A wider, unseen target, so a 3px tick can be pointed at.
      var hit = down() ? svg("rect", { "class": "map-stop-hit", x: p.x - 10, y: p.y - 8, width: 20, height: 16 })
        : svg("rect", { "class": "map-stop-hit", x: p.x - 8, y: p.y - 10, width: 16, height: 20 });
      add(group, add(holder, hit, dot));
    });
    var end = at(running ? held.markAt : held.end, held.across);
    var shapeName = SHAPES[line.state] || "proposed";
    var mark = svg("g", { "class": "map-mark " + shapeName + (trouble(line) ? " " + trouble(line) : ""),
      transform: "translate(" + end.x + " " + end.y + ")", "data-shape": shapeName });
    markShape(mark, shapeName);
    add(group, mark);
    var labelAt = at(held.run + (parent ? INSET_TURNED : 0), held.across - (down() ? -16 : LABEL));
    // Under a started line its note; a plan-side line's note follows its ring along its row, as the boards set it.
    // ...when it fits inside the map; a plan-side line running on past main keeps its note under it instead.
    var besideRing = planSide && !down() && held.end + PLAN_NOTE + noteOf(line, held).length * NOTE_CHAR <= shape.length;
    var noteAt = besideRing ? at(held.end + PLAN_NOTE, held.across + 4)
      : at(held.run + (parent ? INSET_TURNED : 0), held.across + (down() ? 16 : NOTE));
    var label = svg("text", { "class": "map-label" + (planSide ? " plan" : ""), x: labelAt.x, y: labelAt.y + (down() ? -4 : 0) });
    add(group, add(label, line.row + " · " + line.title));
    add(group, add(svg("text", { "class": "map-note" + (trouble(line) ? " " + trouble(line) : ""), x: noteAt.x,
      y: noteAt.y + (down() ? 12 : 0) }), noteOf(line, held)));
    add(map, group);
  }
  function markShape(mark, shape) {
    if (shape === "live") {
      add(mark, svg("circle", { "class": "halo", r: 15 }), svg("circle", { "class": "ring", r: 8 }), svg("circle", { "class": "core", r: 3 }));
    } else if (shape === "closed" || shape === "main" || shape === "station") { add(mark, svg("circle", { "class": "fill", r: 6 })); }
    else if (shape === "ended") { add(mark, svg("rect", { "class": "fill", x: -5.5, y: -5.5, width: 11, height: 11, rx: 1.5 })); }
    else if (shape === "ready") { add(mark, svg("circle", { "class": "ring plan", r: 7 })); }
    else { add(mark, svg("circle", { "class": "ring plan faint", r: 7 })); }
  }
  /** A station: QA as a ring with a filled core once anything has merged into it, main as a plain ring. */
  function drawStation(map, along, across, name, kind, note) {
    var p = at(along, across);
    var group = svg("g", { "class": "map-station " + kind, "data-branch": name, transform: "translate(" + p.x + " " + p.y + ")" });
    add(group, svg("circle", { "class": "plate", r: kind === "main" ? 10 : 11 }));
    if (kind === "qa" || kind === "main reached") { add(group, svg("circle", { "class": "core", r: 5 })); }
    // A station nothing has merged into yet is drawn as main is, a plain ring in the edge colour.
    var nameAt = kind.indexOf("main") === 0 && !down() ? -28 : 40;
    add(group, add(svg("text", { "class": "map-station-name", x: down() ? 20 : 0, y: down() ? 4 : nameAt }), name));
    // Main reached takes its runs in from the left and both sides, so its note stands beside it, clear of them.
    var beside = down() || kind === "main reached";
    if (note) {
      add(group, add(svg("text", { "class": "map-station-note" + (beside ? " beside" : ""), x: beside ? 20 : 0,
        y: down() ? 20 : beside ? 4 : 40 + (nameAt === 40 ? 16 : 0) }), note));
    }
    add(map, group);
  }

  function drawMap(doc) {
    var shape = layout(doc);
    var size = at(shape.length, shape.breadth);
    // The map fills its holder from its viewBox, as the boards draw it; a short map keeps the boards' own width rather
    // than growing its words past them. A map longer than the boards is never drawn smaller than its own units, so its
    // words keep their size: where the page is narrower, the holder scrolls sideways and opens at the stations.
    var wide = down() ? size.x : Math.max(size.x, MAP_WIDTH);
    var map = svg("svg", { "class": "program-map", viewBox: (down() ? "-8 0 " : "0 0 ") + wide + " " + size.y,
      role: "group", "aria-label": "The program's lines", "data-orientation": down() ? "down" : "across" });
    if (!down() && wide > MAP_WIDTH) {
      map.setAttribute("data-fit", "own");
      map.style.minWidth = wide + "px";
    }
    // Released work runs on from each QA station to main, dashed until it has reached main.
    shape.stations.forEach(function (station) {
      add(map, svg("path", { "class": "map-trunk", d: moveTo(station.along + 11, station.across) +
        (station.across === shape.main.across ? lineTo(shape.main.along - 10, shape.main.across)
          : curveTo([station.along + 11, station.across], [shape.main.along - 10, shape.main.across])) }));
    });
    doc.lines.forEach(function (line) { drawLine(map, shape, shape.placed[line.row]); });
    shape.stations.forEach(function (station) {
      drawStation(map, station.along, station.across, station.branch, station.started ? "qa" : "qa idle",
        station.started ? plural(station.rows.length, "line", "lines") + " in QA" : "QA not started");
    });
    var reached = doc.lines.filter(function (line) { return line.state === "On main"; }).length;
    drawStation(map, shape.main.along, shape.main.across, doc.program["default"], reached ? "main reached" : "main",
      reached ? plural(reached, "line", "lines") + " merged" : shape.stations.length ? "after QA" : null);
    return map;
  }

  /**
   * The strip under the map, three open parts as the boards set them. While nothing needs you: how many deliveries
   * have closed, as a large number over a bar of one segment per line; where the program is, in its own sentence; and
   * what waits, or nothing. While a line needs you: that first, on a held wash, then the running line's stops, then
   * what waits.
   */
  function drawStrip(doc) {
    var members = doc.lines.filter(function (line) { return line.member; });
    var closed = doc.lines.filter(function (line) { return CLOSED_STATES.indexOf(line.state) >= 0; });
    var asking = doc.lines.filter(function (line) { return list(line.flags).indexOf("Needs you") >= 0; });
    var waiting = doc.lines.filter(function (line) { return list(line.flags).indexOf("Waiting") >= 0 && line.state !== "Running"; });
    var running = doc.lines.filter(function (line) { return line.state === "Running"; });
    var landed = doc.lines.reduce(function (sum, line) { return sum + (Array.isArray(line.stops) ? line.stops[0] : 0); }, 0);
    var strip = el("div", "program-strip");
    var part = function (name, label, said, note) {
      var labelled = el("span", "strip-label");
      [].concat(label).forEach(function (bit) { add(labelled, bit); });
      var one = add(el("div", "strip-part"), labelled, said, note ? el("span", "strip-note", note) : null);
      one.setAttribute("data-part", name);
      return one;
    };
    var big = function (number, of) {
      return add(el("div", "strip-said strip-count"), el("span", "strip-number", String(number)), " ", el("span", "strip-of", of));
    };
    var rows = function (lines) { return lines.map(function (line) { return "line " + line.row; }).join(", "); };
    var waitPart = waiting.length ? part("waiting", [icon("wait"), el("span", null, "Waiting · " + rows(waiting))],
      el("span", "strip-said", waiting.length === 1 ? "Its ship pull request is open" : "Their ship pull requests are open")) : null;
    if (waitPart) { waitPart.classList.add("wait"); }
    var parts;
    if (asking.length) {
      var said = doc.program.state === "Needs you" ? doc.program.headline.replace(/^Line \d+ needs you: /, "") : "Open the line's Needs you";
      var needs = part("needs", [icon("held"), el("span", null, "Needs you · " + rows(asking))], el("span", "strip-said", said));
      needs.classList.add("held");
      var lead = running[0];
      var lanes = lead ? stopsOf(lead).map(function (story) { return story.lane; }).filter(function (lane, at, all) {
        return lane && all.indexOf(lane) === at; }).length : 0;
      var last = lead ? stopsOf(lead).filter(function (story) { return story.landed && story.landedAt; })
        .sort(function (x, y) { return Date.parse(x.landedAt) - Date.parse(y.landedAt); }).pop() : null;
      var runPart = lead && Array.isArray(lead.stops) ? part("running", "Running", big(lead.stops[0], "of " + lead.stops[1] +
        " stops on line " + lead.row + (lanes ? " · " + plural(lanes, "lane", "lanes") : "")),
        last ? "last landed " + when(last.landedAt) + " · " + last.subject : null) : null;
      parts = [needs, runPart, waitPart];
    } else {
      var bar = el("div", "strip-bar");
      bar.setAttribute("aria-hidden", "true");
      doc.lines.forEach(function (line) { bar.appendChild(el("span", "strip-segment" + (CLOSED_STATES.indexOf(line.state) >= 0 ? " closed" : ""))); });
      var byState = {};
      doc.lines.forEach(function (line) { byState[line.state] = (byState[line.state] || 0) + 1; });
      var where = STATES.filter(function (state) { return byState[state]; }).map(function (state) {
        return byState[state] + " " + (state === "In QA" || state === "On main" ? STATE_WORDS[state].replace(/^In /, "in ").replace(/^On /, "on ")
          : STATE_WORDS[state].toLowerCase()); });
      parts = [part("closed", "Deliveries", add(el("div", null), big(closed.length, "of " + doc.lines.length + " closed · " +
          plural(landed, "story", "stories") + " landed"), bar)),
        part("where", "Where it is", el("span", "strip-said", doc.program.headline), doc.program.state + " · " + where.join(" · ")),
        waitPart || part("needs", "Needs you", el("span", "strip-said", "Nothing"))];
    }
    parts.forEach(function (one) { if (one) { strip.appendChild(one); } });
    strip.setAttribute("data-members", String(members.length));
    return strip;
  }
  function icon(kind) {
    var mark = svg("svg", { "class": "strip-icon " + kind, width: 10, height: 10, viewBox: "0 0 10 10", "aria-hidden": "true" });
    mark.appendChild(svg("circle", { cx: 5, cy: 5, r: 4 }));
    return mark;
  }

  /** Rows as a reader says them: "1", "1 and 8", "1, 3 and 8". */
  function rowsSaid(rows) {
    var said = rows.map(String);
    return said.length < 2 ? said.join("") : said.slice(0, -1).join(", ") + " and " + said[said.length - 1];
  }
  /** The repository a line delivers from: its own, for a member from another repository, else the program's. */
  function repositoryOf(doc, line) {
    return typeof line.repository === "string" && line.repository ? line.repository
      : typeof doc.program.repository === "string" && doc.program.repository ? doc.program.repository : null;
  }
  /**
   * A row's mark in the Lines list: an ink dot when closed (a square when ended), a ring with a halo when running, in
   * the wait colour while waiting and the held colour while it needs you, and a dashed edge ring while plan-side.
   */
  function markOf(line) {
    var held = rowTrouble(line);
    if (held) { return held; }
    if (line.state === "Running") { return "live"; }
    if (PLAN_STATES[line.state] === true) { return "plan"; }
    return line.state === "Ended" ? "ended" : "closed";
  }
  function listMark(shape) {
    var mark = svg("svg", { "class": "line-mark " + shape, width: 16, height: 16, viewBox: "-8 -8 16 16",
      "aria-hidden": "true", "data-shape": shape });
    if (shape === "closed") { add(mark, svg("circle", { "class": "fill", r: 5 })); }
    else if (shape === "ended") { add(mark, svg("rect", { "class": "fill", x: -4.5, y: -4.5, width: 9, height: 9, rx: 1.5 })); }
    else if (shape === "plan") { add(mark, svg("circle", { "class": "ring", r: 5 })); }
    else { add(mark, svg("circle", { "class": "halo", r: 7.5 }), svg("circle", { "class": "ring", r: 4.5 })); }
    return mark;
  }
  /**
   * Whom a waiting line waits on, as recorded: what the document says, else its open ship pull request. None for a
   * line whose only wait is a candidate in review: the list shows it by its state.
   */
  function waitsOn(line) {
    if (list(line.flags).indexOf("Waiting") < 0) { return []; }
    var named = list(line.waitingOn).filter(function (who) { return typeof who === "string" && who; });
    if (named.length) { return named; }
    return isObject(line.release) && line.release.waiting ? ["its ship pull request"] : [];
  }
  /** A row's trouble in the list: Needs you, else a recorded wait. */
  function rowTrouble(line) {
    return list(line.flags).indexOf("Needs you") >= 0 ? "held" : waitsOn(line).length ? "wait" : null;
  }
  /** How many lines not yet closed name this one in their Depends on. */
  function behind(doc, line) {
    return doc.lines.filter(function (other) {
      return list(other.dependsOn).indexOf(line.row) >= 0 && CLOSED_STATES.indexOf(other.state) < 0;
    }).length;
  }
  /** A row's one state, its tone, and the mono reason under it, if any. */
  function stateOf(doc, line) {
    var held = rowTrouble(line);
    if (held === "held") { return { words: "Needs you", tone: "held", reason: typeof line.asks === "string" && line.asks ? line.asks : null }; }
    if (held === "wait") {
      var whom = waitsOn(line);
      var blocked = behind(doc, line);
      return whom.length === 1 ? { words: "Waiting on " + whom[0], tone: "wait", reason: blocked ? blocked + " blocked behind it" : null }
        : { words: "Waiting on " + whom.length, tone: "wait", reason: whom.join(", ") };
    }
    var stories = stopsOf(line);
    if (line.state === "Running") {
      var review = stories.filter(function (story) { return !story.landed && story.handed === true; }).length;
      var flags = list(line.flags).filter(function (flag) { return flag === "Quiet" || flag === "Out of date"; });
      return { words: "Running", tone: "run", reason: review ? review + " in review" : flags.length ? flags.join(" · ").toLowerCase() : null };
    }
    var span = spanOf(stories);
    if (line.state === "Closed") { return { words: "Closed", tone: "off", reason: span ? "in " + span : null }; }
    if (line.state === "In QA") { return { words: "Closed", tone: "off", reason: "in QA" + (isObject(line.release) && line.release.branch ? " at " + line.release.branch : "") }; }
    if (line.state === "On main") { return { words: "Closed", tone: "off", reason: "on main" }; }
    if (line.state === "Ended") { return { words: "Ended", tone: "off", reason: "not every finish line met" }; }
    return { words: { Proposed: "Not planned" }[line.state] || STATE_WORDS[line.state] || line.state, tone: "off", reason: null };
  }
  /**
   * A row's stories as thick ticks in its line's colour, as the map draws them: solid once merged, faint while handed
   * off, a short edge tick while still to come; and one mono count under them. A plan-side line says what it comes
   * after instead.
   */
  function storiesOf(line) {
    var cell = el("div", "line-stories");
    if (PLAN_STATES[line.state] === true) {
      var after = list(line.dependsOn);
      add(cell, el("span", "line-count", after.length ? "After " + rowsSaid(after) : ""));
      return cell;
    }
    var stories = stopsOf(line);
    var ticks = el("span", "line-ticks");
    ticks.setAttribute("aria-hidden", "true");
    stories.forEach(function (story) {
      ticks.appendChild(el("span", "tick " + (story.landed ? "merged" : story.handed === true ? "handed" : "todo")));
    });
    var merged = stories.filter(function (story) { return story.landed; }).length;
    var handed = stories.filter(function (story) { return !story.landed && story.handed === true; }).length;
    var count = handed ? (merged ? merged + " merged · " : "") + handed + " handed off" : merged + " merged";
    add(cell, ticks, el("span", "line-count", count));
    return cell;
  }

  /**
   * The Lines list: a row per line, in plan order, under each group's quiet label when the plan declares groups. A row
   * is its mark, which picks the line to trace it alone on the map; its number and title, with its key and repository
   * under them; its stories; and its state, with a reason under it. The whole row opens the line's page.
   */
  function drawLines(doc) {
    var section = el("section", "chapter program-lines-chapter");
    section.id = "lines";
    var repositories = doc.lines.map(function (line) { return repositoryOf(doc, line); })
      .filter(function (name, at, all) { return name && all.indexOf(name) === at; }).length;
    var head = add(el("div", "program-lines-head"), el("h2", "program-section-title", "Lines"),
      el("span", "program-lines-count", plural(doc.lines.length, "epic", "epics") +
        (repositories ? " · " + plural(repositories, "repository", "repositories") : "")));
    var inner = add(el("div", "inner"), head);
    var now = picked.get();
    var grouped = doc.lines.some(function (line) { return typeof line.group === "string" && line.group; });
    // The plan's groups in the order it first names them, each holding its rows in plan order.
    var groups = [], byName = {};
    doc.lines.forEach(function (line) {
      var name = grouped && typeof line.group === "string" && line.group ? line.group : "";
      if (!Object.prototype.hasOwnProperty.call(byName, name)) { byName[name] = { name: name, lines: [] }; groups.push(byName[name]); }
      byName[name].lines.push(line);
    });
    groups.forEach(function (group) {
      var rows = el("ol", "program-lines");
      group.lines.forEach(function (line) { rows.appendChild(drawRow(doc, line, now)); });
      if (!grouped) { add(inner, rows); return; }
      var block = el("div", "program-group");
      block.setAttribute("data-group", group.name);
      add(inner, add(block, group.name ? el("p", "program-group-label", group.name) : null, rows));
    });
    if (list(doc.warnings).length) {
      var warned = el("ul", "program-warnings");
      doc.warnings.forEach(function (warning) { warned.appendChild(el("li", null, warning)); });
      add(inner, warned);
    }
    return add(section, inner);
  }
  function drawRow(doc, line, now) {
    var row = el("li", "program-line" + (rowTrouble(line) ? " " + rowTrouble(line) : "") + (now === line.row ? " picked" : "") +
      (PLAN_STATES[line.state] === true ? " plan" : ""));
    row.id = "line-" + line.row;
    row.setAttribute("data-row", String(line.row));
    row.setAttribute("data-state", line.state);
    row.style.setProperty("--line", lineColour(line));
    var pick = el("button", "line-pick");
    pick.type = "button";
    pick.setAttribute("data-key", page.key("pick", line.key || "row-" + line.row));
    pick.setAttribute("aria-pressed", String(now === line.row));
    pick.setAttribute("aria-label", (now === line.row ? "Show every line" : "Show line " + line.row + " alone") + ": " + nameOf(line));
    pick.appendChild(listMark(markOf(line)));
    pick.addEventListener("click", function () {
      picked.set(picked.get() === line.row ? null : line.row);
      page.redraw(draw, "reader");
    });
    var link = linkOf(line);
    var opens = drawnOf(line).opens;
    var title = link ? el("a", "line-open line-title", line.title) : el("span", "line-title", line.title);
    if (link) {
      title.setAttribute("href", link);
      title.setAttribute("data-key", page.key("open", line.key || "row-" + line.row));
      title.setAttribute("title", { live: "Open its live view", preview: "Open its plan preview", hosted: "Open its hosted page" }[opens] || "Open it");
      row.classList.add("opens");
    }
    var repository = repositoryOf(doc, line);
    var who = [line.key || "No key yet"].concat(repository ? [repository] : []).join(" · ");
    var name = add(el("div", "line-name-cell"), add(el("span", "line-name"), el("span", "line-number", String(line.row)), "\u00a0 ", title),
      el("span", line.key ? "line-key" : "line-key line-note", who));
    var state = stateOf(doc, line);
    var facts = add(el("div", "line-facts " + state.tone), el("span", "line-state", state.words),
      state.reason ? el("span", "line-reason", state.reason) : null);
    add(row, pick, name, storiesOf(line), facts);
    return row;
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
    // The program's sentence stands in the heading, in the display face, only while a line needs you, its lead in the
    // held colour; otherwise it says where the program is, in the strip.
    var headline = null;
    var asks = doc.program.state === "Needs you" ? /^(Line \d+ needs you:)\s*(.*)$/.exec(doc.program.headline) : null;
    if (doc.program.state === "Needs you") {
      headline = el("p", "program-headline");
      if (asks) { add(headline, el("span", "program-headline-ask", asks[1]), " " + asks[2]); }
      else { headline.textContent = doc.program.headline; }
    }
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
    // A map wider than the page opens at its stations, where the lines converge, and keeps the reader's place after.
    page.sideways("program-map", held);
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
