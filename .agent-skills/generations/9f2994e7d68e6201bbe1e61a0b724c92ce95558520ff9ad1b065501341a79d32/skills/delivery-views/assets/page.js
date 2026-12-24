// The delivery views' page controller: the one owner of the page's mechanics, loaded first by every view. It defines one
// global, `page`, and nothing else. A feature reaches these mechanics through its public calls, never beside them.
var page = (function () {
  "use strict";
  // The reader's last input, pointer or key, read by the motion check: motion the reader's own key press starts is not
  // shown, since a keyboard reader repeats an action too often to wait on it.
  var lastInput = "pointer";
  if (typeof document !== "undefined" && document && typeof document.addEventListener === "function") {
    document.addEventListener("keydown", function () { lastInput = "keyboard"; }, true);
    document.addEventListener("pointerdown", function () { lastInput = "pointer"; }, true);
  }

  /**
   * The one motion check. Reduced motion always refuses. `fromReader` says the reader's own action starts the motion (a
   * scroll, a fold, the panel swap): that motion is refused too while the last input was a key. Live-update motion (a
   * landing tick, a digit flip, a fresh beat) asks with `fromReader` false, so a keyboard reader still sees a push land.
   */
  function motion(fromReader) {
    if (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches) { return false; }
    return !(fromReader === true && lastInput === "keyboard");
  }

  /**
   * A control's key: its kind and the record's own id for it (`stop:PAY-2358`, `fold:plan:units`), never its position.
   * Two controls share a key only when they stand for the same thing in two places.
   */
  function key(kind, id) {
    if (typeof kind !== "string" || !kind) { throw new TypeError("page.key needs a kind"); }
    if (id === undefined || id === null || String(id) === "") { throw new TypeError("page.key needs the record's id for its " + kind); }
    return kind + ":" + String(id);
  }

  // The redraw transaction. A page that rebuilds itself (a tick, a new width, a pushed record) loses the reader's place:
  // a browser that lays the page out mid-draw, while a part stands short, clamps the window to what it then holds. The
  // place is kept here, in one transaction around the draw, never in each caller.
  // The stable keys a place is anchored by: what the record names, never a position on the page.
  var ANCHOR_KEYS = ["data-key", "id", "data-subject", "data-ticket", "data-fold"];
  var drawnThisFrame = false;
  var waiting = null;
  // What a redraw is for, and whether it draws at once: something new to say (the page's first record, one read or one
  // pushed, or a new connection status) is shown at once and makes a merged redraw still waiting needless; a redraw of
  // what is already said (the clock, a new width, a refresh) merges with the others asked for in its frame.
  var AT_ONCE = { first: true, read: true, push: true, status: true, reader: true };

  function root() { return document.getElementById("app") || document.body; }
  // An element's mark: its first stable key, with its tag and first class, so a stop and the tick for the same story,
  // which share a key, are told apart. A mark that more than one element carries (a ticket named twice in the feed) can't
  // say which one the reader was on, so it never anchors.
  function markOf(node) {
    for (var i = 0; i < ANCHOR_KEYS.length; i += 1) {
      var value = node.getAttribute(ANCHOR_KEYS[i]);
      if (value) { return { name: ANCHOR_KEYS[i], value: value, tag: node.tagName, kind: firstClass(node) }; }
    }
    return null;
  }
  function firstClass(node) {
    var names = node.getAttribute("class");
    return names ? names.trim().split(/\s+/)[0] : "";
  }
  // Matched by attribute value, never by a selector built from record text.
  function marked(within, mark) {
    return Array.prototype.filter.call(within.querySelectorAll("[" + mark.name + "]"), function (node) {
      return node.getAttribute(mark.name) === mark.value && node.tagName === mark.tag && firstClass(node) === mark.kind;
    });
  }
  function shown(box) { return box.bottom > box.top; }
  /**
   * The reader's place: the elements at the top of the window that only one element on the page is marked as, each with
   * where it stood. First every one across the window's top edge, deepest first, then the first below that edge, each by
   * its top; then, when none of those is left, the last one wholly above the window, by its bottom, so a reader past
   * everything marked moves with the end of what they passed. And the scroll it was at.
   */
  function place() {
    if (typeof scrollY !== "number") { return null; }
    var within = root();
    var across = [], below = null, above = [];
    var nodes = within.querySelectorAll("[" + ANCHOR_KEYS.join("], [") + "]");
    for (var i = 0; i < nodes.length && !below; i += 1) {
      var box = nodes[i].getBoundingClientRect();
      if (!shown(box)) { continue; }
      if (box.bottom <= 0) { above.push({ node: nodes[i], edge: "bottom", at: box.bottom }); } else if (box.top <= 0) {
        across.push({ node: nodes[i], edge: "top", at: box.top });
      } else { below = { node: nodes[i], edge: "top", at: box.top }; }
    }
    var marks = [];
    var take = function (candidate) {
      var mark = markOf(candidate.node);
      if (!mark || marked(within, mark).length !== 1) { return false; }
      mark.edge = candidate.edge;
      mark.at = candidate.at;
      marks.push(mark);
      return true;
    };
    across.reverse().concat(below ? [below] : []).forEach(take);
    for (var j = above.length - 1; j >= 0 && !take(above[j]); j -= 1) { /* the last one marked once */ }
    return { y: scrollY, marks: marks };
  }
  function moveTo(y) {
    if (typeof scrollTo === "function" && y !== scrollY) { scrollTo({ top: y, behavior: "instant" }); }
  }
  /**
   * Puts the reader back: the first of their marks still on the page once, and shown, where it stood; with none, the same
   * scroll as far as the page now holds.
   */
  function keep(at) {
    if (!at) { return; }
    var within = root();
    for (var i = 0; i < at.marks.length; i += 1) {
      var again = marked(within, at.marks[i]);
      var box = again.length === 1 ? again[0].getBoundingClientRect() : null;
      if (box && shown(box)) { moveTo(scrollY + box[at.marks[i].edge] - at.marks[i].at); return; }
    }
    if (scrollY === at.y) { return; }
    var most = document.documentElement.scrollHeight - innerHeight;
    moveTo(Math.max(0, Math.min(at.y, most)));
  }
  // Focus by key: the control focused before a redraw is found again by its data-key, in the same region: the nearest
  // holder a page names with data-region (the line map's checking box), and the nearest holder with an id (the detail
  // panel, a chapter). The same ticket in the panel, in the checking box and elsewhere in its chapter are told apart.
  function regionOf(node) {
    var named = node.parentElement ? node.parentElement.closest("[data-region]") : null;
    var holder = node.parentElement ? node.parentElement.closest("[id]") : null;
    return (named ? named.getAttribute("data-region") + "@" : "") + (holder ? holder.id : "");
  }
  function focusMark() {
    var active = document.activeElement;
    if (!active || active === document.body || !active.getAttribute) { return null; }
    var mark = active.getAttribute("data-key");
    return mark ? { node: active, key: mark, region: regionOf(active) } : null;
  }
  /** Focuses the element carrying `key`, in `region` when one there carries it; true when one was found. */
  function focusKey(key, region) {
    // Matched by attribute value, never by a selector built from record text.
    var same = Array.prototype.filter.call(document.querySelectorAll("[data-key]"), function (node) { return node.getAttribute("data-key") === key; });
    var again = same.filter(function (node) { return regionOf(node) === region; })[0] || same[0];
    if (!again || typeof again.focus !== "function") { return false; }
    again.focus({ preventScroll: true });
    return true;
  }
  function refocus(mark) {
    if (!mark || mark.node.isConnected) { return; }
    focusKey(mark.key, mark.region);
  }
  function run(draw, why) {
    // The first draw opens the address the reader came by; there is no place to keep yet.
    var at = why === "first" ? null : place();
    var focused = focusMark();
    try { draw(); } finally {
      keep(at);
      refocus(focused);
      if (typeof requestAnimationFrame === "function") {
        drawnThisFrame = true;
        requestAnimationFrame(function () { drawnThisFrame = false; });
      }
    }
  }
  /**
   * Redraws the page with `draw`, keeping the reader's place. `why` names what asked for it: "first" for the draw that
   * opens the page, "read" or "push" for a new record, "status" for a new connection status, "reader" for the reader's own action, anything else ("tick",
   * "width", "runs", "plan") for a redraw of what is already said. Something new draws at once, as does the first redraw
   * in a frame; any more asked for in that frame merge into one, the last asked, drawn at the next frame unless something
   * new has been drawn by then.
   */
  function redraw(draw, why) {
    if (typeof draw !== "function") { throw new TypeError("page.redraw needs the page's draw function"); }
    if (typeof why !== "string" || !why) { throw new TypeError("page.redraw needs a reason"); }
    if (AT_ONCE[why] === true) {
      // The reader's own action draws only its part of the page, so a merged full redraw still waiting stays waiting.
      if (why !== "reader") { waiting = null; }
      run(draw, why);
      return;
    }
    if (!drawnThisFrame) { run(draw, why); return; }
    if (!waiting) {
      requestAnimationFrame(function () { var next = waiting; waiting = null; if (next) { run(next.draw, next.why); } });
    }
    waiting = { draw: draw, why: why };
  }

  // Where the reader is, and how a page moves: the one place the address and the page's scroll are written.
  /**
   * The kinds of navigation, as data. `address` says how one writes the address: "push" adds a history entry, "replace"
   * rewrites the current one, "push-if-chapter-changes" pushes only for another chapter, "none" leaves it. `scroll` says
   * how it moves the page, once: "top" or "end" of the chapter, "item" (the item centred, or the chapter's top with none),
   * "item-or-top" (the same, never smoothly), "keep" or "none". In the one-page layout a push writes as a replace, for
   * every reason: every chapter is on the one page, so Back leaves it. A feature adds a kind by declaring it here.
   */
  var reasons = {
    turn: { address: "push", scroll: "top" },
    "back-turn": { address: "push", scroll: "end" },
    link: { address: "push-if-chapter-changes", scroll: "item" },
    address: { address: "replace", scroll: "item-or-top" },
    history: { address: "none", scroll: "item-or-top" },
    layout: { address: "replace", scroll: "top" },
    first: { address: "replace", scroll: "item-or-top" },
    follow: { address: "replace", scroll: "none" },
  };
  var ADDRESS_WRITES = { push: true, replace: true, "push-if-chapter-changes": true, none: true };
  var SCROLLS = { top: true, end: true, item: true, "item-or-top": true, keep: true, none: true };
  // The page put under the controller (page.start), and where its reader is.
  var started = null;
  var here = { chapter: null, item: null, layout: "paged" };

  function chapterIds() { return started ? started.chapters() : []; }
  function layoutNow() { return started && typeof started.layout === "function" && started.layout() === "scroll" ? "scroll" : "paged"; }
  /** The chapter a node sits in: the nearest holder whose id names a chapter. */
  function chapterHolding(node) {
    var ids = chapterIds();
    for (var at = node; at && at.getAttribute; at = at.parentElement) {
      if (at.id && ids.indexOf(at.id) >= 0) { return at.id; }
    }
    return null;
  }
  /** What the address names: an element's id, read as written when it is a malformed escape. */
  function addressed() {
    var raw = (location.hash || "").slice(1);
    try { return decodeURIComponent(raw); } catch (error) { return raw; }
  }
  function addressOf(spot) {
    var ids = chapterIds();
    var name = spot.item || spot.chapter;
    // With no address the page opens on its first chapter; that is where it already is.
    return name === ids[0] && !spot.item ? ["", name] : [name];
  }
  function sameAddress(spot) { return addressOf(spot).indexOf(addressed()) >= 0; }
  function writeAddress(mode, spot) {
    if (mode === "none" || sameAddress(spot)) { return; }
    var url = "#" + (spot.item || spot.chapter);
    try {
      if (mode === "push") { history.pushState(null, "", url); } else { history.replaceState(null, "", url); }
    } catch (error) {
      // A page whose history can't be written (an opaque origin, a file in some browsers) moves its fragment instead;
      // the hashchange that follows names the address the controller is already at, so it routes nothing.
      try { if (mode === "push") { location.hash = url; } else { location.replace(url); } } catch (again) { /* the address stays */ }
    }
  }
  function scrollFor(rule, node, section, fromReader) {
    var layout = here.layout;
    var toTop = function () {
      var top = layout === "paged" || !section ? 0 : scrollY + section.getBoundingClientRect().top;
      scrollTo({ top: top, behavior: "instant" });
    };
    if (rule === "none" || rule === "keep") { return; }
    if (rule === "top") { toTop(); return; }
    if (rule === "end") {
      var end = layout === "paged" || !section ? document.documentElement.scrollHeight - innerHeight
        : scrollY + section.getBoundingClientRect().bottom - innerHeight;
      scrollTo({ top: Math.max(0, end), behavior: "instant" });
      return;
    }
    if (!node) { toTop(); return; }
    var box = node.getBoundingClientRect();
    var centred = scrollY + box.top - Math.max(0, (innerHeight - (box.bottom - box.top)) / 2);
    // An item a reader's own link reaches moves smoothly unless their motion check refuses; any other lands at once.
    scrollTo({ top: Math.max(0, centred), behavior: rule === "item" && motion(fromReader !== false) ? "smooth" : "instant" });
  }

  /**
   * The only way a page moves. `spot` is `{chapter, item}`: a chapter id, an element id within it, or both; `node` may
   * stand for an element with no id of its own, whose chapter the address then names. `reason` names an entry in
   * `page.reasons`, which says how the address is written and how the page scrolls, once.
   */
  function go(spot, reason) {
    var rule = Object.prototype.hasOwnProperty.call(reasons, reason) ? reasons[reason] : null;
    if (!rule || !ADDRESS_WRITES[rule.address] || !SCROLLS[rule.scroll]) { throw new TypeError("page.go: no such reason: " + reason); }
    if (!started) { return; }
    spot = spot || {};
    var ids = chapterIds();
    var node = spot.node || (spot.item ? document.getElementById(spot.item) : null);
    var chapter = (node ? chapterHolding(node) : null) || spot.chapter;
    if (ids.indexOf(chapter) < 0) { chapter = ids[0]; node = null; }
    var item = node && node.id && node.id !== chapter ? node.id : null;
    var to = { chapter: chapter, item: item };
    here.layout = layoutNow();
    var mode = rule.address;
    if (mode === "push-if-chapter-changes") { mode = chapter === here.chapter ? "replace" : "push"; }
    if (here.layout === "scroll" && mode === "push") { mode = "replace"; }
    writeAddress(mode, to);
    here.chapter = chapter;
    here.item = item;
    started.show(chapter);
    // Every fold holding the target opens, kept open by the store, before the page moves to it.
    if (node) { openHolding(node); }
    scrollFor(rule.scroll, node && node.id !== chapter ? node : null, document.getElementById(chapter), spot.fromReader);
  }
  /** Where the reader is: their chapter, the item the address names, and the layout. */
  function where() { return { chapter: here.chapter, item: here.item, layout: layoutNow() }; }

  /** Brings the page to what its address names; an address the controller wrote itself, or already followed, is not followed again. */
  function route(reason) {
    var name = addressed();
    if (here.chapter !== null && sameAddress({ chapter: here.chapter, item: here.item })) { return; }
    var ids = chapterIds();
    var named = name ? document.getElementById(name) : null;
    // An address naming something outside every chapter, as the hosted page's skip link to its main does, is the
    // browser's alone: the reader stays on their chapter.
    if (here.chapter !== null && ids.indexOf(name) < 0 && named && !chapterHolding(named)) { return; }
    go(ids.indexOf(name) >= 0 ? { chapter: name } : { item: name }, reason);
  }
  /** A same-page link to a chapter, or into one, goes through the controller; any other link is the browser's. */
  function followLink(event) {
    if (!started || event.defaultPrevented || event.button > 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { return; }
    var link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
    if (!link) { return; }
    var href = link.getAttribute("href");
    if (!href || href.charAt(0) !== "#" || href.length < 2) { return; }
    var name = href.slice(1);
    try { name = decodeURIComponent(name); } catch (error) { /* as written */ }
    var target = document.getElementById(name);
    if (!target || !chapterHolding(target)) { return; }
    event.preventDefault();
    go(chapterIds().indexOf(name) >= 0 ? { chapter: name } : { item: name }, chapterIds().indexOf(name) >= 0 ? "turn" : "link");
  }
  /**
   * Puts a page under the controller: `chapters()` lists its chapter ids, in order; `show(id)` shows one, and never
   * scrolls; `layout()`, when given, says "paged" or "scroll". The page opens where its address says, and from then on
   * every same-page link, Back, Forward and outside address change goes through `go`.
   */
  function start(options) {
    if (started) { throw new Error("page.start: the page is already started"); }
    if (!options || typeof options.chapters !== "function" || typeof options.show !== "function") { throw new TypeError("page.start needs chapters() and show(id)"); }
    started = options;
    here.layout = layoutNow();
    document.addEventListener("click", followLink);
    addEventListener("popstate", function () { route("history"); });
    addEventListener("hashchange", function () { route("address"); });
    route("first");
  }

  // Regions that scroll sideways, each kept at its distance from its right edge across redraws.
  var sidewaysFromEnd = {};
  /** Registers a sideways-scrolling region, drawn again on every redraw, under `key`: its place is kept from its right edge. */
  function sideways(key, node) {
    if (typeof key !== "string" || !key || !node) { throw new TypeError("page.sideways needs a key and a node"); }
    if (node.scrollWidth > node.clientWidth) { node.scrollLeft = node.scrollWidth - node.clientWidth - (sidewaysFromEnd[key] || 0); }
    node.addEventListener("scroll", function () { sidewaysFromEnd[key] = Math.max(0, node.scrollWidth - node.clientWidth - node.scrollLeft); });
    return node;
  }

  // What is open, closed or picked: one store, by key, kept for the visit and, for a saved entry, in the browser's
  // storage under its own key, a text as it is and anything else as JSON, the formats the page has always written.
  var values = Object.create(null);
  var savedAs = Object.create(null);
  function readSaved(key) {
    var raw = null;
    try { raw = localStorage.getItem(key); } catch (error) { return undefined; }
    if (raw === null) { return undefined; }
    if (savedAs[key] !== "json") { return raw; }
    try { return JSON.parse(raw); } catch (error) { return undefined; }
  }
  /**
   * One entry in the store: `get()` and `set(value)`. `{saved: "text"}` (or `true`) keeps a text in the browser's
   * storage under `key` itself; `{saved: "json"}` keeps any value there as JSON. Unsaved entries last for the visit.
   */
  function state(key, options) {
    if (typeof key !== "string" || !key) { throw new TypeError("page.state needs a key"); }
    var saved = options && options.saved;
    if (saved) { savedAs[key] = saved === "json" ? "json" : "text"; }
    return {
      get: function () { return key in values ? values[key] : savedAs[key] ? readSaved(key) : undefined; },
      set: function (value) {
        values[key] = value;
        if (savedAs[key]) {
          try { localStorage.setItem(key, savedAs[key] === "json" ? JSON.stringify(value) : String(value)); } catch (error) { /* kept for the visit */ }
        }
        return value;
      },
    };
  }

  // The one fold: a details element, or a disclosure (a control with aria-expanded over a region it hides). Each is
  // known by the element it opens, so a link to anything inside one opens it.
  var folds = typeof WeakMap === "function" ? new WeakMap() : null;
  // The reader's own folds move by the page's motion rules, the run summary's height ease, where the page has it.
  function heldHeight(node) { return typeof runHeldHeight === "function" ? runHeldHeight(node) : 0; }
  function easeHeight(node, from) { if (typeof runEaseHeight === "function") { runEaseHeight(node, from); } }
  /**
   * Makes `node` a fold: a `details` element, or a disclosure `{button, region}`, whose button carries aria-expanded and
   * whose region, if it has one, is hidden while shut. Its open state is the store's entry `fold:<key>`: it is drawn
   * open from it, recorded there at the click, and opened by a link to anything inside it, or to `of`. `onOpen()` runs
   * whenever it opens, however; `onChange(open)` at the click; `onSettle()` when its height has changed; `can()`, when
   * given, says whether a click may open or shut it; `contain` keeps a disclosure's click from reaching what holds it.
   * `oneLine` says its summary is a single line when shut. Returns `node`.
   */
  function fold(node, options) {
    options = options || {};
    if (typeof options.key !== "string" || !options.key) { throw new TypeError("page.fold needs a key"); }
    var details = node && node.tagName === "DETAILS" ? node : null;
    var button = details ? details.querySelector("summary") : node && node.button;
    var region = details ? null : node && node.region || null;
    if (!button) { return node; }
    var record = state("fold:" + options.key);
    // Its control is keyed by the fold's own key, so focus comes back to it after a redraw.
    if (!button.hasAttribute("data-key")) { button.setAttribute("data-key", key("fold", options.key)); }
    var eased = details || (region ? region.parentNode : button);
    var settled = function () { if (typeof options.onSettle === "function") { options.onSettle(); } };
    function isOpen() { return details ? details.open : button.getAttribute("aria-expanded") === "true"; }
    function show(open) {
      if (details) { details.open = open; return; }
      button.setAttribute("aria-expanded", String(open));
      if (region) { region.hidden = !open; }
    }
    var entry = {
      // Opened or shut without the reader's own motion: by the store on a draw, by a link, or by the page.
      set: function (open) {
        record.set(open);
        if (isOpen() !== open) { show(open); }
        if (open && typeof options.onOpen === "function") { options.onOpen(); }
      },
    };
    [details, region, options.of].forEach(function (holder) { if (holder && folds) { folds.set(holder, entry); } });
    var want = record.get();
    // A disclosure is drawn as the store has it, or shut, its button and region saying the same.
    if (want === true || want === false) { show(want); } else if (!details) { show(isOpen()); }
    if (isOpen() && typeof options.onOpen === "function") { options.onOpen(); }
    var closing = false;
    if (details) {
      // A fold the browser or the page opens itself (find in page, a toggle) is kept as it is left, as a click's is.
      details.addEventListener("toggle", function () {
        if (!details.isConnected || closing || record.get() === details.open) { return; }
        record.set(details.open);
        if (typeof options.onChange === "function") { options.onChange(details.open); }
        if (details.open && typeof options.onOpen === "function") { options.onOpen(); }
      });
    } else if (button.tagName !== "BUTTON") {
      button.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" && event.key !== " ") { return; }
        event.preventDefault();
        button.click();
      });
    }
    button.addEventListener("click", function (event) {
      if (details) {
        // A link or button inside the summary keeps its own click.
        var inner = event.target && event.target.closest ? event.target.closest("a, button") : null;
        if (inner && button.contains(inner)) { return; }
        event.preventDefault();
      } else if (options.contain) {
        event.stopPropagation();
      }
      if (typeof options.can === "function" && !options.can()) { return; }
      var open = !isOpen();
      // Recorded now, not on the toggle event, which fires later: a redraw in between would rebuild it as it was.
      record.set(open);
      if (typeof options.onChange === "function") { options.onChange(open); }
      var from = heldHeight(eased);
      var moving = typeof eased.animate === "function" && motion(true);
      if (open) {
        show(true);
        if (typeof options.onOpen === "function") { options.onOpen(); }
        easeHeight(eased, from);
        var opening = typeof eased.getAnimations === "function" ? eased.getAnimations().filter(function (running) { return running.id === "run-height"; })[0] : null;
        if (opening && opening.finished) { opening.finished.then(settled, function () {}); }
      } else if (!details || !moving) {
        show(false);
        if (!details) { easeHeight(eased, from); }
      } else {
        // Shutting keeps the fold open until the slide ends, so nothing vanishes before it has moved.
        var summaryHeight = button.offsetHeight;
        var shut = options.oneLine ? parseFloat(getComputedStyle(button).lineHeight) || summaryHeight : summaryHeight;
        details.style.overflow = "hidden";
        closing = true;
        var sliding = details.animate([{ height: from + "px" }, { height: shut + "px" }], { id: "run-height", duration: Math.round(240 + Math.min(Math.abs(shut - from), 600) / 600 * 60), easing: "cubic-bezier(.77, 0, .175, 1)" });
        sliding.onfinish = function () { details.style.overflow = ""; show(false); closing = false; settled(); };
        sliding.oncancel = function () { details.style.overflow = ""; closing = false; };
      }
      settled();
    });
    return node;
  }
  /** Opens or shuts the fold `node` is, opens or stands for, without the reader's motion; false when it is no fold. */
  function open(node, wanted) {
    var entry = node && folds ? folds.get(node) : null;
    if (!entry) { return false; }
    entry.set(wanted !== false);
    return true;
  }
  /** Opens every fold holding `node`, and the one it stands for. */
  function openHolding(node) {
    for (var at = node; at && at.nodeType === 1; at = at.parentElement) {
      if (!open(at, true) && at.tagName === "DETAILS" && !at.open) { at.open = true; }
    }
  }

  /**
   * The corner, once a page has drawn it: the reader's light or dark pick, kept in this browser only under `themeKey` (with
   * none, the page follows the system), and, on a phone, the person icon that stands for whose checkout drew the page: a
   * tap shows the address, and a tap anywhere else, or Escape, puts it away.
   */
  var cornered = false;
  function corner(options) {
    if (cornered) { return; }
    cornered = true;
    var KEY = options && typeof options.themeKey === "string" && options.themeKey ? options.themeKey : "delivery-views:theme";
    var root = document.documentElement;
    var picks = Array.prototype.slice.call(document.querySelectorAll("[data-theme-pick]"));
    function stored() { try { return localStorage.getItem(KEY); } catch (error) { return null; } }
    function current() {
      var picked = root.getAttribute("data-theme");
      if (picked === "light" || picked === "dark") { return picked; }
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
    // The mode in use is the pressed one, whether the reader picked it or the system did.
    function mark() { picks.forEach(function (pick) { pick.setAttribute("aria-pressed", String(pick.getAttribute("data-theme-pick") === current())); }); }
    var saved = stored();
    if (saved === "light" || saved === "dark") { root.setAttribute("data-theme", saved); }
    mark();
    if (window.matchMedia) {
      var system = window.matchMedia("(prefers-color-scheme: dark)");
      if (system.addEventListener) { system.addEventListener("change", mark); }
    }
    picks.forEach(function (pick) {
      pick.addEventListener("click", function () {
        var next = pick.getAttribute("data-theme-pick");
        root.setAttribute("data-theme", next);
        try { localStorage.setItem(KEY, next); } catch (error) { /* the pick lasts until the page reloads */ }
        mark();
      });
    });
    operatorMark();
  }
  function operatorMark() {
    var mark = document.querySelector(".operator-mark");
    if (!mark) { return; }
    var holder = mark.parentNode;
    function show(open) {
      holder.classList.toggle("open", open);
      mark.setAttribute("aria-expanded", String(open));
    }
    mark.addEventListener("click", function (event) {
      event.stopPropagation();
      show(mark.getAttribute("aria-expanded") !== "true");
    });
    document.addEventListener("click", function (event) {
      if (!holder.contains(event.target)) { show(false); }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && mark.getAttribute("aria-expanded") === "true") { show(false); mark.focus(); }
    });
  }

  // The launcher: one place to reach anything on the page by name. It is a registry of commands, each
  // { id, group, title, detail?, keywords?, current?(), run() or href }, read afresh each time it opens, so a feature adds what
  // it offers with launcher.add(...) and nothing else changes. One page has one: a second call returns it. `beforeOpen()`,
  // when given, runs as it opens, so the page can put away what the panel would cover. Opened with Cmd/Ctrl-K, with / when not typing, or from
  // the corner; arrows move, Enter runs, Escape closes and gives focus back.
  var made = null;
  function launcher(options) {
    if (made) { return made; }
    var beforeOpen = options && options.beforeOpen;
    function el(tag, className, text) {
      var node = document.createElement(tag);
      if (className) { node.className = className; }
      if (text !== undefined && text !== null) { node.textContent = String(text); }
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
    var sources = [];
    var shown = [];
    var active = 0;
    var before = null;
    var root = el("div", "launcher");
    root.hidden = true;
    var scrim = el("div", "launcher-scrim");
    var panel = el("div", "launcher-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    panel.setAttribute("aria-label", "Go to");
    var field = el("div", "launcher-field");
    var glass = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    glass.setAttribute("viewBox", "0 0 24 24");
    glass.setAttribute("aria-hidden", "true");
    glass.innerHTML = '<path d="M10.5 18a7.5 7.5 0 1 0 0 -15a7.5 7.5 0 0 0 0 15z"/><path d="M21 21l-5.2 -5.2"/>';
    var input = el("input", "launcher-input");
    input.type = "text";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-expanded", "true");
    input.setAttribute("aria-controls", "launcher-list");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("autocomplete", "off");
    input.setAttribute("spellcheck", "false");
    input.placeholder = "Go to a page…";
    var esc = el("kbd", "launcher-esc", "esc");
    add(field, glass, input, esc);
    var listing = el("div", "launcher-list");
    listing.id = "launcher-list";
    listing.setAttribute("role", "listbox");
    var hints = el("div", "launcher-hints");
    hints.innerHTML = "<span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>↵</kbd> open</span><span><kbd>esc</kbd> close</span>";
    add(panel, field, listing, hints);
    add(root, scrim, panel);
    document.body.appendChild(root);

    function commands() {
      var all = [];
      sources.forEach(function (source) { (typeof source === "function" ? source() : [source]).forEach(function (command) { if (command) { all.push(command); } }); });
      return all;
    }
    /** How well a command answers what's typed: 0 for not at all, higher for a closer match. */
    function score(command, query) {
      if (!query) { return 1; }
      var hay = [command.title, command.detail || "", (command.keywords || []).join(" ")].join(" ").toLowerCase();
      var title = command.title.toLowerCase();
      var words = query.toLowerCase().split(/\s+/).filter(Boolean);
      var total = 0;
      for (var i = 0; i < words.length; i += 1) {
        var word = words[i];
        if (title.indexOf(word) === 0) { total += 4; }
        else if ((" " + title).indexOf(" " + word) >= 0) { total += 3; }
        else if (hay.indexOf(word) >= 0) { total += 1; }
        else { return 0; }
      }
      return total;
    }
    function draw() {
      var query = input.value.trim();
      shown = commands().map(function (command, order) { return { command: command, rank: score(command, query), order: order }; })
        .filter(function (entry) { return entry.rank > 0; })
        .sort(function (a, b) { return query ? b.rank - a.rank || a.order - b.order : a.order - b.order; })
        .map(function (entry) { return entry.command; });
      if (active >= shown.length) { active = Math.max(0, shown.length - 1); }
      listing.replaceChildren();
      if (!shown.length) { listing.appendChild(el("p", "launcher-none", "Nothing matches “" + query + "”.")); }
      var group = null;
      shown.forEach(function (command, index) {
        if (command.group !== group && !query) { group = command.group; listing.appendChild(el("div", "launcher-group", group)); }
        // An entry that leaves for another page is a real link to it, so a page that prerenders its links on intent can
        // match it while the reader points at it. It still opens through runAt, as every entry does.
        var leaves = typeof command.href === "string" && command.href;
        var row = el(leaves ? "a" : "div", "launcher-item" + (command.current && command.current() ? " is-here" : ""));
        if (leaves) { row.setAttribute("href", command.href); row.style.textDecoration = "none"; }
        row.id = "launcher-item-" + index;
        row.setAttribute("role", "option");
        row.setAttribute("aria-selected", String(index === active));
        add(row, el("span", "launcher-lead", command.lead || ""), el("span", "launcher-title", command.title),
          command.detail ? el("span", "launcher-detail", command.detail) : null,
          command.current && command.current() ? el("span", "launcher-here", "You’re here") : null);
        row.addEventListener("pointermove", function () { if (active !== index) { active = index; mark(); } });
        row.addEventListener("click", function (event) { event.preventDefault(); runAt(index); });
        listing.appendChild(row);
      });
      mark();
    }
    function mark() {
      Array.prototype.forEach.call(listing.querySelectorAll(".launcher-item"), function (row, index) {
        row.setAttribute("aria-selected", String(index === active));
        if (index === active && typeof row.scrollIntoView === "function") { row.scrollIntoView({ block: "nearest" }); }
      });
      input.setAttribute("aria-activedescendant", shown.length ? "launcher-item-" + active : "");
    }
    function runAt(index) {
      var command = shown[index];
      if (!command) { return; }
      close(false);
      // A command that leaves for another document names it: the page goes there as a link away does.
      if (typeof command.href === "string" && command.href) { location.href = command.href; return; }
      command.run();
    }
    function open() {
      if (!root.hidden) { return; }
      before = document.activeElement;
      if (typeof beforeOpen === "function") { beforeOpen(); }
      input.value = "";
      active = 0;
      var here = commands().findIndex(function (command) { return command.current && command.current(); });
      if (here >= 0) { active = here; }
      root.hidden = false;
      document.documentElement.classList.add("launcher-open");
      draw();
      input.focus();
    }
    function close(giveBack) {
      if (root.hidden) { return; }
      root.hidden = true;
      document.documentElement.classList.remove("launcher-open");
      if (giveBack !== false && before && typeof before.focus === "function") { before.focus(); }
    }
    input.addEventListener("input", function () { active = 0; draw(); });
    input.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (shown.length) { active = (active + (event.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length; mark(); }
      } else if (event.key === "Enter") {
        event.preventDefault();
        runAt(active);
      } else if (event.key === "Escape") {
        event.preventDefault();
        close();
      } else if (event.key === "Tab") {
        event.preventDefault();
      }
    });
    scrim.addEventListener("click", function () { close(); });
    document.addEventListener("keydown", function (event) {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && (event.key === "k" || event.key === "K")) {
        event.preventDefault();
        if (root.hidden) { open(); } else { close(); }
        return;
      }
      var typing = event.target && (/^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName) || event.target.isContentEditable);
      if (event.key === "/" && !typing && root.hidden && !event.metaKey && !event.ctrlKey && !event.altKey) {
        event.preventDefault();
        open();
      }
    });
    made = {
      // The corner's way in, for a reader who doesn't know the shortcut: a new button that opens it, for the page to place.
      button: function () {
        var launchButton = el("button", "launch-button");
        launchButton.type = "button";
        var isMac = typeof navigator === "object" && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");
        launchButton.setAttribute("aria-label", "Go to… (" + (isMac ? "Command" : "Control") + " K)");
        launchButton.setAttribute("aria-keyshortcuts", isMac ? "Meta+K" : "Control+K");
        add(launchButton, el("span", "launch-label", "Go to"), el("kbd", "launch-key", (isMac ? "⌘" : "Ctrl ") + "K"));
        launchButton.addEventListener("click", function () { open(); });
        return launchButton;
      },
      add: function (source) { sources.push(source); },
      open: open,
      close: close,
      isOpen: function () { return !root.hidden; }
    };
    return made;
  }

  return { motion: motion, key: key, redraw: redraw, reasons: reasons, go: go, here: where, start: start, sideways: sideways,
    state: state, fold: fold, open: open, corner: corner, launcher: launcher };
}());
