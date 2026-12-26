// The program hub: every delivery under a program plan as one network map. Each member is a line in its lane colour
// with its stories as stops; a line cut from another branches off it; lines converge on each QA station and then main.
// A mark's shape is its line's state, and colour is spent only on trouble: Needs you and Waiting. Under the program's
// name, how many lines have closed above it, the attention list: every decision only the operator makes, then the
// parties lines wait on, longest wait first. Then the map, and the Lines list, grouped as the plan declares, one phrase
// per line, closed lines folded; each row opens that delivery's live view, its plan preview or its hosted page. Built on
// the page controller: location, focus and redraws are page.js's, as are the corner's theme switch and Go to.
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
  var PLAN_STATES = { Proposed: true, Planning: true, Ready: true };
  var CLOSED_STATES = ["Closed", "Ended", "In QA", "On main"];
  // A line whose record hasn't closed, in one of its states; Running is an earlier build's word for all of them.
  var RUNNING = { "Needs you": true, Waiting: true, Merging: true, "In review": true, Building: true, Idle: true, Running: true };
  // A mark's shape for each state: the state sheet's marks, drawn in ink.
  var SHAPES = { "On main": "main", "In QA": "station", Ended: "ended", Closed: "closed",
    Ready: "ready", Planning: "planning", Proposed: "proposed" };
  // The parties shown before "N more people", and the line chips an attention row shows before "+N".
  var PEOPLE = 5, CHIPS = 3;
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
    return isObject(doc) && doc.schemaVersion === "delivery-program/1" && isObject(doc.program) && Array.isArray(doc.lines) ? doc : null;
  }
  // `heard` is when the local hub last heard from any member, as it read their records for this page.
  var shown = { doc: readable(read("delivery-program")), lines: read("program-lines") || {}, heard: read("program-heard"),
    machine: read("delivery-machine") };
  if (!isObject(shown.lines)) { shown.lines = {}; }

  /** A line's colour is its row's lane colour, six of them repeating, so no line moving changes another's colour. The
   * number, not the colour, identifies a line. */
  function colour(row) { return "var(--l" + (((Number(row) || 1) - 1) % 6 + 1) + ")"; }
  function running(line) { return RUNNING[line.state] === true; }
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
  /** [closed lines, lines]: the program's own count, else counted from its lines, as a cut an older watcher sent. */
  function closedOf(doc) {
    var said = doc.program.closed;
    if (Array.isArray(said) && said.length === 2 && said.every(function (n) { return typeof n === "number"; })) { return said; }
    return [doc.lines.filter(function (line) { return CLOSED_STATES.indexOf(line.state) >= 0; }).length, doc.lines.length];
  }
  function nameOf(line) { return line.key ? line.key + ": " + line.title : line.title; }
  /** A line's trouble: Needs you (held) or Waiting (wait), as its one state says; an earlier build's flags say it too. */
  function trouble(line) {
    var flags = list(line.flags);
    if (line.state === "Needs you" || flags.indexOf("Needs you") >= 0) { return "held"; }
    return line.state === "Waiting" || (line.state === "Running" && flags.indexOf("Waiting") >= 0) ? "wait" : null;
  }
  /** A closed line whose ship pull request is still open: it runs on, dotted, toward QA. */
  function shipOpen(line) { return CLOSED_STATES.indexOf(line.state) >= 0 && isObject(line.release) && line.release.waiting === true; }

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
      if (running(line)) {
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
      var waiting = lines.filter(shipOpen);
      if (waiting.length) {
        var moving = lines.filter(function (line) { return running(line) || waiting.indexOf(line) >= 0; });
        var runningLine = moving.filter(running)[0];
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
    if (PLAN_STATES[line.state] === true) {
      var after = list(line.dependsOn).length ? " · depends on " + line.dependsOn.join(", ") : "";
      return (line.key ? line.key + " · " : "") + (line.state === "Proposed" ? "not planned" : line.state.toLowerCase()) + after;
    }
    var said = [key];
    if (running(line)) { said.push(stops[0] + " of " + stops[1]); }
    else { said.push(plural(stops[1], "story", "stories")); var span = spanOf(held.stops); if (span) { said.push(span); } }
    if (trouble(line) === "held") { said.push("needs you"); }
    else if (trouble(line) === "wait") { said.push("waiting"); }
    else if (shipOpen(line)) { said.push("ship pull request open"); }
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
    var live = running(line);
    var lit = live ? held.markAt - MARK_GAP : held.end;
    add(group, svg("path", { "class": "map-track" + (planned ? " dashed" : ""), d: lead + lineTo(lit, held.across) }));
    if (live && held.markAt + MARK_GAP < held.end) {
      add(group, svg("path", { "class": "map-rest", d: moveTo(held.markAt + MARK_GAP, held.across) + lineTo(held.end, held.across) }));
    }
    var station = null, into = null;
    if (line.state === "In QA") {
      var branch = isObject(line.release) && line.release.branch ? line.release.branch : "QA";
      station = shape.stations.filter(function (one) { return one.branch === branch; })[0];
      into = station ? [station.along, station.across, 11] : null;
    } else if (line.state === "On main") {
      into = [shape.main.along, shape.main.across, 10];
    } else if (shipOpen(line) && shape.stations.length) {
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
    var end = at(live ? held.markAt : held.end, held.across);
    var shapeName = live ? "live" : SHAPES[line.state] || "proposed";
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

  /*
   * The hub's clock, by the line map's rule: a wait or a quiet spell is measured to the reader's clock while the hub is
   * current, and to its last update once nothing was heard for ninety minutes. The report's own age keeps the reader's
   * clock. A finished program isn't expected to update.
   */
  var STALE_MS = 90 * 60000;
  // Whether the hub was last drawn with its clocks stopped.
  var clockStopped = false;
  /**
   * When the hub last heard anything: its cut, the latest any member was heard from or, hosted, its publisher's last
   * confirmation; NaN when nothing says. The cut alone can be old on a current local hub, which draws every member's
   * record afresh from a program document rebuilt only when one of them changes.
   */
  function lastUpdate(doc) {
    var host = globalThis.deliveryProgramHosted;
    var confirmed = isObject(host) && typeof host.confirmedAt === "function" ? host.confirmedAt() : null;
    var times = [Date.parse(doc.updated), typeof shown.heard === "string" ? Date.parse(shown.heard) : NaN, typeof confirmed === "number" ? confirmed : NaN].filter(function (time) { return !isNaN(time); });
    return times.length ? Math.min(Date.now(), Math.max.apply(null, times)) : NaN;
  }
  function outOfDate(doc) { return doc.program.state !== "Complete" && Date.now() - lastUpdate(doc) > STALE_MS; }
  /** Redraws a hub that has turned stale, or current again, since it was drawn; true when it did. */
  function clockTurned() {
    if (!shown.doc || outOfDate(shown.doc) === clockStopped) { return false; }
    page.redraw(draw, "tick");
    return true;
  }
  function pageNow() { return shown.doc && outOfDate(shown.doc) ? lastUpdate(shown.doc) : Date.now(); }

  /** How long ago a time was, as the attention list says it: "12 min", "9 h", "4 d"; null without a time. */
  function ageOf(stamp, now) {
    if (typeof stamp !== "string") { return null; }
    var at = Date.parse(stamp);
    if (isNaN(at)) { return null; }
    var minutes = Math.max(0, Math.floor((now - at) / 60000));
    if (minutes < 60) { return minutes + " min"; }
    if (minutes < 48 * 60) { return Math.floor(minutes / 60) + " h"; }
    return Math.floor(minutes / (24 * 60)) + " d";
  }
  /** A time's hour and minute, UTC, as a health mark says it: "14:02". */
  function clockOf(stamp) {
    var at = Date.parse(stamp);
    if (typeof stamp !== "string" || isNaN(at)) { return null; }
    var date = new Date(at), two = function (n) { return (n < 10 ? "0" : "") + n; };
    return two(date.getUTCHours()) + ":" + two(date.getUTCMinutes());
  }

  /**
   * The program's attention list, or null for a cut an older watcher sent, which has none: `needs`, every decision
   * only the operator makes, and `waiting`, one row per named party, longest wait first. Each row has an id the
   * page's focus keeps across re-reads while the row is still there.
   */
  function attentionOf(doc) {
    var said = doc.program.attention;
    if (!isObject(said)) { return null; }
    var rows = function (value) {
      return list(value).filter(function (n) { return typeof n === "number"; });
    };
    var members = new Map(doc.lines.map(function (line) { return [line.row, line.key || line.row]; }));
    var needs = list(said.needs).filter(function (need) { return isObject(need) && typeof need.text === "string"; })
      .map(function (need) {
        var targets = rows(need.rows);
        // Keep the displayed order, but preserve keyboard focus when members move.
        var ids = targets.map(function (n) { return members.get(n) || n; }).sort();
        return { id: JSON.stringify([ids, need.kind, need.text]), kind: "held",
          what: need.text, rows: targets, since: need.since };
      });
    var waiting = list(said.waiting).filter(function (row) { return isObject(row) && typeof row.party === "string"; })
      .map(function (row) { return { id: "party:" + row.party, kind: "wait", what: row.party, rows: rows(row.rows),
        since: row.since }; });
    // A legacy report has no public question identifier. Occurrence keys are
    // only for keyboard focus. Never infer settlement or merge identical asks.
    var occurrences = new Map();
    needs.forEach(function (need) {
      var occurrence = occurrences.get(need.id) || 0;
      occurrences.set(need.id, occurrence + 1);
      need.id += ":" + occurrence;
    });
    return { needs: needs, waiting: waiting };
  }
  var focus = page.state("program:focus");
  var people = page.state("program:people");
  var opened = page.state("program:folds");
  /** The attention row the reader focused, while it is still on the list; null otherwise. */
  function focusedRow(doc) {
    var said = attentionOf(doc), now = focus.get();
    if (!said || typeof now !== "string") { return null; }
    return said.needs.concat(said.waiting).filter(function (row) { return row.id === now; })[0] || null;
  }
  /** The rows to bring forward: the focused attention row's lines, else the line picked from the list, else none. */
  function highlighted(doc) {
    var row = focusedRow(doc);
    if (row) { return row.rows; }
    var now = picked.get();
    return doc.lines.some(function (line) { return line.row === now; }) ? [now] : null;
  }
  function chip(row) {
    var one = el("span", "chip", String(row));
    one.style.setProperty("--c", colour(row));
    return one;
  }
  // A fresh hub can still be reading an old member. Show both ages. Never echo private read errors.
  function coverageOf(doc, ordered) {
    var summary = doc.program.membership;
    var members = doc.lines.filter(function (line) { return line.member || line.key; });
    function marked(line, kind) {
      return list(line.marks).some(function (mark) { return isObject(mark) && mark.kind === kind; });
    }
    var outside = members.filter(function (line) { return line.listed === false || marked(line, "unlisted"); }).length;
    var listed = members.length - outside;
    var parts = [];
    if (outside) { parts.push(outside + " outside the plan"); }
    function ago(stamp) {
      var age = ageOf(stamp, Date.now());
      return age === "0 min" ? "just now" : age ? age + " ago" : "age unknown";
    }
    var times = ["Report " + ago(doc.updated)];
    var verified = false;
    if (isObject(summary)) {
      var missing = members.filter(function (line) { return marked(line, "unfound"); }).length;
      var stale = members.filter(function (line) { return marked(line, "stale"); }).length;
      var failures = list(summary.problems).length;
      if (missing) { parts.push(missing + " not found"); }
      if (stale) { parts.push(stale + " stale"); }
      if (failures) { parts.push(plural(failures, "failed read", "failed reads")); }
      var active = members.some(running);
      // Match the producer's one-hour stale threshold even when the browser keeps a previous report.
      var fresh = function (stamp) {
        if (typeof stamp !== "string") { return false; }
        var age = Date.now() - Date.parse(stamp);
        return age >= 0 && age <= 3600000;
      };
      verified = ordered && fresh(doc.updated) && summary.complete === true && listed > 0 &&
        summary.listed === listed && !outside && !missing && !stale && !failures &&
        summary.unlisted === 0 && summary.unfound === 0 && summary.stale === 0 && Array.isArray(summary.problems) &&
        (active ? fresh(summary.oldest) : summary.oldest === null);
      if (active) { times.push("Oldest update " + ago(summary.oldest)); }
    } else {
      var absent = members.filter(function (line) { return !line.stops; }).length;
      if (absent) { parts.push(absent + " without a record"); }
    }
    if (outOfDate(doc)) { times.push("may be out of date"); }
    return { verified: verified, title: listed + " listed · " + (verified ? "All accounted for" : "Coverage unverified"),
      detail: parts.join(" · "), ages: times.join(" · ") };
  }

  /**
   * The attention list, above the map and the Lines: every Needs you row, then at most five Waiting on rows, longest
   * wait first, and "N more people", which shows the rest. A row names what needs deciding or whom lines wait on, then
   * up to three of its lines as numbered chips in their colours and "+N", then how long it has waited. Clicking a row
   * brings its lines forward and fades the rest; clicking it again clears that.
   */
  var lastAttention, refreshCoverage;
  function drawAttention(doc, progress) {
    refreshCoverage = null;
    var said = attentionOf(doc);
    if (!said) { return el("p", "program-coverage", "Coverage unverified · Counts cover this report only."); }
    var box = el("section", "program-attention");
    var shared = Boolean(globalThis.deliveryProgramHosted);
    box.setAttribute("aria-label", "Decisions and outside waits");
    box.tabIndex = -1;
    var identity = JSON.stringify([location.pathname, doc.schemaVersion, doc.program.plan, doc.program.folder, doc.program.default]);
    var published = Date.parse(doc.updated);
    var older = lastAttention && lastAttention.identity === identity && published < lastAttention.published;
    var coverage = el("p", "program-coverage program-membership");
    var total = progress.textContent;
    refreshCoverage = function () {
      var text = coverageOf(doc, doc.program.plan && !older);
      // Older viewers supplied only the counts in their report. Never present a partial roster as a total.
      var legacy = doc.program.membership === undefined;
      progress.textContent = text.verified || legacy ? total : "Partial report";
      if (legacy) { text.detail = [text.detail, "Counts cover this report only"].filter(Boolean).join(" · "); }
      coverage.replaceChildren(el("strong", "", text.title), " ", el("span", "", text.ages));
      if (text.detail) { coverage.appendChild(el("span", "membership-gaps", text.detail)); }
    };
    refreshCoverage();
    box.appendChild(coverage);
    if (doc.program.plan && Number.isFinite(published)) {
      if (older) {
        box.appendChild(el("p", "attention-none",
          "Older report · Decision status unknown. Refresh the program or check the member reports."));
        return box;
      }
      lastAttention = { identity: identity, published: published };
    } else {
      box.appendChild(el("p", "attention-none", "Report order unknown. Check each decision with the member."));
    }
    if (!said.needs.length && !said.waiting.length) {
      box.appendChild(el("p", "attention-none", "No decisions or outside waits reported."));
      return box;
    }
    var all = people.get() === true;
    if (said.needs.length) {
      box.appendChild(el("p", "program-coverage",
        "Reports can repeat a decision. Confirm open decisions in the member report."));
    }
    var listed = all ? said.waiting : said.waiting.slice(0, PEOPLE);
    var now = focusedRow(doc);
    var rowsOf = function (rows, label) {
      rows.forEach(function (row, index) {
        var button = el("button", "attention-row" + (now && now.id === row.id ? " on" : ""));
        button.type = "button";
        button.setAttribute("data-key", page.key("attention", row.id));
        button.setAttribute("data-kind", row.kind);
        button.setAttribute("data-rows", row.rows.join(","));
        button.setAttribute("aria-pressed", String(Boolean(now && now.id === row.id)));
        var chips = add(el("span", "attention-lines"));
        row.rows.slice(0, CHIPS).forEach(function (n) { chips.appendChild(chip(n)); });
        if (row.rows.length > CHIPS) { chips.appendChild(el("span", "attention-more", "+" + (row.rows.length - CHIPS))); }
        var age = el("span", "attention-age", ageOf(row.since, pageNow()) || "");
        age.title = (row.kind === "held" ? "Decision age" : "Wait age") + (age.textContent ? "" : " unknown");
        chips.appendChild(age);
        add(button, el("span", "attention-kind " + row.kind + (index ? " cont" : ""), index ? "·" : label),
          el("span", "attention-what", row.what), chips);
        button.addEventListener("click", function () {
          focus.set(focus.get() === row.id ? null : row.id);
          page.redraw(draw, "reader");
        });
        box.appendChild(button);
        if (row.kind === "held") {
          var routes = el("div", "program-routes");
          row.rows.forEach(function (n) {
            var line = doc.lines.find(function (item) { return item.row === n; });
            var href = line && (!shared || drawnOf(line).opens === "hosted") && linkOf(line);
            var route = el(href ? "a" : "span", "", (line && line.key || "Line " + n) +
              (href ? " · Open report" : " · Link unavailable"));
            if (href) {
              route.href = href;
              route.setAttribute("data-key", page.key("route", JSON.stringify([row.id, line.key || n])));
            }
            routes.appendChild(route);
          });
          box.appendChild(routes);
        }
      });
    };
    rowsOf(said.needs, shared ? "Decision" : "Needs you");
    rowsOf(listed, "Waiting on");
    if (said.waiting.length > PEOPLE) {
      var more = el("button", "attention-toggle", all ? "Show fewer" : plural(said.waiting.length - PEOPLE, "more person", "more people"));
      more.type = "button";
      more.setAttribute("data-key", page.key("program", "parties"));
      more.setAttribute("aria-expanded", String(all));
      more.addEventListener("click", function () { people.set(!all); page.redraw(draw, "reader"); });
      box.appendChild(add(el("div", "attention-foot"), more));
    }
    return box;
  }

  // The plan files a readiness line names before "and N more".
  var RESOLVED = 5;
  var READY_SAID = { ready: "yes", failing: "no", stale: "out of date", unchecked: "not checked yet" };
  /** What failed, as a readiness item says it: a conflicting file, a build and its error's last line, or the suite. */
  function readyItemOf(item) {
    var why = typeof item.why === "string" && item.why ? ": " + item.why : "";
    if (item.kind === "conflict") { return "conflict in " + item.name; }
    if (item.kind === "build") { return "build " + item.name + " failed" + why; }
    return "the full suite failed" + why;
  }
  /**
   * Whether the program's integration base is ready for release, under the attention list: "Ready for release: yes",
   * "no" with each failing item under it, "out of date, checked <when>" or "not checked yet", always in full, never a
   * bare "Ready". It names the base it checked and how far behind the default branch it is, and the plan files the
   * check resolved to their home's side. A document without readiness draws nothing.
   */
  function drawReadiness(doc) {
    var said = doc.program.ready;
    if (!isObject(said) || !Object.prototype.hasOwnProperty.call(READY_SAID, said.state)) { return null; }
    var box = el("section", "program-ready program-ready-" + said.state);
    box.setAttribute("aria-label", "Ready for release");
    box.setAttribute("data-state", said.state);
    var at = typeof said.at === "string" && said.at ? when(said.at) : null;
    var head = READY_SAID[said.state] + (said.state === "stale" && at ? ", checked " + at : "");
    var line = add(el("p", "program-ready-line"), el("span", "program-ready-said", "Ready for release: " + head));
    if (said.state !== "unchecked" && typeof said.base === "string" && said.base) {
      var behind = typeof said.behind === "number" && said.behind > 0 ? Math.floor(said.behind) : 0;
      var onto = typeof said["default"] === "string" && said["default"] ? said["default"] : "the default branch";
      var base = behind ? said.base + " is " + plural(behind, "commit", "commits") + " behind " + onto
        : said.base + ", merged with " + onto;
      line.appendChild(el("span", "program-ready-base", base + (said.state !== "stale" && at ? " · checked " + at : "")));
    }
    box.appendChild(line);
    var items = list(said.items).filter(function (item) { return isObject(item) && typeof item.name === "string"; });
    if (items.length) {
      var listed = el("ul", "program-ready-items");
      items.forEach(function (item) {
        var row = el("li", "program-ready-item", readyItemOf(item));
        row.setAttribute("data-kind", String(item.kind));
        listed.appendChild(row);
      });
      box.appendChild(listed);
    }
    var resolved = list(said.resolved).filter(function (path) { return typeof path === "string" && path; });
    if (resolved.length) {
      box.appendChild(el("p", "program-ready-resolved", "Plan files resolved to their home's side: " +
        resolved.slice(0, RESOLVED).join(", ") + (resolved.length > RESOLVED ? " and " + (resolved.length - RESOLVED) + " more" : "")));
    }
    return box;
  }

  /** The repository a line delivers from: its own, for a member from another repository, else the program's. */
  function repositoryOf(doc, line) {
    return typeof line.repository === "string" && line.repository ? line.repository
      : typeof doc.program.repository === "string" && doc.program.repository ? doc.program.repository : null;
  }
  /**
   * A row's mark in the Lines list: an ink dot when closed (a square when ended), a ring when running, in the wait
   * colour while waiting and the held colour while it needs you, and a dashed edge ring while plan-side.
   */
  function markOf(line) {
    var held = trouble(line);
    if (held) { return held; }
    if (running(line)) { return "live"; }
    if (PLAN_STATES[line.state] === true) { return "plan"; }
    return line.state === "Ended" ? "ended" : "closed";
  }
  function listMark(shape) {
    var mark = svg("svg", { "class": "line-mark " + shape, width: 16, height: 16, viewBox: "-8 -8 16 16",
      "aria-hidden": "true", "data-shape": shape });
    if (shape === "closed") { add(mark, svg("circle", { "class": "fill", r: 5 })); }
    else if (shape === "ended") { add(mark, svg("rect", { "class": "fill", x: -4.5, y: -4.5, width: 9, height: 9, rx: 1.5 })); }
    else if (shape === "plan") { add(mark, svg("circle", { "class": "ring", r: 5 })); }
    else { add(mark, svg("circle", { "class": "ring", r: 4.5 })); }
    return mark;
  }
  /**
   * A line's one phrase, with its tone: what it is doing ("Building", "In review", "Merging", "Idle"), whom it waits on
   * ("Waiting on Finance", "Waiting on 2 people"), "Needs you", how it closed, or how far its plan has come.
   */
  function phraseOf(line) {
    var whom = list(line.waitingOn).filter(function (who) { return typeof who === "string" && who; });
    if (trouble(line) === "held") { return { words: "Needs you", tone: "held" }; }
    if (line.state === "Waiting" || trouble(line) === "wait") {
      return { words: whom.length > 1 ? "Waiting on " + whom.length + " people" : whom.length ? "Waiting on " + whom[0] : "Waiting",
        tone: "wait" };
    }
    if (line.state === "Idle") { return { words: "No story activity reported", tone: "off" }; }
    if (running(line)) { return { words: line.state, tone: "run" }; }
    if (CLOSED_STATES.indexOf(line.state) >= 0) { return { words: line.state, tone: "off" }; }
    if (line.state === "Ready") { return { words: "Plan reviewed", tone: "off" }; }
    return { words: line.state === "Proposed" ? "Not planned" : line.state, tone: "off" };
  }
  /**
   * A closed line's phrase while its release still waits on a party, "Closed · waiting on Finance", with the wait tone;
   * null for any other line, which phraseOf words.
   */
  function releaseWaitOf(line) {
    var whom = list(line.waitingOn).filter(function (who) { return typeof who === "string" && who; });
    if (CLOSED_STATES.indexOf(line.state) < 0 || line.state === "On main" || !whom.length) { return null; }
    return { words: line.state + " · waiting on " + (whom.length > 1 ? whom.length + " people" : whom[0]), tone: "wait" };
  }
  /**
   * The lanes' runs going on a line, a phrase each: "APP-12 checking before hand-off · 31 of 52 · 1 failed · on
   * tests.test_pay". A run on another machine has no count. On a stopped page each was running when last updated.
   */
  function runsOf(line) {
    if (!running(line)) { return []; }
    return list(drawnOf(line).runs).filter(function (run) { return isObject(run) && typeof run.story === "string"; }).map(function (run) {
      var parts = [run.story + (run.kind === "gate" ? " running the gates" : " checking before hand-off")];
      if (typeof run.done === "number" && typeof run.total === "number") { parts.push(run.done + " of " + run.total); }
      if (run.failed > 0) { parts.push(run.failed + " failed"); }
      if (typeof run.waiting === "string") { parts.push("waiting for room on the machine for " + run.waiting); }
      else if (typeof run.check === "string") { parts.push("on " + run.check); }
      if (clockStopped) { parts.push("running when last updated"); }
      return { words: parts.join(" · "), failing: run.failed > 0 };
    });
  }
  /** A closed line's follow-up in words, "follow-up PH-9: 1 of 2 merged", ", stopped" when one stopped; else null. */
  function followUpOf(line) {
    var follow = line.followUp;
    if (CLOSED_STATES.indexOf(line.state) < 0 || !isObject(follow) || typeof follow.key !== "string") { return null; }
    return "follow-up " + follow.key + ": " + follow.merged + " of " + follow.total + " merged" +
      (follow.state === "stopped" ? ", stopped" : "");
  }
  /** A page mark for a page that couldn't be read, `unread-card: …` or `unread-copy: …`, in words; null for another. */
  function unreadPage(mark) {
    var said = /^unread-(card|copy): (.+)$/.exec(typeof mark.why === "string" ? mark.why : "");
    if (!said) { return null; }
    var from = clockOf(mark.since) ? " from " + when(mark.since) : "";
    return "page couldn't be read (" + said[2] + "), so this is " + (said[1] === "card" ? "its card" : "an earlier copy") + from;
  }
  /**
   * A line's health marks as faint words after its key: "lead not listening", "stale since 14:02", "quiet 7 h", "page
   * out of date since 14:02", or, for a member whose page couldn't be read, why and what its row stands on instead:
   * "page couldn't be read (answered 403), so this is its card from 25 Dec 14:02 UTC". A closed line says only its page mark, while its final cut isn't published.
   */
  function healthOf(line) {
    var marks = list(line.marks).filter(isObject);
    if (!running(line)) {
      // A closed line carries only its page mark; a plan-side one only unfound, a member not seen yet. A line no Epics
      // row names says so whatever its state.
      var kept = CLOSED_STATES.indexOf(line.state) >= 0 ? "page" : "unfound";
      marks = marks.filter(function (mark) { return mark.kind === kept || mark.kind === "unlisted"; });
    }
    return marks.map(function (mark) {
      if (mark.kind === "page" && unreadPage(mark)) { return unreadPage(mark); }
      if (mark.kind === "page") { var out = clockOf(mark.since); return out ? "page out of date since " + out : "page out of date"; }
      if (mark.kind === "unfound") { return typeof mark.why === "string" && mark.why ? "Not found: " + mark.why : "Not found"; }
      if (mark.kind === "unlisted") {
        return typeof mark.why === "string" && mark.why ? "Not in the Epics table: " + mark.why : "Not in the Epics table";
      }
      if (mark.kind === "listener") { return "lead not listening"; }
      if (mark.kind === "stale") { var at = clockOf(mark.since); return at ? "stale since " + at : "stale"; }
      if (mark.kind === "quiet") {
        var since = Date.parse(mark.since);
        return isNaN(since) ? "quiet" : "quiet " + Math.max(0, Math.floor((pageNow() - since) / 3600000)) + " h";
      }
      return null;
    }).filter(Boolean);
  }
  /**
   * A row's stories as thick ticks in its line's colour, as the map draws them: solid once merged, faint while handed
   * off, a short edge tick while still to come; and one mono count under them: "3 of 5", "5 merged" once closed, or
   * "after 4, 9" for a line with no story started yet that comes after others.
   */
  function storiesOf(line) {
    var cell = el("div", "line-stories");
    if (PLAN_STATES[line.state] === true) {
      var after = list(line.dependsOn);
      add(cell, el("span", "line-count", after.length ? "after " + after.join(", ") : ""));
      return cell;
    }
    var stories = stopsOf(line);
    var ticks = el("span", "line-ticks");
    ticks.setAttribute("aria-hidden", "true");
    stories.forEach(function (story) {
      ticks.appendChild(el("span", "tick " + (story.landed ? "merged" : story.handed === true ? "handed" : "todo")));
    });
    var merged = stories.filter(function (story) { return story.landed; }).length;
    // A line not closed with no story yet says what it comes after, as a plan-side line does.
    var after = !stories.length && CLOSED_STATES.indexOf(line.state) < 0 && list(line.dependsOn).length
      ? "after " + line.dependsOn.join(", ") : null;
    add(cell, ticks, el("span", "line-count", after || (CLOSED_STATES.indexOf(line.state) >= 0 ? merged + " merged"
      : merged + " of " + stories.length)));
    return cell;
  }

  /**
   * The Lines list: a row per line, in plan order, under each group's quiet label and its "N of M closed" when the plan
   * declares groups. Two or more closed lines in a group, or in the flat list, fold into one row that names them and
   * shows them; one closed line stays a line. A row is its mark, which picks the line to trace it alone on the map; its
   * number and title, with its key, repository and health marks under them; its stories; and its one phrase. The whole
   * row opens the line's page.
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
    var lit = highlighted(doc);
    var now = picked.get();
    var grouped = doc.lines.some(function (line) { return typeof line.group === "string" && line.group; });
    // The plan's groups in the order it first names them, each holding its rows in plan order.
    var groups = [], byName = {};
    doc.lines.forEach(function (line) {
      var name = grouped && typeof line.group === "string" && line.group ? line.group : "";
      if (!Object.prototype.hasOwnProperty.call(byName, name)) { byName[name] = { name: name, lines: [] }; groups.push(byName[name]); }
      byName[name].lines.push(line);
    });
    var open = list(opened.get());
    groups.forEach(function (group) {
      var rows = el("ol", "program-lines");
      var closed = group.lines.filter(function (line) { return CLOSED_STATES.indexOf(line.state) >= 0; });
      var folds = closed.length > 1;
      var shows = !folds || open.indexOf(group.name) >= 0 || (lit && closed.some(function (line) { return lit.indexOf(line.row) >= 0; }));
      group.lines.forEach(function (line) {
        if (!folds || closed.indexOf(line) < 0) { rows.appendChild(drawRow(doc, line, now)); }
      });
      if (folds && shows) { closed.forEach(function (line) { rows.appendChild(drawRow(doc, line, now)); }); }
      if (folds && !shows) { rows.appendChild(drawFold(group, closed)); }
      if (!grouped) { add(inner, rows); return; }
      var block = el("div", "program-group");
      block.setAttribute("data-group", group.name);
      var label = add(el("p", "program-group-label"), el("span", "program-group-name", group.name),
        el("span", "program-group-closed", closed.length + " of " + group.lines.length + " closed"));
      add(inner, add(block, label, rows));
    });
    if (list(doc.warnings).length) {
      var warned = el("ul", "program-warnings");
      doc.warnings.forEach(function (warning) { warned.appendChild(el("li", null, warning)); });
      add(inner, warned);
    }
    return add(section, inner);
  }
  /** Closed lines folded into one row: "4 closed · 1, 4, 5, 7", and a button that shows them. */
  function drawFold(group, closed) {
    var row = el("li", "program-fold");
    row.setAttribute("data-rows", closed.map(function (line) { return line.row; }).join(","));
    var show = el("button", "fold-show", "show");
    show.type = "button";
    show.setAttribute("aria-label", "Show the " + closed.length + " closed lines");
    show.addEventListener("click", function () {
      opened.set(list(opened.get()).concat([group.name]));
      page.redraw(draw, "reader");
    });
    add(row, listMark("closed"), el("span", "fold-said", closed.length + " closed · " +
      closed.map(function (line) { return line.row; }).join(", ")), show);
    return row;
  }
  function drawRow(doc, line, now) {
    var tone = trouble(line);
    var row = el("li", "program-line" + (tone ? " " + tone : "") + (now === line.row ? " picked" : "") +
      (PLAN_STATES[line.state] === true ? " plan" : ""));
    row.id = "line-" + line.row;
    row.setAttribute("data-row", String(line.row));
    row.setAttribute("data-state", line.state);
    row.style.setProperty("--line", lineColour(line));
    if (line.listed === false) { row.classList.add("mark-unlisted"); }
    var pick = el("button", "line-pick");
    pick.type = "button";
    pick.setAttribute("data-key", page.key("pick", line.key || "row-" + line.row));
    pick.setAttribute("aria-pressed", String(now === line.row));
    pick.setAttribute("aria-label", (now === line.row ? "Show every line" : "Show line " + line.row + " alone") + ": " + nameOf(line));
    pick.appendChild(listMark(markOf(line)));
    pick.addEventListener("click", function () {
      picked.set(picked.get() === line.row ? null : line.row);
      focus.set(null);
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
    var who = add(el("span", line.key ? "line-key" : "line-key line-note", [line.key || "No key yet"].concat(repository ? [repository] : []).join(" · ")));
    healthOf(line).forEach(function (words) { who.appendChild(el("span", "line-health", words)); });
    var follow = followUpOf(line);
    if (follow) { who.appendChild(el("span", "mark-follow-up", follow)); }
    var name = add(el("div", "line-name-cell"), add(el("span", "line-name"), el("span", "line-number", String(line.row)), "  ", title), who);
    runsOf(line).forEach(function (run) { name.appendChild(el("span", "line-run" + (run.failing ? " failing" : ""), run.words)); });
    var phrase = releaseWaitOf(line) || phraseOf(line);
    add(row, pick, name, storiesOf(line), add(el("div", "line-facts " + phrase.tone), el("span", "line-state", phrase.words)));
    return row;
  }

  // The machine's panel is the line map's, by the one script both load. A page without that script draws none.
  var machineDrawing = typeof machineView === "function"
    ? machineView({ now: function () { return pageNow() / 1000; }, stopped: function () { return clockStopped; }, own: "program" }) : null;
  /** The machine every line's work runs on, or null: none for an empty ledger, nor for a program with nothing left to run. */
  function drawMachine(doc) {
    if (!machineDrawing || !isObject(shown.machine) || doc.program.state === "Complete") { return null; }
    var section = el("section", "chapter chapter-machine"), inner = el("div", "inner");
    section.id = "machine";
    machineDrawing.panel(shown.machine).forEach(function (node) { inner.appendChild(node); });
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
    clockStopped = Boolean(doc) && outOfDate(doc);
    // The stylesheet takes the running lines' halo away while the clocks are stopped.
    if (clockStopped) { app.setAttribute("data-clock", "stopped"); } else { app.removeAttribute("data-clock"); }
    unpoint();
    if (!doc) {
      app.replaceChildren.apply(app, drawSkeleton());
      app.setAttribute("data-state", "absent");
      return;
    }
    var top = el("section", "chapter program-top");
    top.id = "program";
    // Over the program's name, how many of its lines have closed; under it the attention list. The headline and its note
    // stay in the document for older readers, and the page draws neither.
    var closed = closedOf(doc);
    var titled = titleParts(doc.program.name);
    var progress = el("p", "program-eyebrow", closed[0] + " of " + closed[1] + " closed");
    var inner = add(el("div", "inner"),
      progress,
      el("h1", "title program-name", titled.name),
      titled.tagline ? el("p", "program-tagline", titled.tagline) : null,
      drawAttention(doc, progress));
    add(inner, drawReadiness(doc));
    var held = add(el("div", "program-map-holder"), drawMap(doc), tip);
    add(inner, held);
    add(top, inner);
    var active = document.activeElement;
    var returning = active && active.closest(".program-attention") && active.getAttribute("data-key");
    app.replaceChildren.apply(app, [top, drawLines(doc), drawMachine(doc)].filter(Boolean));
    if (returning && !Array.from(app.querySelectorAll("[data-key]")).some(function (node) {
      return node.getAttribute("data-key") === returning;
    })) {
      (app.querySelector(".attention-row, .program-attention button") || app.querySelector(".program-attention") || app)
        .focus({ preventScroll: true });
    }
    // A map wider than the page opens at its stations, where the lines converge, and keeps the reader's place after.
    page.sideways("program-map", held);
    app.setAttribute("data-state", doc.program.state);
    // The focused attention row's lines, or the picked line, come forward on the map and in the list; the rest fade.
    var lit = highlighted(doc);
    app.classList.toggle("is-picked", Boolean(lit));
    Array.prototype.forEach.call(app.querySelectorAll(".map-line, .program-line"), function (node) {
      var hit = Boolean(lit) && lit.indexOf(Number(node.getAttribute("data-row"))) >= 0;
      node.classList.toggle("faded", Boolean(lit) && !hit);
      node.classList.toggle("hit", hit);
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
    if (app.querySelector("#machine")) {
      parts.push({ id: "part:machine", group: "This page", lead: "03", title: "The machine", keywords: ["machine", "slots", "load"], run: function () { page.go({ chapter: "machine" }, "turn"); } });
    }
    if (!doc) { return parts; }
    return parts.concat(doc.lines.filter(function (line) { return linkOf(line); }).map(function (line) {
      return { id: "line:" + line.row, group: "Deliveries", lead: String(line.row).padStart(2, "0"), title: nameOf(line),
        detail: (releaseWaitOf(line) || phraseOf(line)).words, keywords: [line.key || "", String(line.row)],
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
  page.start({ chapters: function () { return ["program", "lines", "machine"].filter(function (id) { return id !== "machine" || app.querySelector("#machine"); }); }, show: function () {}, layout: function () { return "scroll"; } });
  if (phone && typeof phone.addEventListener === "function") {
    phone.addEventListener("change", function () { page.redraw(draw, "width"); });
  }

  // Live: the live server's adapter tells the page of every push; the page reads itself again from its own address,
  // where the server draws the hub afresh, and redraws from what it then embeds. Opened as a file, it shows the hub as
  // it was drawn.
  // What the page holds, as the blocks it embeds: a re-read that finds the same draws nothing.
  function held(id) { var node = document.getElementById(id); return node ? node.textContent : ""; }
  var asking = false, again = false, lastRead = held("delivery-program") + "\n" + held("program-lines") + "\n" + held("delivery-machine");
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
      var machine = /<script type="application\/json" id="delivery-machine">([^<]*)<\/script>/.exec(text);
      var read = (found ? found[1] : "") + "\n" + (lines ? lines[1] : "") + "\n" + (machine ? machine[1] : "");
      // A member heard from again, with nothing it says changed, moves only the hub's last update.
      var heard = /<script type="application\/json" id="program-heard">([^<]*)<\/script>/.exec(text);
      try { heard = heard ? JSON.parse(heard[1]) : null; } catch (error) { heard = null; }
      if (read === lastRead) { shown.heard = heard; clockTurned(); return; }
      lastRead = read;
      var doc = null;
      try { doc = found ? readable(JSON.parse(found[1])) : null; } catch (error) { doc = null; }
      if (!doc) { return; }
      var drawn = {};
      try { drawn = lines ? JSON.parse(lines[1]) : {}; } catch (error) { drawn = {}; }
      try { machine = machine ? JSON.parse(machine[1]) : null; } catch (error) { machine = null; }
      shown = { doc: doc, lines: isObject(drawn) ? drawn : {}, heard: heard, machine: machine };
      app.setAttribute("data-source", "live");
      page.redraw(draw, "push");
    }).then(done, done);
  }
  // On the hosted hub the viewer hands the page each new cut, as the blocks it seeded the page with.
  var hosted = globalThis.deliveryProgramHosted;
  if (hosted && typeof hosted.subscribe === "function") {
    hosted.subscribe(function (doc, lines, machine) {
      var read = readable(doc);
      if (!read) { return; }
      shown = { doc: read, lines: isObject(lines) ? lines : {}, machine: machine };
      app.setAttribute("data-source", "hosted");
      page.redraw(draw, "push");
    });
  }
  var store = globalThis.deliveryStateStore;
  // The hosted viewer may receive no new cut while its evidence ages.
  setInterval(function () {
    if (!clockTurned() && refreshCoverage) { refreshCoverage(); }
  }, 60000);
  if (store && typeof store.subscribe === "function") {
    try { store.subscribe(reread); } catch (error) { /* the page shows what it embeds */ }
  }
  // Any member's record may move, not only the one this server serves: served at /program/<folder>, the page asks its
  // own address every few seconds, which answers 304 while program.json, every member's record and the minute stand.
  if (typeof location === "object" && location && /^\/program\/[^/]+\/?$/.test(location.pathname || "")) {
    setInterval(reread, 3000);
  }
}());
