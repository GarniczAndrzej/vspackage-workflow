"""vsp ds: list, check, scaffold, review and approve design systems (the interview is the skill nowy-design-system).

  vsp ds list | check NAZWA
  vsp ds new NAZWA [--extends RODZIC] [--description ...] [--test]   szkielet z _template (--test: do usunięcia)
  vsp ds page NAZWA          strona do akceptu: design-systems/NAZWA/review/index.html + data.json (Artifact,
                             capabilities {"db": {}, "user": {}}); użytkownik klika "Akceptuję" -> doc approval/main
  vsp ds feedback NAZWA --from feedback.json    uwagi "co nie gra?" i wybrane warianty (ArtifactData get feedback/main)
  vsp ds approve NAZWA [--from approval.json]   po akcepcie (ArtifactData get approval/main albo okno pytań)
  vsp ds remove NAZWA        tylko design system testowy (system.json "test": true), po zgodzie użytkownika
"""
import argparse
import html
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vsplib  # noqa: E402

REQUIRED = ["system.json", "README.md", "edit.md", "zooms.md", "effects.md", "sound.md", "ai.md",
            "graphics", "captions"]
RULE_FILES = ["reels", "horizontal", "captions", "zooms", "effects"]


def cmd_list(a):
    for name in vsplib.ds_list():
        ds = vsplib.load_json(os.path.join(vsplib.ds_dir(name), "system.json"))
        print("%-24s %-9s extends=%-18s %s" % (name, ds.get("status", "?"), ds.get("extends") or "-",
                                               ds.get("description", "")))


def check(name):
    """Problems that stop a job (errors) and things to finish (warnings)."""
    errors, warnings = [], []
    if not vsplib.ds_exists(name):
        return ["design system %s nie istnieje" % name], []
    d = vsplib.ds_dir(name)
    for f in REQUIRED:
        if not os.path.exists(os.path.join(d, f)):
            errors.append("brak %s" % f)
    try:
        ds = vsplib.load_ds(name)
    except ValueError as e:
        return errors + [str(e)], warnings
    for r in ds.get("rules", []):
        if r not in RULE_FILES:
            errors.append("nieznany plik zasad %r (są: %s)" % (r, ", ".join(RULE_FILES)))
    fmts = vsplib.config()["defaults"]["formats"]
    for f in ds.get("formats", []):
        if f not in fmts:
            errors.append("nieznany format %r" % f)
    if ds.get("status") != "approved":
        warnings.append("status %r: design system nie jest jeszcze zaakceptowany" % ds.get("status"))
    preset = ds.get("captions", {}).get("preset")
    if not preset:
        warnings.append("brak presetu napisów (system.json -> captions.preset)")
    else:
        try:
            vsplib.caption_preset(preset, ds)
        except SystemExit as e:
            errors.append(str(e))
    if ds.get("test"):
        warnings.append("design system testowy (do usunięcia po teście: vsp ds remove %s)" % name)
    return errors, warnings


def cmd_check(a):
    errors, warnings = check(a.name)
    for e in errors:
        print("BŁĄD  %s" % e)
    for w in warnings:
        print("UWAGA %s" % w)
    if not errors and not warnings:
        print("OK %s" % a.name)
    sys.exit(1 if errors else 0)


def cmd_new(a):
    name = vsplib.slugify(a.name)
    dst = vsplib.ds_dir(name)
    if os.path.exists(dst):
        raise SystemExit("Design system %s już istnieje" % name)
    if a.extends:
        if not vsplib.ds_exists(a.extends):
            raise SystemExit("Rodzic %s nie istnieje" % a.extends)
        parent = vsplib.load_json(os.path.join(vsplib.ds_dir(a.extends), "system.json"))
        if parent.get("extends"):
            raise SystemExit("%s sam rozszerza %s: dozwolony jest tylko jeden poziom" % (a.extends, parent["extends"]))
    shutil.copytree(os.path.join(vsplib.config()["design_systems_dir"], "_template"), dst)
    path = os.path.join(dst, "system.json")
    ds = vsplib.load_json(path)
    ds.update({"name": name, "extends": a.extends, "description": a.description or ""})
    if a.test:
        ds["test"] = True
    vsplib.save_json(path, ds)
    print(dst)


