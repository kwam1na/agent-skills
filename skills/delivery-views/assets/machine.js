// The machine, drawn the same on every page that shows it: the line map, the program hub and their hosted copies load
// this script after the page controller and before their own. One sentence on its slots, what runs now as a grid of
// them, its load and swap, who waits in the order they'll start, what frees the room next, and the last runs that
// stepped past the line; and, for a story whose claim waits or runs, the chip that says so. Every time is measured to
// the page's own now, so a page that may be out of date shows the machine as it was, says so, and foretells nothing.
//
// The block it draws is `render.read_machine_block`'s, or a hosted cut's, which names no machine and holds a claim that
// isn't the page's own as its slots alone: that one is "Another run", and nothing is said of when it ends.
var machineView = (function () {
  "use strict";
  // How long a wait is before it takes the wait colour: the limit past which the lead's own wait wakes it.
  var LONG_WAIT_SECONDS = 15 * 60;
  // Past this many slots a slot's column is too narrow to read, so each claim is a bar instead.
  var GRID_SLOTS = 16;
  // A claim narrower than this share of the grid shows its label and slots there, and all its words on a row under it.
  var NARROW_SHARE = 0.15;
  var NUMBER_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"];
  function el(tag, className, words) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (words !== undefined && words !== null) { node.textContent = String(words); }
    return node;
  }
  function add(parent) {
    for (var i = 1; i < arguments.length; i += 1) {
      var child = arguments[i];
      if (child === null || child === undefined) { continue; }
      parent.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return parent;
  }
  function isObject(value) { return value !== null && typeof value === "object" && !Array.isArray(value); }
  function list(value) { return Array.isArray(value) ? value : []; }
  function text(value) { return typeof value === "string" ? value : ""; }
  function seconds(at) { var time = typeof at === "string" ? Date.parse(at) : NaN; return isNaN(time) ? null : time / 1000; }
  function numberWord(count) { return count < NUMBER_WORDS.length ? NUMBER_WORDS[count] : String(count); }
  function spokenList(parts) { return parts.length < 2 ? parts.join("") : parts.slice(0, -1).join(", ") + " and " + parts[parts.length - 1]; }
  function ordinal(n) {
    var tens = n % 100, ending = tens >= 11 && tens <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th";
    return n + ending;
  }
  /** When a past run stepped past the line, to the reader's own clock: it is over, so its age keeps counting. */
  function ago(at) {
    var then = seconds(at);
    if (then === null) { return ""; }
    var minutes = Math.round((Date.now() / 1000 - then) / 60);
    if (minutes < 1) { return "just now"; }
    var said = function (count, unit) { return (count === 1 ? (unit === "hour" ? "an " : "a ") + unit : count + " " + unit + "s") + " ago"; };
    return minutes < 60 ? said(minutes, "minute") : minutes < 1440 ? said(Math.floor(minutes / 60), "hour") : said(Math.floor(minutes / 1440), "day");
  }
  /** A length of time in whole minutes, so words that are redrawn, not ticked, never show a second standing still. */
  function minutesOf(total) {
    if (total < 60) { return "under 1m"; }
    var minutes = Math.floor(total / 60), hours = Math.floor(minutes / 60);
    return minutes < 60 ? minutes + "m" : hours < 48 ? hours + "h" + (minutes % 60 ? " " + minutes % 60 + "m" : "") : Math.floor(hours / 24) + "d";
  }

  /**
   * The machine's drawing for one page. `host.now()` is the page's now in seconds, `host.stopped()` whether its clocks
   * are stopped, and `host.own` what the page calls its own: "delivery" or "program".
   */
  return function (host) {
    function slotsOf(claim) { return typeof claim.slots === "number" && claim.slots >= 1 ? claim.slots : 1; }
    function slotWords(n) { return n + (n === 1 ? " slot" : " slots"); }
    function countedSlots(claim) { var n = slotsOf(claim); return numberWord(n) + (n === 1 ? " slot" : " slots"); }
    /** Whether this is all a hosted page may hold of a claim: its own by its stories, any other by its slots. */
    function unnamed(claim) { return claim.label === undefined; }
    function storiesOf(claim) { return (Array.isArray(claim.stories) ? claim.stories : [claim.story]).map(text).filter(Boolean); }
    function labelOf(claim) {
      if (!unnamed(claim)) { return text(claim.label) || "An unnamed run"; }
      return claim.ours !== true ? "Another run" : storiesOf(claim).length ? spokenList(storiesOf(claim)) : "This " + host.own + "'s run";
    }
    function claimAge(at) { var then = seconds(at); return then === null ? null : Math.max(0, host.now() - then); }
    /** Whose a claim is: its delivery, its story when its label doesn't say it, and its repository; then what it takes. */
    function claimOwner(claim, takes) {
      if (unnamed(claim)) { return (claim.ours === true ? ["this " + host.own] : []).concat(takes).filter(Boolean).join(" · "); }
      var story = text(claim.story);
      return [text(claim.delivery) || "no delivery", story && labelOf(claim).indexOf(story) < 0 ? story : "", text(claim.repository)]
        .concat(takes).filter(Boolean).join(" · ");
    }
    function runningOwner(claim) { return claimOwner(claim, [slotWords(slotsOf(claim)), claim.exclusive === true ? "the whole machine to itself" : ""]); }
    /** How long a claim has run, and how long its kind usually takes, or that nobody said when it ends. */
    function claimTime(claim) {
      var words = timeWords(claim);
      return words === null ? null : el("div", "mc-time" + (seconds(claim.expectedEnd) === null ? " is-wait" : ""), words);
    }
    function timeWords(claim) {
      if (claim.expectedEnd === undefined) { return null; }
      var age = claimAge(claim.startedAt), end = seconds(claim.expectedEnd);
      var usual = typeof claim.usualSeconds === "number" ? claim.usualSeconds : end !== null && age !== null ? end - seconds(claim.startedAt) : null;
      var ends = end === null ? "no expected end" : usual !== null ? "usually " + minutesOf(usual) : "";
      return [age === null ? "start unknown" : "for " + minutesOf(age), ends].filter(Boolean).join(" · ");
    }
    function isAlone(claim) { return claim.exclusive === true; }
    function machineSentence(running, waiting, capacity, used) {
      var alone = running.some(isAlone);
      var are = host.stopped() ? " were " : " are ", is = host.stopped() ? " was " : " is ";
      var taken = alone ? "One run " + (host.stopped() ? "had" : "has") + " the whole machine to itself"
        : !used ? (capacity === 1 ? "The only slot" + is + "free" : "All " + capacity + " slots" + are + "free")
        : used >= capacity ? (capacity === 1 ? "The only slot" + is + "taken" : "All " + capacity + " slots" + are + "taken")
        : used + " of " + capacity + " slots" + (used === 1 ? is : are) + "taken";
      return taken + (waiting.length ? ", and " + waiting.length + (waiting.length === 1 ? " run" + is : " runs" + are) + "waiting for room" : "")
        + (host.stopped() ? ", when last updated." : ".");
    }
    /** What frees the room the first waiter needs, and when, or that nobody knows when. Only a current page foretells. */
    function roomSentence(running, waiting, capacity, used) {
      var head = waiting[0];
      if (!head || host.stopped() || running.some(function (claim) { return claim.expectedEnd === undefined; })) { return null; }
      var whole = head.exclusive === true || slotsOf(head) > capacity;
      var needs = whole ? capacity : slotsOf(head);
      var alone = running.some(function (claim) { return claim.exclusive === true; });
      var name = labelOf(head);
      // Room comes back as claims end: those with an expected end in its order, then those nobody can date.
      var ends = running.map(function (claim) { return { claim: claim, end: seconds(claim.expectedEnd) }; });
      var dated = ends.filter(function (one) { return one.end !== null; }).sort(function (a, b) { return a.end - b.end; });
      var undated = ends.filter(function (one) { return one.end === null; });
      var holds = undated.filter(function (one) { return one.claim.exclusive === true; });
      var free = capacity - used, waitsOn = [];
      var enough = function () { return whole ? waitsOn.length === running.length : free >= needs && (!alone || waitsOn.some(function (one) { return one.claim.exclusive === true; })); };
      dated.forEach(function (one) { if (!enough()) { waitsOn.push(one); free += slotsOf(one.claim); } });
      if (enough()) {
        if (!waitsOn.length) { return name + " can start now."; }
        var last = waitsOn[waitsOn.length - 1], left = last.end - host.now();
        var names = waitsOn.length > 3 ? numberWord(waitsOn.length) : null;
        var room = waitsOn.length === 1 ? labelOf(last.claim) + " frees its " + countedSlots(last.claim)
          : (names ? names + " runs" : spokenList(waitsOn.map(function (one) { return labelOf(one.claim); }))) + " free their slots";
        // One of them past its time already can end at any moment or none, so a later one's end says nothing.
        var late = waitsOn.filter(function (one) { return one.end <= host.now(); });
        var past = waitsOn.length === 1 ? "It has run past its usual time" : late.length > 3 ? "Some of them have run past their usual time"
          : spokenList(late.map(function (one) { return labelOf(one.claim); })) + (late.length === 1 ? " has run past its usual time" : " have run past their usual time");
        return name + " can start once " + room + (late.length ? ". " + past + ", so when that happens is unknown." : ", expected in about " + minutesOf(Math.max(60, left)) + ".");
      }
      var blockers = holds.length ? holds : undated;
      if (blockers.length === 1) {
        var blocker = blockers[0].claim;
        return (running.length === 1 && used >= capacity ? "Nothing starts" : name + " can't start") + " until " + labelOf(blocker) + " frees its "
          + countedSlots(blocker) + ". It gave no expected end, so when that happens is unknown.";
      }
      return name + " can't start until more room is free. The runs holding it gave no expected end, so when that happens is unknown.";
    }
    /** A number with at most one decimal, and none when it is whole. */
    function tenths(value) { return String(Math.round(value * 10) / 10); }
    function bytesWords(bytes) { return bytes >= 1073741824 ? tenths(bytes / 1073741824) + " GB" : Math.round(bytes / 1048576) + " MB"; }
    /** One figure of the machine's, drawn as held only when it is over a limit the lead's live wait reports. */
    function pressureLine(name, value, limit, words, after) {
      var over = typeof limit === "number" && value > limit;
      return add(el("span"), name + " ", el("b", "mc-figure" + (over ? " is-held" : ""), words(value)), after, over ? ", over its limit of " + words(limit) + "." : ".");
    }
    function machineSheet(title, right, className) {
      var heading = el("h3", "mc-label", title);
      return add(el("section", "mc-sheet" + (className ? " " + className : "")), add(el("div", "mc-head"), heading, right));
    }
    function runningSheet(machine, running, capacity, used) {
      var sheet = machineSheet(host.stopped() ? "Running when last updated" : "Running now", add(el("div", "mc-count"), String(used), el("i", null, "/" + capacity), capacity === 1 ? " slot" : " slots"));
      if (running.length) {
        var bars = capacity > GRID_SLOTS;
        var grid = el("ul", "mc-grid" + (bars ? " is-bars" : "")), rows = el("ul", "mc-narrow");
        grid.style.setProperty("--mc-slots", String(capacity));
        var most = running.reduce(function (best, claim) { return best === null || slotsOf(claim) > slotsOf(best) ? claim : best; }, null);
        running.forEach(function (claim) {
          var span = Math.min(slotsOf(claim), capacity), narrow = !bars && span / capacity < NARROW_SHARE;
          var li = el("li", "mc-claim" + (claim === most ? " is-most" : "") + (narrow ? " is-narrow" : ""));
          li.style.setProperty("--mc-span", String(span));
          var number = narrow ? el("div", "mc-short", String(slotsOf(claim))) : null;
          if (number) { number.setAttribute("aria-hidden", "true"); }
          add(li, el("div", "mc-name", labelOf(claim)), number, el("div", "mc-owner", runningOwner(claim)), claimTime(claim));
          grid.appendChild(li);
          if (narrow) { rows.appendChild(add(el("li"), el("span", "mc-name", labelOf(claim)), el("span", "mc-owner", runningOwner(claim)), claimTime(claim))); }
        });
        add(sheet, grid, rows.childNodes.length ? rows : null);
      }
      var limits = isObject(machine.limits) ? machine.limits : {};
      var figures = el("p", "mc-pressure");
      if (typeof machine.load === "number") {
        add(figures, pressureLine("Load", machine.load, limits.load, tenths, typeof machine.cores === "number" ? " on " + machine.cores + (machine.cores === 1 ? " core" : " cores") : ""));
      } else { add(figures, el("span", null, "Load unknown.")); }
      if (typeof machine.swapUsedBytes === "number") { add(figures, pressureLine("Swap", machine.swapUsedBytes, limits.swapBytes, bytesWords, "")); }
      // The claims redraw the page as they move, and these don't: they are as old as the reading.
      var read = claimAge(machine.readAt);
      if (read !== null && !host.stopped()) { add(figures, el("span", "mc-read", "Read " + minutesOf(read) + " ago.")); }
      return add(sheet, figures);
    }
    function noteOf(words) { return words ? el("div", "mc-note", words) : null; }
    function waited(claim) {
      var age = claimAge(claim.enqueuedAt);
      return el("div", "mc-waited" + (age !== null && age > LONG_WAIT_SECONDS ? " is-wait" : ""), age === null ? "waiting" : "waiting " + minutesOf(age));
    }
    function waitingSheet(waiting) {
      var wanted = waiting.reduce(function (sum, claim) { return sum + slotsOf(claim); }, 0);
      var sheet = machineSheet(host.stopped() ? "Waiting when last updated, in the order they'd start" : "Waiting, in the order they'll start",
        el("div", "mc-count", slotWords(wanted) + " wanted"));
      var rows = el("ol", "mc-rows");
      waiting.forEach(function (claim) {
        var ring = el("span", "mc-ring");
        ring.setAttribute("aria-hidden", "true");
        rows.appendChild(add(el("li", "mc-row"), ring, add(el("div"), el("div", "mc-title", labelOf(claim)), noteOf(claimOwner(claim, [claim.exclusive === true ? "needs the whole machine" : ""]))),
          el("div", "mc-slots", slotWords(slotsOf(claim))),
          waited(claim)));
      });
      return add(sheet, rows);
    }
    function overridesSheet(overrides) {
      var sheet = machineSheet("Last runs started past the line", null, "is-plain");
      var rows = el("ul", "mc-rows");
      overrides.forEach(function (entry) {
        var time = el("time", "mc-waited", ago(entry.at));
        time.setAttribute("datetime", text(entry.at));
        var how = entry.how === "admit" ? "admitted by hand" : "started at once";
        rows.appendChild(add(el("li", "mc-row is-override"), add(el("div"), el("div", "mc-title", labelOf(entry)),
          el("div", "mc-note", how + (text(entry.why) ? ": " + text(entry.why) : ""))), time));
      });
      return add(sheet, rows);
    }
    function readOf(machine) {
      var running = list(machine.running).filter(isObject), waiting = list(machine.waiting).filter(isObject);
      return { running: running, waiting: waiting, capacity: typeof machine.capacity === "number" && machine.capacity >= 1 ? machine.capacity : 1,
        used: running.reduce(function (sum, claim) { return sum + slotsOf(claim); }, 0) };
    }
    function unreadable(machine) { return machine.unreadable === true || machine.unavailable !== undefined; }
    /** The panel, as the nodes of its chapter. */
    function panel(machine) {
      var kicker = el("div", "kicker", (machine.name === undefined && machine.unreadable !== true ? ["The lead's machine"] : ["Machine", text(machine.name)])
        .concat("shared by every delivery").filter(Boolean).join(" · "));
      if (unreadable(machine)) {
        return [add(el("div", "mc-top"), kicker, el("h2", "title mc-said", "The machine's ledger is unavailable.")),
          el("p", "say", "What runs and what waits can't be shown" + (text(machine.unavailable) ? ": " + machine.unavailable : "") + ".")];
      }
      var read = readOf(machine), overrides = list(machine.overrides).filter(isObject);
      var room = roomSentence(read.running, read.waiting, read.capacity, read.used);
      return [
        add(el("div", "mc-top"), kicker, el("h2", "title mc-said", machineSentence(read.running, read.waiting, read.capacity, read.used))),
        runningSheet(machine, read.running, read.capacity, read.used),
        read.waiting.length ? waitingSheet(read.waiting) : null,
        room ? el("p", "mc-room", room) : null,
        overrides.length ? overridesSheet(overrides) : null
      ].filter(Boolean);
    }

    /** The chips of one of the page's own stories: the slots its claims hold, then where it stands in line, each only
     * while a live claim says so. `at` keeps two chips of one story apart, as its lane's row and its own panel, and
     * `named`, when given, makes what names the story before each. */
    function chips(machine, story, at, named) {
      var read = readOf(machine);
      var its = function (claim) { return claim.ours === true && storiesOf(claim).indexOf(story) >= 0; };
      var held = read.running.filter(its), place = read.waiting.findIndex(its);
      var ask = function () { return add(el("div", "mc-ask"), named ? add(el("span", "mc-ask-key"), named()) : null); };
      return [held.length ? add(ask(), holding(read, held, story)) : null, place >= 0 ? waitingChip(ask(), read, place, story, at) : null].filter(Boolean);
    }
    /** The story whose batch this one lands in, when it isn't the first the claim lands. */
    function leads(claim, story) { var first = storiesOf(claim)[0]; return first !== story ? first : null; }
    function holding(read, held, story) {
      var slots = held.reduce(function (sum, claim) { return sum + slotsOf(claim); }, 0);
      // The one that ends last says when they are all done, and one with no expected end leaves that unknown.
      var last = held.reduce(function (late, claim) {
        var end = seconds(claim.expectedEnd), latest = seconds(late.expectedEnd);
        return latest === null || (end !== null && end <= latest) ? late : claim;
      });
      var first = leads(last, story);
      return el("span", "mc-chip is-holding", (host.stopped() ? "Held " : "Holding ")
        + (held.some(isAlone) ? "the whole machine" : slots + " of " + read.capacity + " slots")
        + (first ? " with " + first : "") + (host.stopped() ? " when last updated" : "") + " · "
        + (seconds(last.expectedEnd) === null ? "no expected end" : timeWords(last)));
    }
    function waitingChip(ask, read, place, story, at) {
      var claim = read.waiting[place], first = leads(claim, story), stopped = host.stopped();
      var button = el("button", "mc-chip is-waiting"), ring = el("span", "mc-ring"), region = el("div", "mc-why"), id = "machine-why-" + at + "-" + story;
      button.type = "button";
      ring.setAttribute("aria-hidden", "true");
      add(button, ring, el("span", null, (stopped ? "Was waiting for the machine when last updated" : "Waiting for the machine") + " · "
        + (first ? "with " + first : ordinal(place + 1) + " in line")));
      region.id = id;
      button.setAttribute("aria-controls", id);
      button.setAttribute("aria-expanded", "false");
      why(region, read, place, story);
      // In its place first: the fold moves the height of what holds its region.
      add(ask, button, region);
      page.fold({ button: button, region: region }, { key: "machine:" + at + ":" + story });
      return ask;
    }
    /** What the step needs, what holds the room and for how long, and what is ahead of it. */
    function why(region, read, place, story) {
      var claim = read.waiting[place], stopped = host.stopped(), ahead = read.waiting.slice(0, place);
      var others = storiesOf(claim).filter(function (one) { return one !== story; });
      var free = Math.max(0, read.capacity - read.used);
      var needs = claim.exclusive === true ? (stopped ? "needed" : "needs") + " the whole machine, with nothing else running"
        : (stopped ? "needed " : "needs ") + slotWords(slotsOf(claim)) + ", and "
          + (read.running.some(isAlone) ? "one run " + (stopped ? "had" : "has") + " the whole machine to itself"
            : (free || "none") + " of the " + read.capacity + (free > 1 ? (stopped ? " were" : " are") : (stopped ? " was" : " is")) + " free");
      add(region, el("h4", null, stopped ? "Why it was waiting" : "Why it's waiting"),
        el("p", "mc-why-needs", (others.length ? "It lands with " + spokenList(others) + ", in one run that " + needs : "It " + needs) + "."
          + (ahead.length ? "" : stopped ? " Nothing was ahead of it." : " Nothing is ahead of it.")),
        rowsOf("mc-why-holds", stopped ? "What held the room" : "What holds the room", read.running, claimTime),
        rowsOf("mc-why-ahead", "Ahead of it", ahead, waited),
        // The place is the ledger's own order. A run short enough to end before the first in line could start may pass it.
        ahead.length && !stopped ? el("p", "mc-why-note", "A short run may go first.") : null);
    }
    function rowsOf(className, title, claims, time) {
      if (!claims.length) { return null; }
      var rows = el("ul", "mc-why-rows");
      claims.forEach(function (claim) { rows.appendChild(add(el("li"), el("span", "mc-name", labelOf(claim)), el("span", "mc-slots", isAlone(claim) ? "the whole machine" : slotWords(slotsOf(claim))), time(claim))); });
      return add(el("div", className), el("div", "mc-label", title), rows);
    }
    return { panel: panel, chips: chips };
  };
}());
