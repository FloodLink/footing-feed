# Footing feed for FloodLink

Experimental. The FloodLink map (floodlink.org) shades the **Districts holding at least one place above its normal flood
risk** in Footing's latest live flood forecast. This repo carries what the map reads; nothing here is edited by hand.

| File | What | Updated |
|---|---|---|
| `footing_districts.json` (main) | Districts above normal in Footing's latest run, with their places | by the `footing feed` workflow, once per Footing run (4 a day) |
| `tiles/{z}/{x}/{y}.pbf` (gh-pages, served by GitHub Pages) | District outlines, zoom 0–8, property `uid` | only when Footing's divisions change |
| `build_feed.py` | the script the workflow runs | — |

**Read on the map as:** `https://raw.githubusercontent.com/FloodLink/footing-feed/main/footing_districts.json` and
`https://floodlink.github.io/footing-feed/tiles/{z}/{x}/{y}.pbf`. The feed and the tiles join on `uid`
(`ISO3:district:<source id>`).

## What "above normal" means

For every place, Footing counts the buildings the forecast water reaches (90 m cells, forecast tier *certain*) and compares
that with what the same place reaches in ordinary weather (its high normal, the 95th percentile over 52 ordinary fortnights).
A place is **above normal** when it exceeds that high normal by **at least 10 buildings and at least 5 %**. It is a yes/no,
**not a severity or damage forecast**. The map therefore uses one colour, with no grades.

## How it updates

The workflow runs hourly. It asks Footing's API for the latest run and stops if the feed already holds it. The API key is
the repository secret `FOOTING_API_KEY`; it never reaches the browser. If the feed is older than 48 h, the map hides the
layer.

## Sources and licences

Footing flood forecast · rain ECMWF IFS open data (CC BY 4.0) · big-river flows GloFAS v4 (Copernicus) · terrain GEDTM30
(OpenGeoHub, CC BY 4.0) · buildings Overture Maps Foundation / © OpenStreetMap contributors (ODbL) · divisions
geoBoundaries and national sources (per place in Footing's API). **The licence of this feed is still to be decided**
(share-alike terms of some division layers).