def cmd_approve(a):
    errors, _ = check(a.name)
    if errors:
        raise SystemExit("Nie można zaakceptować %s: %s" % (a.name, "; ".join(errors)))
    path = os.path.join(vsplib.ds_dir(a.name), "system.json")
    ds = vsplib.load_json(path)
    how = "okno pytań"
    if a.src:
        raw = vsplib.load_json(a.src)
        raw = raw["data"] if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
        if not raw.get("approved"):
            raise SystemExit("Na stronie akceptu design systemu nie ma akceptu (approved=false)")
        if raw.get("version") != ds.get("review_version"):
            raise SystemExit("Akcept dotyczy innej wersji strony (%s, teraz %s): opublikuj stronę ponownie"
                             % (raw.get("version"), ds.get("review_version")))
        how = "strona akceptu %s" % raw.get("at", "")
        if raw.get("note"):
            print("uwaga użytkownika: %s" % raw["note"])
    ds.update({"status": "approved", "approved": vsplib.today(), "approved_via": how})
    vsplib.save_json(path, ds)
    print("%s zaakceptowany %s (%s)" % (a.name, ds["approved"], how))


def cmd_feedback(a):
    """What the user wrote under the demos ("co nie gra?") and the picked variants; choices go to system.json."""
    raw = vsplib.load_json(a.src)
    raw = raw["data"] if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
    path = os.path.join(vsplib.ds_dir(a.name), "system.json")
    ds = vsplib.load_json(path)
    if raw.get("version") != ds.get("review_version"):
        print("uwaga: uwagi dotyczą wersji strony %s, teraz %s" % (raw.get("version"), ds.get("review_version")))
    notes = {k: v for k, v in (raw.get("notes") or {}).items() if (v or "").strip()}
    choices = raw.get("choices") or {}
    for k, v in sorted(notes.items()):
        print("UWAGA  %s: %s" % (k, v.strip()))
    for g, v in sorted(choices.items()):
        print("WYBÓR  %s = %s" % (g, v))
    if choices:
        ds.setdefault("choices", {}).update(choices)
        if "captions" in choices:
            ds.setdefault("captions", {})["variant"] = choices["captions"]
        vsplib.save_json(path, ds)
    if not notes and not choices:
        print("brak uwag i wyborów")


def cmd_remove(a):
    d = vsplib.ds_dir(a.name)
    ds = vsplib.load_json(os.path.join(d, "system.json"))
    if not ds.get("test"):
        raise SystemExit("%s nie jest testowy: design systemy usuwa tylko użytkownik" % a.name)
    users = []
    root = vsplib.config()["jobs_dir"]
    for j in os.listdir(root):
        p = os.path.join(root, j, "job.json")
        if os.path.isfile(p) and vsplib.load_json(p).get("design_system") == a.name:
            users.append(j)
    if users and not a.force:
        raise SystemExit("Design system %s jest w jobach: %s (--force po zgodzie użytkownika)" % (a.name, ", ".join(users)))
    shutil.rmtree(d)
    print("usunięty %s" % d)


# ---------- review page (artifact for the user's accept) ----------

AREAS = [("README.md", "Zasady"), ("edit.md", "Montaż"), ("zooms.md", "Zbliżenia"), ("captions/README.md", "Napisy"),
         ("graphics/README.md", "Grafiki"), ("effects.md", "Efekty"), ("sound.md", "Dźwięk"), ("ai.md", "AI")]
SAMPLE = {"pl": "Dzisiaj pokażę wam, jak developer w trzy dni buduje zespół agentów. To działa zaskakująco dobrze.",
          "en": "Today I will show you how a developer builds a team of agents in three days. It works surprisingly well."}
SAMPLE_EM = {"pl": "agentów", "en": "agents"}   # the word marked as emphasis when the preset has emphasis.family


