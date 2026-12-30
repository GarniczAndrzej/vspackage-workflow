/* graphics-kit: one engine for the graphics layer of VSPackage.
   The same code draws the graphics in the HyperFrames render (ProRes 4444 with alpha), in the HyperFrames previews
   and on the design system's review page. Deterministic: no clock and no randomness; every animation
   sits on one paused GSAP timeline that the host seeks.

   GraphicsKit.mount(root, items, tokens, opts) -> gsap timeline (paused)
     root    element (position: relative, W x H in native pixels; the host scales it)
     items   [{id, kind, start, end, ...}] times in seconds of the host timeline
             lower_third: title, sub        title: text, style ("plate" | "")     list: items [..], at [s..]
             logo_pop: text (or logo url)    number: value
     tokens  design system graphics.tokens: bg, fg, accent, font, weight
     opts    {W, H, logo (url, optional), dom (false = the page already holds one clip per graphic)}
   GraphicsKit.KINDS: the kinds with their editable fields.
   GraphicsKit.span(item): [in, out] of the visible part (the clip on the timeline).
   GraphicsKit.ready(): promise the render page waits for; push files of your own kinds (fonts, images) to `pending`. */
(function (root) {
  "use strict";
  // A new kind: add it here, draw it in build() and give its default length in scripts/vsp_layers.py (DEFAULT_DUR).
  var KINDS = {
    lower_third: { label: "Podpis osoby", fields: [["title", "Tytuł"], ["sub", "Podtytuł"]] },
    title: { label: "Tytuł", fields: [["text", "Tekst"]] },
    list: { label: "Wyliczenie (EF1)", fields: [["items", "Punkty (jeden w linii)"]] },
    logo_pop: { label: "Logo z popem (EF2)", fields: [["text", "Nazwa"]] },
    number: { label: "Liczba", fields: [["value", "Wartość"]] }
  };
  var OUT = 0.3;   // every graphic leaves in the last 0.3 s of its clip
  var pending = [];
  function ready() { return Promise.all(pending.slice()); }

  // NP6 (rules/captions.md): a one-letter word (w, z, i, a, o, u, W...) never ends a line: the space after it is hard.
  function nbsp1(s) { return typeof s === "string" ? s.replace(/(?<![\p{L}\p{N}])(\p{L}) +(?=\S)/gu, "$1\u00A0") : s; }
  function nbspItem(g) {
    var o = Object.assign({}, g);
    ["text", "title", "sub"].forEach(function (k) { if (typeof g[k] === "string") o[k] = nbsp1(g[k]); });
    if (g.items != null) o.items = Array.isArray(g.items) ? g.items.map(nbsp1) : nbsp1(g.items);
    return o;
  }
  function div(css, text) { var e = document.createElement("div"); e.style.cssText = css; if (text != null) e.textContent = text; return e; }
  function items(it) { return Array.isArray(it.items) ? it.items : String(it.items || "").split("\n").filter(function (x) { return x.trim(); }); }
  function plate(t, text, size, color, css) {
    return div("position:absolute;font-family:'" + (t.font || "sans-serif") + "',system-ui,sans-serif;font-weight:" + (t.weight || 800) +
      ";font-size:" + size + "px;line-height:1.1;white-space:pre-wrap;color:" + (color || t.fg || "#fff") + ";" + (css || ""), text);
  }

  // One graphic: its DOM in `o`, its in/out on `tl` at absolute times. Layout in native pixels of a 1080-wide unit (u).
  function build(g, o, tl, t, W, H, logo) {
    g = nbspItem(g);   // NP6: no line ends with a one-letter word
    var u = Math.min(W, H) / 1080, v = H > W, sq = H === W;
    var top = v ? 260 * u : sq ? 120 * u : 70 * u;           // RL1: nothing in the top 220 px of 9:16
    var low = v ? H * 0.8 - 40 * u : H - 110 * u;              // RL1: nothing in the bottom 20 % of 9:16
    var a = g.start, b = Math.max(g.start + 0.2, g.end), out = Math.max(a + 0.15, b - OUT);
    var node;
    if (g.kind === "lower_third") {
      node = div("position:absolute;left:" + (60 * u) + "px;top:" + (low - 150 * u) + "px;padding:" + (18 * u) + "px " + (28 * u) + "px;background:" + (t.bg || "#111") + ";border-left:" + (10 * u) + "px solid " + (t.accent || "#fc0") + ";opacity:0;");
      node.appendChild(plate(t, g.title || "", 46 * u, null, "position:relative;"));
      if (g.sub) node.appendChild(plate(t, g.sub, 28 * u, t.accent, "position:relative;font-weight:600;margin-top:" + (6 * u) + "px;"));
      o.appendChild(node);
      tl.fromTo(node, { x: -80 * u, opacity: 0 }, { x: 0, opacity: 1, duration: 0.45, ease: "power3.out", immediateRender: false }, a)
        .to(node, { x: -80 * u, opacity: 0, duration: OUT, ease: "power2.in" }, out);
    } else if (g.kind === "title") {
      var pl = g.style === "plate";
      node = plate(t, g.text || "", (v ? 64 : 58) * u, pl ? t.bg : null, "left:" + (70 * u) + "px;right:" + (70 * u) + "px;top:" + top + "px;text-align:center;opacity:0;" +
        (pl ? "background:" + (t.accent || "#fc0") + ";padding:" + (14 * u) + "px " + (20 * u) + "px;border-radius:" + (6 * u) + "px;" : "text-shadow:0 4px 20px rgba(0,0,0,.6);"));
      o.appendChild(node);
      tl.fromTo(node, { y: -30 * u, opacity: 0 }, { y: 0, opacity: 1, duration: 0.5, ease: "power3.out", immediateRender: false }, a)
        .to(node, { opacity: 0, duration: OUT }, out);
    } else if (g.kind === "list") {
      node = div("position:absolute;left:" + (80 * u) + "px;right:" + (80 * u) + "px;top:" + top + "px;display:flex;flex-direction:column;align-items:flex-start;gap:" + (14 * u) + "px;");
      o.appendChild(node);
      var at = (g.at || []).map(Number);
      items(g).forEach(function (txt, i) {
        var row = plate(t, (i + 1) + ". " + txt, 54 * u, null, "position:relative;opacity:0;background:" + (t.bg || "#111") + ";padding:" + (8 * u) + "px " + (20 * u) + "px;border-radius:" + (6 * u) + "px;");
        node.appendChild(row);
        var when = at[i] != null && !isNaN(at[i]) ? Math.max(a, Math.min(out - 0.2, at[i])) : a + 0.1 + i * 0.7;   // EF1: on its word
        tl.fromTo(row, { x: -40 * u, opacity: 0 }, { x: 0, opacity: 1, duration: 0.3, ease: "back.out(1.6)", immediateRender: false }, when);
      });
      tl.to(node, { opacity: 0, duration: OUT }, out);
    } else if (g.kind === "logo_pop") {
      if (logo) { node = document.createElement("img"); node.src = logo; node.alt = ""; node.style.cssText = "position:absolute;left:50%;top:" + top + "px;width:" + (v ? 640 : 560) * u + "px;margin-left:-" + (v ? 320 : 280) * u + "px;opacity:0;filter:drop-shadow(0 6px 18px rgba(0,0,0,.5));"; }
      else node = plate(t, g.text || "", 92 * u, t.accent, "left:0;right:0;text-align:center;top:" + top + "px;opacity:0;text-shadow:0 6px 24px rgba(0,0,0,.6);");
      o.appendChild(node);
      tl.fromTo(node, { scale: 0.3, opacity: 0 }, { scale: 1, opacity: 1, duration: 0.45, ease: "back.out(2.4)", immediateRender: false }, a)
        .to(node, { scale: 0.85, opacity: 0, duration: OUT, ease: "power2.in" }, out);
    } else if (g.kind === "number") {
      node = plate(t, String(g.value || ""), (v ? 84 : 76) * u, t.bg || "#111", "left:50%;top:" + top + "px;transform-origin:50% 50%;white-space:nowrap;opacity:0;background:" + (t.accent || "#fc0") + ";padding:" + (10 * u) + "px " + (26 * u) + "px;border-radius:" + (8 * u) + "px;");
      o.appendChild(node);
      tl.set(node, { xPercent: -50 }, 0)
        .fromTo(node, { scale: 0.6, opacity: 0 }, { scale: 1, opacity: 1, duration: 0.4, ease: "back.out(2)", immediateRender: false }, a)
        .to(node, { opacity: 0, duration: OUT }, out);
    }
    return node;
  }

  function mount(rootEl, list, tokens, opts) {
    opts = opts || {};
    var W = opts.W || 1080, H = opts.H || 1920, t = tokens || {};
    if (opts.dom !== false) rootEl.textContent = "";   // dom: false = the render page already holds one clip per graphic
    var tl = gsap.timeline({ paused: true });
    (list || []).forEach(function (g) {
      if (g.off) return;
      var o = opts.dom === false ? rootEl.querySelector('[data-gid="' + g.id + '"]') : null;
      if (!o) { o = div("position:absolute;inset:0;pointer-events:none;"); o.dataset.gid = g.id || ""; rootEl.appendChild(o); }
      else o.style.cssText += ";position:absolute;inset:0;pointer-events:none;";
      build(g, o, tl, t, W, H, g.logo || opts.logo);
    });
    tl.set({}, {}, Math.max(0.04, (list || []).reduce(function (m, g) { return Math.max(m, g.end || 0); }, 0)));
    tl.seek(0, false);
    return tl;
  }

  function span(g) { return [g.start, Math.max(g.start + 0.2, g.end)]; }

  var api = { mount: mount, KINDS: KINDS, span: span, OUT: OUT, items: items, ready: ready };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.GraphicsKit = api;
})(typeof window !== "undefined" ? window : this);
