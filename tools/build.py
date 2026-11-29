#!/usr/bin/env python3
"""Build the recipe site: recipes/*.yaml + photos/ -> site/

Recipe format (YAML):
  title: Banana Nut Bread
  servings: about 10            # optional
  time: 1 hr 15 min             # optional
  tags: [baking, bread]         # optional
  photos:                       # optional, files in photos/; first = main photo
    - banana-bread.jpg
    - {file: step1.jpg, caption: "Mash the bananas"}   # later ones = step-by-step
  source: {name: "@someone", url: "https://..."}   # optional
  before:                       # optional full-width rows above the table
    - Butter and flour a loaf pan
  ingredients:                  # id: text   (each used exactly once below)
    bananas: 2 large (250 g) ripe bananas
  steps:                        # each step combines earlier things; LAST step = finished dish
    - {id: mashed, do: mash, with: [bananas]}
    - {do: cool on wire rack, with: [mashed]}
  after: [Serve warm]           # optional full-width rows below the table
  walkthrough:                  # optional numbered steps, each readable on its own (with amounts)
    - {text: "Mash 2 ripe bananas.", photo: step1.jpg}   # photo optional
  notes: |                      # optional free text (blank line = new paragraph)
    ...
"""
import datetime, html, json, pathlib, re, shutil, sys
import yaml
from PIL import Image, ImageOps

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC, PHOTOS, OUT = ROOT / "recipes", ROOT / "photos", ROOT / "site"
SITE_TITLE = "Derick's Recipes"
e = html.escape


class RecipeError(Exception):
    pass


def build_tree(r, name):
    ings = r.get("ingredients") or {}
    steps = r.get("steps") or []
    if not steps:
        raise RecipeError(f"{name}: needs at least one step")
    nodes = {k: {"kind": "ing", "text": str(v)} for k, v in ings.items()}
    used = set()
    for i, s in enumerate(steps):
        extra = set(s) - {"id", "do", "with"}
        if extra:
            raise RecipeError(f"{name}: step '{s.get('do')}' has unexpected keys {sorted(map(str, extra))} "
                              "(put quotes around text that contains commas)")
        sid = s.get("id") or f"_step{i}"
        if sid in nodes:
            raise RecipeError(f"{name}: id '{sid}' used twice")
        kids = []
        for ref in s.get("with") or []:
            if ref not in nodes:
                raise RecipeError(f"{name}: step '{s.get('do')}' uses unknown '{ref}'")
            if ref in used:
                raise RecipeError(f"{name}: '{ref}' is used by more than one step")
            used.add(ref)
            kids.append(nodes[ref])
        if not kids:
            raise RecipeError(f"{name}: step '{s.get('do')}' has no 'with'")
        nodes[sid] = {"kind": "step", "text": str(s["do"]), "kids": kids}
    unused = [k for k in ings if k not in used]
    if unused:
        raise RecipeError(f"{name}: ingredients never used: {', '.join(unused)}")
    root = nodes[steps[-1].get("id") or f"_step{len(steps) - 1}"]
    dangling = [s.get("do") for i, s in enumerate(steps[:-1]) if (s.get("id") or f"_step{i}") not in used]
    if dangling:
        raise RecipeError(f"{name}: steps not used by a later step: {dangling}")
    return root


def measure(n):
    if n["kind"] == "ing":
        n["h"], n["leaves"] = 0, 1
    else:
        for k in n["kids"]:
            measure(k)
        n["h"] = 1 + max(k["h"] for k in n["kids"])
        n["leaves"] = sum(k["leaves"] for k in n["kids"])


def place(n, row, parent_col, cells):
    """Record cells as (row, col, colspan, rowspan, kind, text)."""
    col = n["h"]
    cells.append((row, col, 1, n["leaves"], n["kind"], n["text"]))
    gap = parent_col - col - 1
    if gap > 0:
        cells.append((row, col + 1, gap, n["leaves"], "pad", ""))
    if n["kind"] == "step":
        r = row
        for k in n["kids"]:
            place(k, r, col, cells)
            r += k["leaves"]


def table_html(r, name):
    root = build_tree(r, name)
    measure(root)
    ncols = root["h"] + 1
    cells = []
    place(root, 0, ncols, cells)
    rows = {}
    for c in cells:
        rows.setdefault(c[0], []).append(c)
    out = ['<div class="table-wrap"><table class="recipe">']
    for t in r.get("before") or []:
        out.append(f'<tr><td class="full" colspan="{ncols}">{e(str(t))}</td></tr>')
    for i in range(root["leaves"]):
        out.append("<tr>")
        for _, col, cs, rs, kind, text in sorted(rows.get(i, []), key=lambda c: c[1]):
            attrs = (f' colspan="{cs}"' if cs > 1 else "") + (f' rowspan="{rs}"' if rs > 1 else "")
            out.append(f'<td class="{kind}"{attrs}>{e(text)}</td>')
        out.append("</tr>")
    for t in r.get("after") or []:
        out.append(f'<tr><td class="full" colspan="{ncols}">{e(str(t))}</td></tr>')
    out.append("</table></div>")
    return "\n".join(out)


