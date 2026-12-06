#!/usr/bin/env python3
"""Import recipes/*.yaml into Mealie (re-runnable: an existing recipe with the same name is replaced).

  .venv/bin/python tools/to_mealie.py [slug ...]      # default: all recipes

- walkthrough -> Mealie instructions (step photos embedded in the step text)
- first photo -> Mealie main image; step photos + the engineer-style table -> recipe assets
- the table is rendered to a PNG and shown in a "Quick-reference table" note
Needs MEALIE_URL / MEALIE_USERNAME / MEALIE_PASSWORD in ~/claude-server/.env and a built site/ (tools/build.py).
"""
import json, mimetypes, pathlib, sys, urllib.error, urllib.parse, urllib.request, uuid
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENV = dict(l.split("=", 1) for l in (pathlib.Path.home() / "claude-server/.env").read_text().splitlines()
           if "=" in l and not l.startswith("#"))
BASE = ENV.get("MEALIE_URL", "http://127.0.0.1:9925").rstrip("/")
TOKEN = None


def call(method, path, data=None, form=None, files=None):
    h = {"Accept": "application/json"}
    if TOKEN:
        h["Authorization"] = f"Bearer {TOKEN}"
    body = None
    if files is not None:
        bnd = uuid.uuid4().hex
        parts = []
        for k, v in (form or {}).items():
            parts.append(f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for k, p in files.items():
            ct = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            parts.append(f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"; filename="{p.name}"\r\n'
                         f'Content-Type: {ct}\r\n\r\n'.encode() + p.read_bytes() + b"\r\n")
        body = b"".join(parts) + f"--{bnd}--\r\n".encode()
        h["Content-Type"] = f"multipart/form-data; boundary={bnd}"
    elif form is not None:
        body = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, body, h, method=method), timeout=60) as r:
            t = r.read()
            return json.loads(t) if t else None
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} -> {e.code}: {e.read().decode()[:400]}")


def site_photo(name, size):
    """Use the resized, GPS-free copy made by build.py."""
    p = ROOT / "site" / "photos" / (pathlib.Path(name).stem + f"-{size}.jpg")
    if not p.exists():
        raise SystemExit(f"missing {p} - run tools/build.py first")
    return p


def render_table(slug):
    from playwright.sync_api import sync_playwright
    out = ROOT / "site" / "photos" / f"{slug}-table.png"
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": 1000, "height": 900}, device_scale_factor=2)
        pg.goto((ROOT / "site" / slug / "index.html").as_uri())
        pg.locator("table.recipe").screenshot(path=str(out))
        b.close()
    return out


def tag_objs(names):
    existing = {t["name"].lower(): t for t in call("GET", "/api/organizers/tags?perPage=-1")["items"]}
    out = []
    for n in names:
        t = existing.get(str(n).lower()) or call("POST", "/api/organizers/tags", {"name": str(n)})
        out.append({"id": t["id"], "name": t["name"], "slug": t["slug"]})
    return out


def import_one(f):
    r = yaml.safe_load(f.read_text())
    slug_src = f.stem
    # replace an existing copy
    for it in call("GET", "/api/recipes?perPage=-1")["items"]:
        if it["name"] == r["title"]:
            call("DELETE", f"/api/recipes/{it['slug']}")
    slug = call("POST", "/api/recipes", {"name": r["title"]})
    rec = call("GET", f"/api/recipes/{slug}")
    rid = rec["id"]

    photos = [p if isinstance(p, dict) else {"file": p} for p in r.get("photos") or []]
    if photos:
        call("PUT", f"/api/recipes/{slug}/image", form={"extension": "jpg"},
             files={"image": site_photo(photos[0]["file"], 1600)})

    def asset(path, name):
        a = call("POST", f"/api/recipes/{slug}/assets",
                 form={"name": name, "icon": "mdi-file-image", "extension": path.suffix.lstrip(".")},
                 files={"file": path})
        return a, f"/api/media/recipes/{rid}/assets/{a['fileName']}"

    assets, steps = [], []
    for i, w in enumerate(r.get("walkthrough") or [], 1):
        text = str(w["text"])
        if w.get("photo"):
            a, url = asset(site_photo(w["photo"], 1200), f"Step {i}")
            assets.append(a)
            text += f'\n\n<a href="{url}"><img src="{url}" alt="Step {i}" width="100%"></a>'
        steps.append({"id": str(uuid.uuid4()), "title": "", "summary": "", "text": text,
                      "ingredientReferences": []})

    notes = []
    a, url = asset(render_table(slug_src), "Quick-reference table")
    assets.append(a)
    notes.append({"title": "Quick-reference table",
                  "text": f'<a href="{url}"><img src="{url}" alt="Recipe table" width="100%"></a>\n\nTap the table to open it full size.'})
    if r.get("notes"):
        notes.append({"title": "Notes", "text": str(r["notes"]).strip()})

    ings = [{"note": str(t), "display": str(t), "originalText": str(t), "quantity": None, "unit": None,
             "food": None, "referenceId": str(uuid.uuid4())} for t in (r.get("ingredients") or {}).values()]
    src = r.get("source") or {}
    rec = call("GET", f"/api/recipes/{slug}")  # re-read: picks up the image set by the upload above
    rec.update({
        "description": (photos[0].get("caption") or "") if photos else "",
        "recipeYield": str(r.get("servings") or ""),
        "totalTime": str(r.get("time") or ""),
        "orgURL": src.get("url") or None,
        "tags": tag_objs(r.get("tags") or []),
        "recipeIngredient": ings,
        "recipeInstructions": steps,
        "notes": notes,
        "assets": assets,
        "settings": {**(rec.get("settings") or {}), "public": True, "showAssets": False},
    })
    call("PUT", f"/api/recipes/{slug}", rec)
    print(f"imported {r['title']} -> /g/home/r/{slug}  ({len(steps)} steps, {len(assets)} assets)")


def main():
    global TOKEN
    TOKEN = call("POST", "/api/auth/token", form={"username": ENV["MEALIE_USERNAME"],
                                                  "password": ENV["MEALIE_PASSWORD"]})["access_token"]
    want = set(sys.argv[1:])
    for f in sorted((ROOT / "recipes").glob("*.yaml")):
        if not want or f.stem in want:
            import_one(f)


if __name__ == "__main__":
    main()
