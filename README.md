# Footing feed for FloodLink

Experimental. The FloodLink map (floodlink.org) shades the **Districts holding at least one place above its normal flood
risk** in Footing's latest live flood forecast. This repo builds what the map reads; nothing here is edited by hand.

| What | Where | Updated |
|---|---|---|
| `footing_districts.json`: Districts and Localities above normal in Footing's latest run, each with its class (flagged ÷ usual high: < 1.5×, 1.5–3×, ≥ 3×); Districts with their 6 most flagged places | published to GitHub Pages by the `footing feed` workflow, never committed | once per Footing run (4 a day) |
| `frames/<cycle>.json` + `frames/index.json`: the same feed for every run of the **last 30 days**, for the map's timeline (play button); each run kept as first published | branch `frames` (one commit, replaced each run), published with the feed | once per Footing run |
| `tiles/{z}/{x}/{y}.pbf`: outlines, layers `districts` (zoom 0–8) and `localities` (zoom 6–8), property `uid`, and `localities_far` (zoom 0–5, integer `i`) | branch `tiles`, published with the feed | only when Footing's divisions change |
| `centroids.json`: a point inside every Locality and its far-view id (uid → [lon, lat, i]); the workflow copies the points of the places above normal into the feed, so the map shows them as dots from far away | main | with the tiles |
| `footing_rain6d.json`: precipitation over the next 6 days from the same ECMWF run (total precipitation, rain + snow as water, 0.5° mean of the 0.25° grid, whole mm); plain rain, not a risk measure | published with the feed (`rain6d.py`); also kept per run in `frames/` | once per Footing run |
| `map_alerts.json` (flood alerts), `rain_alerts.json` (rain alerts), `rain_6h.json` (the 6 h rain, 0.5°), `runs.jsonl`: **FloodLink's alert rule on ECMWF, a shadow** of FloodLink/FloodLink's GFS engine (same 32,847 places, rule and thresholds; no tweets). `runs.jsonl` puts every run beside FloodLink's live GFS map (its age, and the alert places both share), for the quiet-days comparison. `history/<run time>/` keeps each run's three files for 30 days, listed in `history/index.json`, for the map's timeline. `tweets/sent.json`: every tweet FloodLink actually sent (90 days), rebuilt from its tweet log's history by `floodlink_tweets.py`; `tweets/map.json`: what its live map showed change each day (New / Upgrade / Downgrade / Ended), from its `map_alerts.json` history by `floodlink_map.py` | branch `alerts` (one commit, replaced each run), read as `https://raw.githubusercontent.com/FloodLink/footing-feed/alerts/map_alerts.json` | every 3 h (`floodlink alerts` workflow, started by Footing's server) |
| `ontime/tweets.json`: the tweets FloodLink's own engine **would have sent with every run on time** (each 3-hourly slot replayed on NOAA GFS from the AWS archive, from FloodLink's real state; nothing posted), `floodlink_ontime.py` | branch `ontime` (one commit, replaced each run) | after each `floodlink alerts` run (`floodlink on-time replay` workflow) |
| `stages/messages.json`: the **proposed alert stages** (Watch → Warning → Draining → All clear) replayed on past GFS and ECMWF runs, as GFS only / ECMWF only / either model / both must agree; nothing posted, `floodlink_stages.py` | branch `stages` (one commit, replaced each run) | after each `floodlink alerts` run (`floodlink stages replay` workflow) |
| `floodlink_ecmwf.py` + `floodlink_engine/` (FloodLink's engine and places, copied unchanged from FloodLink/FloodLink commit 86f3f166a8bb) | main | — |
| `build_feed.py`, `frames.py`, `rain6d.py` | main | — |

**Read on the map as:** `https://floodlink.github.io/footing-feed/footing_districts.json` and
`https://floodlink.github.io/footing-feed/tiles/{z}/{x}/{y}.pbf`. They join on `uid` (`ISO3:district:<source id>`).
Past runs: `https://floodlink.github.io/footing-feed/frames/index.json`. FloodLink's own past rain and alert points are not
copied here: the timeline reads them from FloodLink/FloodLink's commit history.

## What "above normal" means

For every place, Footing counts the buildings the forecast water reaches (90 m cells, forecast tier *certain*) and compares
that with what the same place reaches in ordinary weather (its high normal: the 95th percentile over 52 ordinary 6-day
windows of ERA5 weather, 2017–18, one every 14 days, run through the same model as the live 6-day forecast).
A place is **above normal** when it exceeds that high normal by **at least 10 buildings and at least 5 %**. It is a yes/no,
**not a severity or damage forecast**. The map's three shades show how unusual it is (flagged ÷ usual high), not how bad:
Footing tested whether a larger excess means more damage and it does not (Spearman ρ 0.13, 95 % CI −0.09 … 0.33).

## How it updates

The workflow runs hourly. It asks Footing's API for the latest run and stops if the published feed already holds it. The API key is
the repository secret `FOOTING_API_KEY`; it never reaches the browser. If the feed is older than 48 h, the map hides the
layer.

## Sources and licences

Footing flood forecast · rain ECMWF IFS open data (CC BY 4.0) · big-river flows GloFAS v4 (Copernicus) · terrain GEDTM30
(OpenGeoHub, CC BY 4.0) · buildings Overture Maps Foundation / © OpenStreetMap contributors (ODbL) · divisions
geoBoundaries and national sources (per place in Footing's API). **The licence of this feed is still to be decided**
(share-alike terms of some division layers).
