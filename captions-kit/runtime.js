/* captions-kit: the caption engine of VSPackage. One file for every place captions are drawn:
 *   - the render (HyperFrames composition written by `vsp captions build`, static DOM, clips owned by HF),
 *   - the design system review page (preset preview).
 * A preset is data only (captions-kit/presets/*.json or <design system>/captions/*.json); this file holds
 * every animation. Deterministic: no clocks, no randomness, one paused GSAP timeline.
 *
 * Data:  cues = [{id, start, end, lines: [[{t, s, e, w}, ...], ...]}]   (seconds of the composition)
 *        P    = preset already resolved for the format (CaptionsKit.resolve(preset, "9x16"))
 * API:   CaptionsKit.css(P, W, H)            CSS text for #root .cue ...
 *        CaptionsKit.cueHTML(cue, opts)      markup of one cue (Python writes the same markup for the render)
 *        CaptionsKit.mount(root, cues, P, {W, H, manage})  style + DOM (if missing) + fit + timeline -> tl
 *        manage: true when no HyperFrames runtime shows/hides the cues (previews)
 */
(function (g) {
  "use strict";
  var VERSION = "1";

  function isObj(x) { return x && typeof x === "object" && !Array.isArray(x); }
  function merge(a, b) {
    var out = {}, k;
    for (k in a) out[k] = a[k];
    for (k in (b || {})) out[k] = isObj(b[k]) && isObj(out[k]) ? merge(out[k], b[k]) : b[k];
    return out;
  }
  // Defaults of every preset key: a preset lists only what differs.
  var DEFAULTS = {
    font: { family: "sans-serif", weight: 800 },
    size: 72, uppercase: false, letter_spacing: 0, line_height: 1.1,
    color: "#FFFFFF", active: null, active_shadow: null, stroke: { width: 0, color: "#000000" }, shadow: "none",
    box: null,                       // {color, radius (em), pad_x (em), pad_y (em)}: a plate behind each line
    emphasis: { color: "#FFD43B", scale: 1.0,     // words marked by hand ("Wyróżnij")
                family: null, style: null, weight: null, letter_spacing: null, file: null },  // own font (null = the line's)
    alert: { color: "#FF4338", scale: 1.35, dim: 0.55, big_scale: 1.4 },   // words marked red (r) and bigger (g); dim = share of the colour before the word is spoken (highlight variant)
    shade: { enabled: false, color: "#000000", opacity: 0.55, height: 0.45, side: "bottom", ramp: 1 },  // gradient under the captions: a separate layer (ramp: part of the height where it rises)
    area: { y: 0.7, max_width: 0.84, align: "center" },
    split: { max_words: 5, max_chars: 28, max_lines: 2, line_chars: 16, max_dur: 2.6, min_dur: 0.5,
             gap_break: 0.6, hold: 0.25, lead: 0.0, drop_fillers: true },
    anim: { line_in: "rise", in_dur: 0.22, dist: 0.025, ease: "power3.out",
            word: "highlight", highlight: "current", word_dur: 0, line_out: "fade", out_dur: 0.12,
            blur_px: 18,                   // "blur" (line_in, word): start blur in px of the format, filter only while it moves
            slide_px: 0, slide_dur: 0.6, slide_ease: "expo.out",   // word blur/reveal: slide in from the right (0 = off)
            rise_px: 0, rise_dur: 0.35, rise_ease: "power2.out",  // word reveal: fade in rising from rise_px below (px of 1080; 0 = off)
            drop_px: 26, drop_dur: 0.45, drop_ease: "power2.out", fade_dur: 0.12,   // line_in "drop": the whole line settles from above
            shake: null }   // {x, y (px of 1080), period (s)}: slow wiggle of the whole caption layer, deterministic
  };
  function resolve(preset, fmt) {
    var p = merge(DEFAULTS, preset || {});
    if (preset && preset.formats && preset.formats[fmt]) p = merge(p, preset.formats[fmt]);
    delete p.formats;
    return p;
  }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function num(x) { return Math.round(x * 1000) / 1000; }

  function css(P, W, H) {
    var f = P.font, st = P.stroke || {}, a = P.area, box = P.box;
    var fam = '"' + f.family + '", system-ui, sans-serif';
    return [
      ".ck { position: absolute; inset: 0; overflow: hidden; pointer-events: none; }",
      ".ck .cue { position: absolute; left: 0; right: 0; top: " + num(a.y * H) + "px; height: 0; display: flex; align-items: center; justify-content: center; }",
      ".ck .cue-in { display: flex; flex-direction: column; align-items: " + ({ left: "flex-start", right: "flex-end" }[a.align] || "center") + "; max-width: " + num(a.max_width * W) + "px;" +
        " font-family: " + fam + "; font-weight: " + f.weight + "; font-size: " + P.size + "px; line-height: " + P.line_height + ";" +
        " letter-spacing: " + P.letter_spacing + "em; color: " + P.color + "; text-transform: " + (P.uppercase ? "uppercase" : "none") + "; text-align: " + (a.align || "center") + "; }",
      ".ck .ln { display: block; white-space: nowrap;" + (box ? " background: " + box.color + "; border-radius: " + (box.radius || 0) + "em; padding: " + (box.pad_y || 0.08) + "em " + (box.pad_x || 0.25) + "em; margin: 0.04em 0;" : "") + " }",
      "@property --ck-gap { syntax: \"<length>\"; inherits: true; initial-value: 0px; }",
      ".ck .cue-in { --ck-gap: " + num(spaceEm(P) + (P.letter_spacing || 0)) + "em; }",   // a space of the line's face, in px of the (fitted) cue size
      ".ck .w + .w { margin-left: var(--ck-gap); }",
      ".ck .w { display: inline-block; text-shadow: " + (P.shadow || "none") + ";" + (st.width ? " -webkit-text-stroke: " + st.width + "px " + st.color + "; paint-order: stroke fill;" : "") + " }",
      ".ck .w.em { color: " + ((P.emphasis || {}).color || P.color) + "; font-size: " + ((P.emphasis || {}).scale || 1) + "em;" + emCSS(P.emphasis || {}) + " }",
      ".ck .w.em.num { font-size: " + numScale(P) + "em; }",
      // two emphasised words side by side: the gap grows with them, otherwise "bez nich." reads as one word
      ".ck .w.em + .w.em { margin-left: calc(var(--ck-gap) * " + ((P.emphasis || {}).scale || 1) + "); }",
      underlineCSS((P.emphasis || {}).underline),
      ".ck .w.rd { color: " + alertOf(P).color + "; font-size: " + alertOf(P).scale + "em; }",
      ".ck .w.bg { font-size: " + alertOf(P).big_scale + "em; }"
    ].join("\n");
  }
  // emphasis.underline: a bar under every emphasised word, in px-free em of the word, drawn left to right when the word shows
  // (--ck-ul 0 -> 1). A pseudo element of the word: it moves with the line (shake) and needs no extra markup.
  // style "brush": one hand-drawn stroke under the word,
  // a slight arc rising to the right, a thick blunt start tapering to a point, rough edges (turbulence). Drawn by a clip
  // from the left, so the shape is never squashed while it enters.
  var BRUSH = "M3,21 C40,16 80,10 120,7.5 C155,6 182,8.5 198,13 L197.5,14.6 C180,11.5 154,10 121,12 C82,14.5 42,21 6,29 C1.5,28.5 0.8,23 3,21 Z";
  function brushURL(color) {
    var svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 200 32' preserveAspectRatio='none'>" +
      "<filter id='r' x='-5%' y='-30%' width='110%' height='160%'><feTurbulence type='fractalNoise' baseFrequency='0.9 0.35' numOctaves='2' seed='7'/>" +
      "<feDisplacementMap in='SourceGraphic' scale='2.2'/></filter>" +
      "<path filter='url(#r)' fill='" + color + "' d='" + BRUSH + "'/></svg>";
    return "url(\"data:image/svg+xml," + encodeURIComponent(svg) + "\")";
  }
  function underlineCSS(U) {
    if (!U) return "";
    var color = U.color || "#F2313D", brush = U.style === "brush";
    return ".ck .w.em { position: relative; --ck-ul: 1; }\n" +
      ".ck .w.em.ul-cont::after { display: none; }\n" +
      ".ck .w.em::after { content: \"\"; position: absolute; left: " + (U.inset || 0) + "em; right: calc(" + (U.inset || 0) + "em - var(--ck-ul-ext, 0px)); bottom: " + (U.offset != null ? U.offset : -0.06) + "em;" +
      " height: " + (U.height || 0.07) + "em;" +
      (brush ? " background: " + brushURL(color) + " center / 100% 100% no-repeat; clip-path: inset(-20% calc((1 - var(--ck-ul)) * 100%) -20% 0);"
             : " background: " + color + "; border-radius: " + (U.radius || 0) + "em; transform-origin: left center; transform: scaleX(var(--ck-ul));") +
      (U.shadow ? " filter: drop-shadow(" + U.shadow + ");" : "") + " }";
  }
  function underlineIn(tl, ws, s, e, P) {
    var U = (P.emphasis || {}).underline; if (!U) return;
    // One stroke for neighbours: a run of
    // emphasised words next to each other in one line gets one stroke, drawn by its first word under the whole run, after
    // the last word of the run has come in. Measured in layout (offsetLeft), with the hidden cue shown for the measurement.
    var last = {};
    ws.forEach(function (w, i) {
      if (!w.classList.contains("em") || w.classList.contains("ul-cont")) return;
      var j = i;
      while (ws[j + 1] && ws[j + 1].classList.contains("em") && ws[j + 1].parentNode === w.parentNode) j++;
      if (j === i) return;
      var cue = w.closest(".cue"), keep = cue.getAttribute("style") || "";
      cue.style.setProperty("display", "flex", "important"); cue.style.setProperty("visibility", "hidden", "important");
      var ext = (ws[j].offsetLeft + ws[j].offsetWidth) - (w.offsetLeft + w.offsetWidth);
      cue.setAttribute("style", keep);
      w.style.setProperty("--ck-ul-ext", Math.max(0, ext) + "px");
      for (var k = i + 1; k <= j; k++) ws[k].classList.add("ul-cont");
      last[i] = ws[j];
    });
    ws.forEach(function (w, i) {
      if (!w.classList.contains("em") || w.classList.contains("ul-cont")) return;
      var wl = last[i] || w;
      // with a word reveal the stroke starts after the word itself has come in, not after the line
      var w0 = P.anim && (P.anim.word === "reveal" || P.anim.em_center) ? Math.max(s, +wl.dataset.s) : s;
      if (P.anim && P.anim.em_center) w0 += Math.min(P.anim.em_dur || 0.5, 0.6) * 0.6;
      // the stroke always gets time to be seen: a word said near the end of a short cue still draws it, from e - 0.5 s at the latest
      var a0 = Math.min(e, w0 + (U.delay != null ? U.delay : 0.15), Math.max(s, e - Math.max(0.5, (U.dur || 0.4) + 0.05))), d = Math.max(0.01, Math.min(U.dur || 0.4, e - a0));
      tl.set(w, { "--ck-ul": 0 }, s);
      tl.fromTo(w, { "--ck-ul": 0 }, { "--ck-ul": 1, duration: d, ease: U.ease || "power2.out", immediateRender: false }, a0);
    });
  }

  // emphasis.num_scale: an emphasised word with a digit
  // is bigger than the other emphasised words (default: the same as emphasis.scale)
  function numScale(P) { var em = P.emphasis || {}; return em.num_scale || em.scale || 1; }
  function alertOf(P) { return merge(DEFAULTS.alert, P.alert || {}); }
  function dimColor(hex, k) {
    var m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(hex)); if (!m) return hex;
    return "rgba(" + parseInt(m[1], 16) + "," + parseInt(m[2], 16) + "," + parseInt(m[3], 16) + "," + k + ")";
  }
  function isNum(t) { return /\d/.test(String(t || "")); }
  // Width of a space in the line's face, in em (canvas; the font is loaded before mount). 0.25 em without a canvas.
  function spaceEm(P) {
    try {
      var c = document.createElement("canvas").getContext("2d");
      c.font = P.font.weight + " 100px \"" + P.font.family + "\", system-ui, sans-serif";
      return Math.round(c.measureText(" ").width * 10) / 1000;
    } catch (e) { return 0.25; }
  }
  // The emphasised word's own face (Newsreader Italic in a Space Grotesk line): only the keys the preset sets.
  function emCSS(em) {
    return (em.family ? ' font-family: "' + em.family + '", serif;' : "") + (em.style ? " font-style: " + em.style + ";" : "") +
      (em.weight ? " font-weight: " + em.weight + ";" : "") + (em.letter_spacing != null ? " letter-spacing: " + em.letter_spacing + "em;" : "");
  }

  // Markup of one cue. opts.clip: HyperFrames clip attributes (render). Words keep their own times.
  function cueHTML(c, opts) {
    opts = opts || {};
    var attrs = ' class="cue' + (opts.clip ? " clip" : "") + '" id="cue-' + esc(c.id) + '"';
    // c.y: this cue's own height (fraction of the frame) instead of area.y, e.g. under the chin of a big face
    if (c.y != null) attrs += ' style="top: ' + num(c.y * 100) + '%"';
    if (opts.clip) attrs += ' data-start="' + num(c.start) + '" data-duration="' + num(Math.max(0.04, c.end - c.start)) + '" data-track-index="1"';
    var lines = c.lines.map(function (ln) {
      return '<div class="ln">' + ln.map(function (w) {
        return '<span class="w' + (w.x ? " em" : "") + (w.r ? " rd" : "") + (w.g ? " bg" : "") + '" data-s="' + num(w.s) + '" data-e="' + num(w.e) + '">' + esc(w.t) + "</span>";
      }).join("") + "</div>";   // no text spaces: the HyperFrames render dropped the one before a line's last word; the gap is .w + .w margin
    }).join("");
    return "<div" + attrs + '><div class="cue-in">' + lines + "</div></div>";
  }

  // Shrink a cue whose longest line is wider than the area (canvas metrics, no layout reads in the timeline).
  var canvas = null;
  function fit(root, cues, P, W) {
    canvas = canvas || document.createElement("canvas");
    var ctx = canvas.getContext("2d"), maxW = P.area.max_width * W, pad = P.box ? 2 * (P.box.pad_x || 0.25) : 0;
    ctx.font = P.font.weight + " " + P.size + 'px "' + P.font.family + '", system-ui, sans-serif';
    cues.forEach(function (c) {
      var el = root.querySelector("#cue-" + c.id + " .cue-in"); if (!el) return;
      var widest = 0;
      c.lines.forEach(function (ln) {
        if (ln.some(function (w) { return w.x || w.xa || w.r || w.g; })) { widest = Math.max(widest, lineWidth(ctx, ln, P) + pad * P.size); return; }
        var t = ln.map(function (w) { return w.t; }).join(" ");
        if (P.uppercase) t = t.toUpperCase();
        widest = Math.max(widest, ctx.measureText(t).width + P.letter_spacing * P.size * t.length + pad * P.size);
      });
      el.style.fontSize = (widest > maxW ? Math.floor(P.size * maxW / widest) : P.size) + "px";
    });
  }

  // Width of a line with emphasised words: each word in its own face and size, spaces in the line's face.
  function lineWidth(ctx, ln, P) {
    var em = P.emphasis || {}, base = P.font.weight + " " + P.size + 'px "' + P.font.family + '", system-ui, sans-serif';
    function emFont(sz) { return (em.style || "normal") + " " + (em.weight || P.font.weight) + " " + sz + 'px "' + (em.family || P.font.family) + '", serif'; }
    var ls = em.letter_spacing != null ? em.letter_spacing : P.letter_spacing, sp = ctx.measureText(" ").width, wd = 0;
    ln.forEach(function (w, i) {
      var t = P.uppercase ? w.t.toUpperCase() : w.t;
      var al = alertOf(P), rg = w.r || w.g, x = !rg && (w.x || w.xa), sz = P.size * (w.r ? al.scale : w.g ? al.big_scale : x && isNum(t) ? numScale(P) : (em.scale || 1));
      ctx.font = x ? emFont(sz) : rg ? P.font.weight + " " + sz + 'px "' + P.font.family + '", system-ui, sans-serif' : base;
      wd += ctx.measureText(t).width + (x ? ls * sz : P.letter_spacing * P.size) * t.length + (i ? sp * (x && ln[i - 1].x && !(ln[i - 1].r || ln[i - 1].g) ? (em.scale || 1) : 1) + P.letter_spacing * P.size : 0);
    });
    ctx.font = base;
    return wd;
  }

  function build(root, cues, P, opts) {
    var A = P.anim, H = opts.H, tl = gsap.timeline({ paused: true });
    var su = Math.min(opts.W || H, H) / 1080;   // slide_px is in px of 1080 (short side)
    cues.forEach(function (c) {
      var el = root.querySelector("#cue-" + c.id); if (!el) return;
      var inn = el.querySelector(".cue-in"), ws = Array.prototype.slice.call(el.querySelectorAll(".w"));
      var s = c.start, e = Math.max(c.end, s + 0.04);
      if (opts.manage) { gsap.set(el, { autoAlpha: 0 }); tl.set(el, { autoAlpha: 0 }, 0); tl.set(el, { autoAlpha: 1 }, s); tl.set(el, { autoAlpha: 0 }, e); }
      var dIn = Math.min(A.in_dur, (e - s) / 2), dOut = Math.min(A.out_dur, (e - s) / 3);
      if (A.line_in === "fade") tl.fromTo(inn, { opacity: 0 }, { opacity: 1, duration: dIn, ease: "none" }, s);
      else if (A.line_in === "rise") tl.fromTo(inn, { opacity: 0, y: A.dist * H }, { opacity: 1, y: 0, duration: dIn, ease: A.ease }, s);
      else if (A.line_in === "pop") tl.fromTo(inn, { opacity: 0, scale: 0.85 }, { opacity: 1, scale: 1, duration: dIn, ease: "back.out(2)" }, s);
      else if (A.line_in === "blur") blurIn(tl, inn, s, dIn, A);
      // the whole line appears in ~3 frames
      // (fade_dur) and settles from ~26 px above (px of 1080) in ~0.45 s with power2.out; the next line cuts in hard.
      else if (A.line_in === "drop") {
        tl.fromTo(inn, { opacity: 0 }, { opacity: 1, duration: Math.max(0.01, Math.min(A.fade_dur || 0.12, e - s)), ease: "none", immediateRender: false }, s);
        tl.fromTo(inn, { y: -(A.drop_px || 0) * su }, { y: 0, duration: Math.max(0.01, Math.min(A.drop_dur || 0.45, e - s)), ease: A.drop_ease || "power2.out", immediateRender: false }, s);
      }
      if (A.shake) shake(tl, el, s, e, A.shake, su);
      if (A.em_center) emCenter(tl, el, s, e, A, su);
      if (A.word === "blur") {   // every word from blur and opacity 0, no move, no scale; stays sharp till the line goes
        var lead = A.lead != null ? A.lead : ((P.split || {}).lead || 0), wd = A.word_dur || 0.26;
        var at = ws.map(function (w) { return Math.max(s, +w.dataset.s - lead); });
        ws.forEach(function (w, i) { blurIn(tl, w, at[i], Math.max(0.01, Math.min(wd, e - at[i])), A); slideIn(tl, w, at[i], A, su); });
        if (P.active && P.active !== P.color) highlight(tl, ws, at, s, e, P, A, 0);   // colour of the spoken word, if the preset has one
      } else if (A.word === "highlight" && P.active) {
        highlight(tl, ws, ws.map(function (w) { return Math.max(s, +w.dataset.s); }), s, e, P, A, A.word_dur);
      } else if (A.word === "reveal") {
        ws.forEach(function (w) { var a0 = Math.max(s, +w.dataset.s);
          // every word stands
          // at its place in the finished centred line; a plain word cuts in on its frame (reveal_cut), an emphasised one
          // is bigger and rises from ~50 px below with a short blur, settling in ~5 frames (em_rise_px, em_blur_px, em_dur).
          if (A.em_rise_px && w.classList.contains("em")) {
            var de = Math.max(0.01, Math.min(A.em_dur || 0.17, e - a0));
            tl.fromTo(w, { autoAlpha: 1, y: A.em_rise_px * su, filter: "blur(" + ((A.em_blur_px || 0) * su) + "px)" },
              { y: 0, filter: "blur(0px)", duration: de, ease: A.em_ease || "power3.out", immediateRender: false }, a0);
            tl.set(w, { filter: "none" }, a0 + de);
            tl.set(w, { autoAlpha: 0 }, s); tl.set(w, { autoAlpha: 1 }, a0);
          } else if (A.reveal_cut) { tl.set(w, { autoAlpha: 0 }, s); tl.set(w, { autoAlpha: 1 }, a0); }
          else if (A.rise_px) tl.fromTo(w, { opacity: 0, y: A.rise_px * su }, { opacity: 1, y: 0, duration: Math.max(0.01, Math.min(A.rise_dur || 0.35, e - a0)), ease: A.rise_ease || "power2.out" }, a0);   // the word rises gently from below
          else tl.fromTo(w, { opacity: 0 }, { opacity: 1, duration: 0.06, ease: "none" }, a0);
          slideIn(tl, w, a0, A, su); });
      } else if (A.word === "pop") {
        ws.forEach(function (w) { tl.fromTo(w, { scale: 1 }, { scale: 1.12, duration: 0.08, yoyo: true, repeat: 1, ease: "power1.out" }, Math.max(s, +w.dataset.s)); });
      }
      countUp(tl, ws, s, e, P, A);
      underlineIn(tl, ws, s, e, P);
      if (A.line_out === "fade" && dOut > 0) tl.to(inn, { opacity: 0, duration: dOut, ease: "none" }, e - dOut);
      else if (A.line_out === "drop" && dOut > 0) tl.to(inn, { opacity: 0, y: A.dist * H, duration: dOut, ease: "power2.in" }, e - dOut);
      else if (A.line_out === "slide" && dOut > 0) tl.to(inn, { x: -(opts.W || 1080), duration: dOut, ease: "power3.in" }, e - dOut);   // the whole line leaves to the left (the way words settle), no fade
    });
    return tl;
  }

  // the line comes in whole; an emphasised word said later than the line start waits, the visible words
  // stand centred without it, and when the word is said they glide (ease in-out) to their places in the full line while
  // the word rises from em_rise_px below, out of a blur (em_blur_px), also in-out. An emphasised word at the line start
  // comes in with the line the same way. Moves the .w words (x, y); the line's own entrance and shake move other boxes.
  function emCenter(tl, el, s, e, A, su) {
    var ease = A.em_ease || "power2.inOut", dur = A.em_dur || 0.5, rise = (A.em_rise_px || 0) * su, blur = (A.em_blur_px || 0) * su;
    Array.prototype.forEach.call(el.querySelectorAll(".ln"), function (ln) {
      var ws = Array.prototype.slice.call(ln.querySelectorAll(".w")); if (!ws.length) return;
      var at = ws.map(function (w) { return Math.max(s, +w.dataset.s); });
      var late = ws.map(function (w, i) { return w.classList.contains("em") && at[i] > s + 0.08; });
      // width each word adds to the line: its box plus the gap before it
      // the cue is a HyperFrames clip, hidden (display: none) while the timeline is built: show it for the measurement only
      var keep = el.getAttribute("style") || "";
      el.style.setProperty("display", "flex", "important"); el.style.setProperty("visibility", "hidden", "important");
      var add = ws.map(function (w, i) { return w.getBoundingClientRect().width + (i ? parseFloat(getComputedStyle(w).marginLeft) || 0 : 0); });
      el.setAttribute("style", keep);
      // shift of the line while the late words from index j on are still hidden: half their width (the line stays centred)
      function hidden(t) { var h = 0; ws.forEach(function (w, i) { if (late[i] && at[i] > t + 1e-6) h += add[i]; }); return h / 2; }
      var steps = ws.map(function (w, i) { return late[i] ? at[i] : null; }).filter(function (x) { return x !== null; })
        .sort(function (x, y) { return x - y; }).filter(function (x, i, arr) { return !i || x !== arr[i - 1]; });
      ws.forEach(function (w, i) {
        // a late word appears where the line still is (right of the centred words) and glides with it, like "000" in
        // "60 000 osób": no overlap while the line opens
        var t0 = late[i] ? at[i] : s, x0 = late[i] ? hidden(t0 - 1e-3) : hidden(s);
        tl.set(w, { x: x0 }, s);
        steps.forEach(function (t) { if (t > t0 - 2e-3 && t > s + 1e-6 && t < e) tl.to(w, { x: hidden(t), duration: Math.max(0.01, Math.min(dur, e - t)), ease: ease, immediateRender: false }, t); });
        if (!w.classList.contains("em")) return;
        var d = Math.max(0.01, Math.min(dur, e - t0));
        if (late[i]) { tl.set(w, { autoAlpha: 0 }, s); }
        tl.fromTo(w, { autoAlpha: 0, y: rise, filter: "blur(" + blur + "px)" }, { autoAlpha: 1, y: 0, filter: "blur(0px)", duration: d, ease: ease, immediateRender: false }, t0);
        tl.set(w, { filter: "none" }, t0 + d);
      });
    });
  }

  // emphasis.count: an emphasised word
  // with digits ("69%", "86", "6") counts up from 0 to its value while it enters. Tabular figures and figure spaces
  // (U+2007) for the digits not yet reached keep the word's width, so the centred line never moves.
  var NUMW = /^(\D*?)(\d+(?:[.,]\d+)?)(\D*)$/;
  var MONTH = /^(stycz|lut|mar[cz]|kwie|maj|czerw|lip|sierp|wrze|pa[zź]dzier|listopad|grud|jan|feb|apr|may|jun|jul|aug|sep|oct|nov|dec)/i;
  function countUp(tl, ws, s, e, P, A) {
    var d = +((P.emphasis || {}).count || 0); if (!(d > 0)) return;
    var lead = A.lead != null ? A.lead : ((P.split || {}).lead || 0);
    ws.forEach(function (w, i) {
      if (!w.classList.contains("em")) return;
      var full = w.textContent, m = full.match(NUMW); if (!m) return;
      if (ws[i + 1] && MONTH.test(ws[i + 1].textContent)) return;   // a date ("15 lutego") does not count
      var raw = m[2], sep = raw.indexOf(",") >= 0 ? "," : ".", dec = (raw.split(/[.,]/)[1] || "").length, val = parseFloat(raw.replace(",", "."));
      if (!(val > 0)) return;
      w.style.fontVariantNumeric = "tabular-nums";
      // Whole-line entrance (no word blur/reveal): the number is visible from the first frame of the line, so it counts from
      // that frame and never shows its final value first.
      // The count starts once the line has entered (blur/fade/rise/pop): during the entrance the 0 stands, so it is read
      // as "0" before it counts.
      var whole = !(A.word === "blur" || A.word === "reveal");
      var dIn = A.line_in && A.line_in !== "none" ? Math.min(A.in_dur || 0, (e - s) / 2) : 0;
      var o = { k: 0 }, a0 = whole ? s + dIn : Math.max(s, +w.dataset.s - lead), dur = Math.max(0.05, Math.min(d, e - a0 - 0.1));
      function put() { var t = (val * o.k).toFixed(dec).replace(".", sep); while (t.length < raw.length) t = "\u2007" + t; w.textContent = m[1] + t + m[3]; }
      put();   // zero state straight away: whatever frame is rendered or seeked first, the word never holds the full number
      tl.fromTo(o, { k: 0 }, { k: 1, duration: dur, ease: "power2.out", onUpdate: put, onStart: put, immediateRender: false }, a0);
      tl.set(o, { k: 1, onComplete: function () { w.textContent = full; } }, a0 + dur);
    });
  }

  // Slow wiggle of the captions. One motion for the whole layer: the offset is a function of
  // the composition time (two sines per axis, fixed phases), so a new line continues the movement instead of restarting it.
  // Sampled every 1/12 s into keyframes: no callbacks (the renderer may seek with events suppressed), the same frame always
  // gets the same offset. Moves the .ln lines, never the .cue box: that one is a HyperFrames clip and the renderer owns it.
  function shake(tl, el, s, e, K, su) {
    var lns = el.querySelectorAll(".ln"); if (!lns.length) return;
    var ax = (K.x || 0) * su, ay = (K.y || 0) * su, w = 2 * Math.PI / (K.period || 2.4), d = e - s;
    function at(t) { return { x: num(ax * (0.65 * Math.sin(w * t + 0.7) + 0.35 * Math.sin(1.73 * w * t + 2.1))),
                              y: num(ay * (0.65 * Math.sin(0.91 * w * t + 4.0) + 0.35 * Math.sin(1.37 * w * t + 5.3))) }; }
    var n = Math.max(1, Math.ceil(d * 12)), kf = [];
    for (var i = 1; i <= n; i++) { var k = at(s + d * i / n); k.duration = d / n; k.ease = "none"; kf.push(k); }
    var k0 = at(s);
    tl.set(lns, { x: k0.x, y: k0.y }, s);
    tl.to(lns, { keyframes: kf, immediateRender: false }, s);
  }

  // From blur(blur_px) and invisible to sharp; then filter: none (a filter costs every frame in headless Chrome).
  // autoAlpha: a word waiting for its turn is visibility: hidden, so it is not painted at all.
  function blurIn(tl, el, at, dur, A) {
    var px = A.blur_px == null ? 18 : A.blur_px;
    tl.fromTo(el, { autoAlpha: 0, filter: "blur(" + px + "px)" }, { autoAlpha: 1, filter: "blur(0px)", duration: dur, ease: A.ease || "power2.out" }, at);
    tl.set(el, { filter: "none" }, at + dur);
  }

  // The word starts slide_px (px of 1080) to the right and settles left in slide_dur
  // . Only with anim.slide_px; a preset without it moves exactly as before.
  function slideIn(tl, el, at, A, su) {
    if (!A.slide_px) return;
    tl.fromTo(el, { x: A.slide_px * su }, { x: 0, duration: Math.max(0.01, A.slide_dur || 0.6), ease: A.slide_ease || "expo.out" }, at);
  }

  // Colour of the spoken word: current (back to the base at the next word) or spoken (stays). at[i] = start of word i.
  function highlight(tl, ws, at, s, e, P, A, dur) {
    ws.forEach(function (w, i) {
      var ws_ = at[i], next = i + 1 < ws.length ? Math.max(ws_, at[i + 1]) : e;
      var rd = w.classList.contains("rd"), al = alertOf(P);
      var base = rd ? al.color : w.classList.contains("em") ? ((P.emphasis || {}).color || P.color) : P.color;
      var on = { color: rd ? al.color : P.active };
      if (rd) tl.set(w, { color: dimColor(al.color, al.dim) }, s);   // red waits dimmed, lights up when spoken
      if (P.active_shadow) on.textShadow = P.active_shadow;   // glow only on spoken words
      if (dur) tl.to(w, Object.assign({ duration: Math.min(dur, Math.max(0.01, next - ws_)), ease: "none" }, on), ws_);
      else tl.set(w, on, ws_);
      if (A.highlight === "current" && next < e) tl.set(w, P.active_shadow ? { color: base, textShadow: P.shadow || "none" } : { color: base }, next);
    });
  }

  // The gradient under the captions (a separate layer in Resolve): CSS background for previews.
  function shadeCSS(P) {
    var sh = P.shade || {}; if (!sh.enabled) return "none";
    var c = sh.color || "#000000", a = sh.opacity == null ? 0.55 : sh.opacity, h = Math.max(0.05, Math.min(1, sh.height || 0.45));
    var r = parseInt(c.slice(1, 3), 16), g = parseInt(c.slice(3, 5), 16), b = parseInt(c.slice(5, 7), 16), rgba = "rgba(" + r + "," + g + "," + b + ",";
    var dir = sh.side === "top" ? "to top" : "to bottom", rp = h * Math.max(0.05, Math.min(1, sh.ramp == null ? 1 : sh.ramp));
    return "linear-gradient(" + dir + ", " + rgba + "0) " + ((1 - h) * 100).toFixed(1) + "%, " + rgba + a + ") " + ((1 - h + rp) * 100).toFixed(1) + "%, " + rgba + a + ") 100%)";
  }
  // Font strings to wait for before mount (document.fonts.load): the line's face and the emphasised word's.
  function fonts(P) {
    var em = P.emphasis || {}, out = [P.font.weight + ' 40px "' + P.font.family + '"'];
    if (em.family || em.style || em.weight) out.push((em.style || "normal") + " " + (em.weight || P.font.weight) + ' 40px "' + (em.family || P.font.family) + '"');
    return out;
  }
  // emphasis.auto "numbers" ("36 tysięcy", "ponad 100 książek"): a word with a
  // digit and the magnitude word right after it get the emphasis (class em) on top of the words marked by hand.
  // Same rule in the render (static DOM from Python), the storyboard and the review page: done here, before fit().
  var MAGNITUDE = /^(tys\.?|tysi[^\s.,!?:;]*|mln|mld|milion[^\s.,!?:;]*|miliard[^\s.,!?:;]*|procent[^\s.,!?:;]*|%|k|thousand|million[^\s.,!?:;]*|billion[^\s.,!?:;]*|percent)[.,!?:;]*$/i;
  function autoEmphasis(root, cues, P) {
    var em = P.emphasis || {};
    if (em.auto !== "numbers") return;
    cues.forEach(function (c) {
      var prevNum = false, flat = [];
      c.lines.forEach(function (ln) { ln.forEach(function (w) { flat.push(w); }); });
      flat.forEach(function (w) {
        var t = String(w.t || "").trim(), isNum = /\d/.test(t), isMag = prevNum && MAGNITUDE.test(t);
        w.xa = isNum || isMag;   // own key: the storyboard keeps x (Wyróżnij) as the user set it
        prevNum = w.xa;
      });
      var el = root.querySelector("#cue-" + c.id); if (!el) return;
      var ws = el.querySelectorAll(".w");
      flat.forEach(function (w, i) { if (w.xa && ws[i]) ws[i].classList.add("em"); });
    });
  }

  function mount(root, cues, P, opts) {
    var W = opts.W, H = opts.H, id = "ck-style-" + (root.id || "root");
    var st = document.getElementById(id);
    if (!st) { st = document.createElement("style"); st.id = id; document.head.appendChild(st); }
    st.textContent = css(P, W, H).replace(/\.ck /g, "#" + root.id + " ");
    if (opts.dom !== false) root.innerHTML = cues.map(function (c) { return cueHTML(c, {}); }).join("");
    autoEmphasis(root, cues, P);
    Array.prototype.forEach.call(root.querySelectorAll(".w.em"), function (w) { if (isNum(w.textContent)) w.classList.add("num"); });
    fit(root, cues, P, W);
    var tl = build(root, cues, P, { W: W, H: H, manage: !!opts.manage });
    if (opts.moves && opts.moves.length) moveLayer(root, cues, P, opts.moves, H, tl, opts.dur);
    return tl;
  }

  // moves: [{start, end, y, d, in, out}] (seconds of the composition): between start and end every cue sits at height y
  // (fraction of the frame) instead of its own; it travels there in d s from start (in: false = already there) and back
  // in the d s before end (out: false = stays). Same curve and time as the split card.
  // Pure function of the time (seek-safe), one proxy tween over the whole composition.
  function moveLayer(root, cues, P, moves, H, tl, dur) {
    var els = cues.map(function (c) {
      var el = root.querySelector("#cue-" + c.id);
      var inn = el && el.querySelector(".cue-in");
      if (inn) inn.style.position = "relative";
      return inn ? { el: inn, y: c.y != null ? c.y : P.area.y } : null;
    }).filter(Boolean);
    var ease = gsap.parseEase("power3.inOut");
    function at(t) {
      for (var i = 0; i < moves.length; i++) {
        var m = moves[i], d = m.d || 0.7;
        if (t < m.start || t > m.end) continue;
        var a = m["in"] === false ? 1 : (t - m.start) / d, b = m.out === false ? 1 : (m.end - t) / d;
        return { k: ease(Math.max(0, Math.min(1, a, b))), y: m.y };
      }
      return null;
    }
    function put(t) {
      var r = at(t);
      // relative top of .cue-in, never the .cue clip itself: HyperFrames lays out clip elements (a transform or a px
      // top on .cue sent the lines to the bottom of the frame in the render)
      els.forEach(function (e) { e.el.style.top = (r ? num((r.y - e.y) * H * r.k) : 0) + "px"; });
    }
    var D = dur || tl.duration(), o = { t: 0 };
    put(0);
    tl.fromTo(o, { t: 0 }, { t: D, duration: D, ease: "none", immediateRender: false, onUpdate: function () { put(o.t); } }, 0);
  }

  g.CaptionsKit = { version: VERSION, defaults: DEFAULTS, merge: merge, resolve: resolve, css: css, cueHTML: cueHTML, fit: fit, build: build, mount: mount, shadeCSS: shadeCSS, fonts: fonts };
})(typeof window !== "undefined" ? window : this);