def page(title, body, depth=0, desc=""):
    up = "../" * depth
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title><meta name="description" content="{e(desc)}">
<link rel="stylesheet" href="{up}style.css">
</head><body>
<header class="site"><a href="{up}index.html">{e(SITE_TITLE)}</a></header>
<main>{body}</main>
</body></html>"""


def photo(src_name, dest_dir, max_px):
    src = PHOTOS / src_name
    if not src.exists():
        raise RecipeError(f"photo not found: photos/{src_name}")
    with Image.open(src) as im:  # originals are public in the repo: drop GPS location if present
        exif = im.getexif()
        if 34853 in exif:
            del exif[34853]
            im.save(src, exif=exif, quality=95)
    dest = dest_dir / (pathlib.Path(src_name).stem + f"-{max_px}.jpg")
    if not dest.exists() or dest.stat().st_mtime < src.stat().st_mtime:
        im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
        im.thumbnail((max_px, max_px))
        im.save(dest, "JPEG", quality=85, optimize=True, progressive=True)
    return dest.name


def notes_html(text):
    paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    return "".join(f"<p>{e(p).replace(chr(10), '<br>')}</p>" for p in paras)


def main():
    OUT.mkdir(exist_ok=True)
    (OUT / "photos").mkdir(exist_ok=True)
    shutil.copy(ROOT / "tools" / "style.css", OUT / "style.css")
    (OUT / ".nojekyll").write_text("")
    cards, errors, keep = [], [], {"index.html", "style.css", ".nojekyll", "photos", "CNAME"}
    for f in sorted(SRC.glob("*.yaml")):
        slug = f.stem
        try:
            r = yaml.safe_load(f.read_text()) or {}
            table = table_html(r, f.name)
            plist = [p if isinstance(p, dict) else {"file": p} for p in r.get("photos") or []]
            pics = [(photo(p["file"], OUT / "photos", 1600), str(p.get("caption") or "")) for p in plist]
            thumb = photo(plist[0]["file"], OUT / "photos", 600) if plist else None
            walk = []
            for w in r.get("walkthrough") or []:
                if not isinstance(w, dict) or not w.get("text"):
                    raise RecipeError(f"{f.name}: each walkthrough item needs 'text'")
                walk.append((str(w["text"]), photo(w["photo"], OUT / "photos", 1200) if w.get("photo") else None))
        except (RecipeError, yaml.YAMLError, KeyError) as ex:
            errors.append(f"{f.name}: {ex}")
            continue
        meta = " · ".join(x for x in [
            f"Serves {r['servings']}" if r.get("servings") else "",
            str(r["time"]) if r.get("time") else ""] if x)
        src = r.get("source") or {}
        src_html = ""
        if src.get("url"):
            src_html = f'<p class="source">Adapted from <a href="{e(src["url"])}" rel="noopener">{e(src.get("name") or src["url"])}</a></p>'
        hero = (f'<figure class="hero"><img src="../photos/{pics[0][0]}" alt="{e(pics[0][1] or r["title"])}">'
                + (f'<figcaption>{e(pics[0][1])}</figcaption>' if pics[0][1] else '') + '</figure>') if pics else ''
        steps_html = "".join(
            f'<figure><img src="../photos/{f}" alt="{e(c or r["title"])}" loading="lazy">'
            f'<figcaption><b>{i}.</b> {e(c)}</figcaption></figure>' for i, (f, c) in enumerate(pics[1:], 1))
        gallery = f'<section class="steps"><h2>Photos</h2><div class="gallery">{steps_html}</div></section>' if steps_html else ''
        if walk:
            items = "".join(
                f'<li class="{"has-photo" if p else ""}"><p>{e(t)}</p>'
                + (f'<a href="../photos/{p}"><img src="../photos/{p}" alt="Step {i}" loading="lazy"></a>' if p else '') + '</li>'
                for i, (t, p) in enumerate(walk, 1))
            gallery = f'<section class="steps"><h2>Step by step</h2><ol class="walk">{items}</ol></section>' + gallery
        tags = "".join(f'<span class="tag">{e(str(t))}</span>' for t in r.get("tags") or [])
        body = f"""<article>
<h1>{e(r['title'])}</h1>
<p class="meta">{e(meta)} {tags}</p>
{hero}
{table}
{gallery}
{f'<section class="notes"><h2>Notes</h2>{notes_html(r.get("notes"))}</section>' if r.get('notes') else ''}
{src_html}
</article>"""
        d = OUT / slug
        d.mkdir(exist_ok=True)
        (d / "index.html").write_text(page(f"{r['title']} — {SITE_TITLE}", body, 1, r["title"]))
        keep.add(slug)
        cards.append({"slug": slug, "title": r["title"], "thumb": thumb, "meta": meta,
                      "tags": [str(t) for t in r.get("tags") or []],
                      "mtime": f.stat().st_mtime})
    # remove pages for deleted recipes
    for p in OUT.iterdir():
        if p.name not in keep:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    cards.sort(key=lambda c: c["title"].lower())
    items = []
    for c in cards:
        img = (f'<img src="photos/{c["thumb"]}" alt="" loading="lazy">' if c["thumb"]
               else f'<div class="noimg">{e(c["title"][:1])}</div>')
        search = e(" ".join([c["title"]] + c["tags"]).lower())
        items.append(f'<a class="card" href="{c["slug"]}/" data-s="{search}">{img}'
                     f'<span class="t">{e(c["title"])}</span><span class="m">{e(c["meta"])}</span></a>')
    body = f"""<h1>{e(SITE_TITLE)}</h1>
<input id="q" type="search" placeholder="Search recipes…" autocomplete="off">
<div class="cards">{''.join(items) or '<p>No recipes yet.</p>'}</div>
<script>
document.getElementById('q').addEventListener('input', ev => {{
  const q = ev.target.value.toLowerCase().trim();
  document.querySelectorAll('.card').forEach(c => c.style.display = c.dataset.s.includes(q) ? '' : 'none');
}});
</script>"""
    (OUT / "index.html").write_text(page(SITE_TITLE, body, 0, "My recipes"))
    print(f"built {len(cards)} recipe(s) -> {OUT}")
    if errors:
        print("ERRORS:\n  " + "\n  ".join(errors))
        sys.exit(1)


if __name__ == "__main__":
    main()
