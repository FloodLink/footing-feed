#!/usr/bin/env python3
"""FloodLink map feed from the Footing API (owner 2026-12-15: a dedicated FloodLink repo reads Footing's output; the map shades
the Districts holding places above normal; 2026-12-16: Localities from zoom 6, shaded by how unusual). Fetches every Locality
above normal at `certain` in Footing's latest run (GET /api/v1/flood/above-normal, paged), writes footing_districts.json:
  {"run", "generated", "definition", "classes": [1.5, 3], "attribution",
   "districts": {district_uid: {"name", "region", "iso3", "localities": n, "c": highest class of its places,
                                "places": [{name, flagged, normal_high, c}, … the 6 most flagged]}},
   "places": {locality_uid: {"n": name, "d": district_uid, "f": flagged, "h": normal_high, "c": class, "p": [lon, lat], "i": id}}}
"p" = a point inside the place (--centroids centroids.json from place_tiles.py): the map draws Localities as dots from far
away (owner 2026-12-16); "i" = the place's integer id in the far-view tiles (layer localities_far); a place without an
outline has neither.
CLASS = how unusual, flagged ÷ high normal (N95): 1 below 1.5×, 2 from 1.5× to 3×, 3 from 3× (and a place that reaches no
building in ordinary weather, N95 = 0). Descriptive only: the size of the excess does not rank damage (FLOOD_METHOD §27.15 F2,
ρ 0.13, CI −0.09…0.33); the classes follow the live spread (2026121506: 63 % / 28 % / 8 % of places above normal).
Only what the map's popups show (owner 2026-12-16: the public file carries no more of Footing's output than the map does).
The map joins it to the tiles (place_tiles.py, layers districts + localities, property `uid`). No key in the browser: the key
lives in the repo's secret FOOTING_API_KEY.
Runs hourly in FloodLink's footing-feed repo (GitHub Actions), which publishes it to GitHub Pages and never commits it (only
the latest run is public, no archive). --published URL: stop (exit code 3) when the feed already published there holds
Footing's latest run.
  FOOTING_API_KEY=… python build_feed.py [--out footing_districts.json] [--base https://app.footing.land] [--published URL]
"""
import argparse, datetime as dt, json, os, sys, urllib.parse, urllib.request

PAGE, MAX_PLACES = 1000, 6
CLASSES = (1.5, 3.0)             # flagged ÷ N95 boundaries of classes 1 | 2 | 3


def klass(flagged, n95):
    if not n95: return 3
    r = flagged / n95
    return 1 if r < CLASSES[0] else 2 if r < CLASSES[1] else 3


def fetch(base, key, offset, limit=PAGE):
    q = urllib.parse.urlencode({"level": "locality", "tier": "certain", "limit": limit, "offset": offset})
    req = urllib.request.Request(f"{base}/api/v1/flood/above-normal?{q}", headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def group(pages, points=None):
    run, out, places, points = pages[0]["run"], {}, {}, points or {}
    for p in (x for pg in pages for x in pg["places"]):
        d = p.get("district") or {"uid": p["uid"], "name": p["name"]}          # a District standing in as Locality
        t = p["tiers"]["certain"]
        c = klass(t["flagged_buildings"], t["normal_high"])
        e = out.setdefault(d["uid"], {"name": d["name"], "region": (p.get("region") or {}).get("name"), "iso3": p["country"],
                                      "localities": 0, "c": 1, "places": []})
        e["localities"] += 1; e["c"] = max(e["c"], c)
        e["places"].append({"name": p["name"], "flagged": t["flagged_buildings"], "normal_high": t["normal_high"], "c": c})
        places[p["uid"]] = {"n": p["name"], "d": d["uid"], "f": t["flagged_buildings"], "h": t["normal_high"], "c": c}
        if p["uid"] in points:
            v = points[p["uid"]]; places[p["uid"]]["p"] = v[:2]
            if len(v) > 2: places[p["uid"]]["i"] = v[2]
    for e in out.values():
        e["places"] = sorted(e["places"], key=lambda x: -x["flagged"])[:MAX_PLACES]
    return {"run": run, "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "definition": "Districts holding at least one locality above its normal flood risk (Footing, experimental): "
                          "buildings within reach of the forecast water ≥ 10 and ≥ 5 % above the place's high ordinary-weather "
                          "normal. Not a severity or damage forecast.",
            "classes": list(CLASSES), "attribution": pages[0].get("attribution"), "districts": out, "places": places}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="footing_districts.json"); ap.add_argument("--base", default="https://app.footing.land")
    ap.add_argument("--published", help="URL of the feed already published; exit 3 if it holds Footing's latest run")
    ap.add_argument("--centroids", default="centroids.json", help="{locality uid: [lon, lat]} from place_tiles.py (skipped if missing)")
    a = ap.parse_args(); key = os.environ.get("FOOTING_API_KEY") or sys.exit("FOOTING_API_KEY is not set")
    if a.published:
        try:
            with urllib.request.urlopen(f"{a.published}?ts={dt.datetime.now().timestamp():.0f}", timeout=30) as r:
                have = (json.load(r).get("run") or {}).get("cycle")
        except Exception as ex:          # nothing published yet (404) or unreadable: build it
            have = None; print(f"published feed not read ({ex}); building")
        latest = fetch(a.base, key, 0, limit=1)["run"]["cycle"]
        if have == latest:
            print(f"{latest}: already published, nothing to do"); sys.exit(3)
    pages = [fetch(a.base, key, 0)]
    while sum(len(p["places"]) for p in pages) < pages[0]["count"]:
        pages.append(fetch(a.base, key, PAGE * len(pages)))
    points = json.load(open(a.centroids)) if os.path.exists(a.centroids) else {}
    feed = group(pages, points)
    json.dump(feed, open(a.out, "w"), ensure_ascii=False, separators=(",", ":"))
    print(f"{feed['run']['cycle']}: {pages[0]['count']} localities in {len(feed['districts'])} districts → {a.out}")


if __name__ == "__main__":
    main()