def md_html(text):
    """Tiny Markdown for the review page: headings, lists, tables, paragraphs, **bold**, `code`."""
    def inline(t):
        t = html.escape(t, quote=False)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        return re.sub(r"`(.+?)`", r"<code>\1</code>", t)
    out, para, lst, table = [], [], [], []

    def flush():
        if para:
            out.append("<p>%s</p>" % inline(" ".join(para)))
            para.clear()
        if lst:
            out.append("<ul>%s</ul>" % "".join("<li>%s</li>" % inline(x) for x in lst))
            lst.clear()
        if table:
            rows = [r for r in table if not re.match(r"^\|?[\s:|-]+\|?$", r)]
            cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
            if cells:
                head = "".join("<th>%s</th>" % inline(c) for c in cells[0])
                body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in r) for r in cells[1:])
                out.append('<div class="tw"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, body))
            table.clear()
    for line in text.splitlines():
        s = line.strip()
        if not s:
            flush()
        elif s.startswith("#"):
            flush()
            lvl = min(4, len(s) - len(s.lstrip("#")) + 1)
            out.append("<h%d>%s</h%d>" % (lvl, inline(s.lstrip("#").strip()), lvl))
        elif s.startswith("|"):
            if para or lst:
                flush()
            table.append(s)
        elif re.match(r"^[-*] ", s):
            if para or table:
                flush()
            lst.append(s[2:])
        else:
            if table:
                flush()
            para.append(s)
    flush()
    return "\n".join(out)


def cmd_page(a):
    name = a.name
    d = vsplib.ds_dir(name)
    path = os.path.join(d, "system.json")
    raw = vsplib.load_json(path)
    ds = vsplib.load_ds(name)
    errors, warnings = check(name)
    sections = []
    for f, title in AREAS:
        p = os.path.join(d, f)
        if not os.path.exists(p) and ds.get("extends"):
            p = os.path.join(vsplib.ds_dir(ds["extends"]), f)
        text = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
        sections.append({"id": re.sub(r"\W+", "-", f.split("/")[0].replace(".md", "")), "title": title,
                         "html": md_html(text) if text.strip() else '<p class="empty">Brak opisu.</p>'})
    cap = None
    preset_name = (ds.get("captions") or {}).get("preset")
    if preset_name:
        pname, preset, where = vsplib.caption_preset(preset_name, ds)
        fmts = vsplib.config()["defaults"]["formats"]
        cap = {"name": pname, "from": where, "preset": preset, "label": preset.get("label", ""),
               "formats": {f: fmts[f] for f in ds.get("formats", []) if f in fmts},
               "google": (preset.get("font") or {}).get("google"), "temporary": bool(preset.get("temporary")),
               "variants": (ds.get("captions") or {}).get("variants") or [], "variant": (ds.get("captions") or {}).get("variant")}
    version = vsplib.now()
    raw["review_version"] = version
    vsplib.save_json(path, raw)
    out = os.path.join(d, "review")
    os.makedirs(out, exist_ok=True)
    # reference frames (references/frame-<format>.jpg), clips, rotoscope masks (roto-<format>.mp4: colour | mask side by side)
    # and the logo: the demos play over real material
    refs, files = {}, {}
    rdir = os.path.join(out, "ref")
    if os.path.isdir(rdir):
        shutil.rmtree(rdir)
    for base in [d] + ([vsplib.ds_dir(ds["extends"])] if ds.get("extends") else []):
        src = os.path.join(base, "references")
        for f in sorted(os.listdir(src)) if os.path.isdir(src) else []:
            m = re.match(r"^((frame|clip|ref|roto)-([\w-]+)|logo)\.(jpe?g|png|svg|mp4|mov)$", f)
            key = m and ({"frame": m.group(3), "clip": "clip-" + str(m.group(3)), "ref": "ref-" + str(m.group(3)),
                          "roto": "roto-" + str(m.group(3))}.get(m.group(2)) or "logo")
            if key and key not in refs:
                os.makedirs(rdir, exist_ok=True)
                shutil.copy(os.path.join(src, f), os.path.join(rdir, f))
                refs[key] = "ref/" + f
                files["ref/" + f] = os.path.join(rdir, f)
    data = {"name": name, "version": version, "description": ds.get("description", ""), "status": ds.get("status"),
            "test": bool(ds.get("test")), "extends": ds.get("extends"), "formats": ds.get("formats", []),
            "rules": ds.get("rules", []), "tracks": ds.get("tracks", {}), "sound": ds.get("sound", {}),
            "ai": ds.get("ai", {}), "zooms": ds.get("zooms", {}), "graphics": ds.get("graphics", {}),
            "effects": ds.get("effects", {}), "edit": ds.get("edit", {}), "refs": refs, "choices": ds.get("choices", {}),
            "sizes": {f: vsplib.config()["defaults"]["formats"][f] for f in ds.get("formats", [])
                      if f in vsplib.config()["defaults"]["formats"]},
            "sections": sections, "captions": cap, "captions_note": (ds.get("captions") or {}).get("note"), "sample": dict(SAMPLE, **((ds.get("captions") or {}).get("sample") or {})), "sample_em": SAMPLE_EM, "errors": errors, "warnings": warnings}
    vsplib.save_json(os.path.join(out, "data.json"), data)
    tpl = os.path.join(vsplib.ROOT, "skills", "nowy-design-system", "review-template.html")
    page = open(tpl, encoding="utf-8").read().replace("<title>Design system</title>",
                                                      "<title>Design system %s</title>" % html.escape(name), 1)
    if cap and cap["google"]:
        page = page.replace("<!--FONT-->", '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=%s&display=swap">'
                            % html.escape(cap["google"], quote=True), 1)
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    shutil.copy(os.path.join(vsplib.ROOT, "captions-kit", "runtime.js"), os.path.join(out, "runtime.js"))
    shutil.copy(os.path.join(vsplib.ROOT, "graphics-kit", "runtime.js"), os.path.join(out, "gk.js"))
    adir = os.path.join(out, "assets")   # textures and fonts of graphic kinds (graphics.tokens.assets), same names as in the render
    if os.path.isdir(adir):
        shutil.rmtree(adir)
    for src in vsplib.ds_assets(ds):
        os.makedirs(adir, exist_ok=True)
        shutil.copy(src, os.path.join(adir, os.path.basename(src)))
        files["assets/" + os.path.basename(src)] = os.path.join(adir, os.path.basename(src))
    print(os.path.join(out, "index.html"))
    files.update({"data.json": os.path.join(out, "data.json"), "runtime.js": os.path.join(out, "runtime.js"),
                  "gk.js": os.path.join(out, "gk.js")})
    print(json.dumps(files))
    for e in errors:
        print("BŁĄD  %s" % e)


def main():
    p = argparse.ArgumentParser(prog="vsp ds", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(f=cmd_list)
    s = sub.add_parser("check")
    s.add_argument("name")
    s.set_defaults(f=cmd_check)
    s = sub.add_parser("new", help="szkielet z _template (używa go skill nowy-design-system)")
    s.add_argument("name")
    s.add_argument("--extends")
    s.add_argument("--description")
    s.add_argument("--test", action="store_true", help="design system tylko do testu (vsp ds remove)")
    s.set_defaults(f=cmd_new)
    s = sub.add_parser("page", help="strona do akceptu (artifact)")
    s.add_argument("name")
    s.set_defaults(f=cmd_page)
    s = sub.add_parser("approve", help="po akcepcie użytkownika w artifact")
    s.add_argument("name")
    s.add_argument("--from", dest="src", help="approval.json z ArtifactData get approval/main")
    s.set_defaults(f=cmd_approve)
    s = sub.add_parser("feedback", help="uwagi i wybory wariantów ze strony akceptu")
    s.add_argument("name")
    s.add_argument("--from", dest="src", required=True, help="feedback.json z ArtifactData get feedback/main")
    s.set_defaults(f=cmd_feedback)
    s = sub.add_parser("remove", help="usuń design system testowy")
    s.add_argument("name")
    s.add_argument("--force", action="store_true")
    s.set_defaults(f=cmd_remove)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
