# Wayfolio data

Map data for the Wayfolio app. A scheduled job collects it from OpenStreetMap
and Australian government open data, checks it, and publishes one small file per
state to Cloudflare.

| File | Contents | Renewed |
|---|---|---|
| `v1/manifest.json` | Every file's date, size, count, source and licence | Weekly |
| `v1/au/<state>/cameras.json` | Road safety cameras | Weekly |
| `v1/au/camera_moves.json` | What happened to each camera moved by hand. Only for the additional data page | Weekly |
| `v1/au/<state>/traffic_lights.json` | Traffic lights (not TAS or NT), moved to the middle of their junctions | Weekly |
| `v1/au/vic/osm_traffic_lights.json` | Every light in OpenStreetMap, used to fill gaps in Victoria's list | Weekly |
| `v1/au/junctions.json` | Middles of the junctions near traffic lights | Weekly |
| `v1/au/tunnels.json` | Lines of the main road tunnels, so bumps on the streets above aren't counted | Weekly |
| `v1/au/points.json` | Points added by hand, such as sound cameras, and wrong ones to hide | When **Publish points** is run |
| `v1/au/<state>/speed_bumps.json` | Speed bumps, humps and cushions | Weekly |
| `v1/au/<state>/fuel_stations.json` | Fuel stations and EV chargers, with the fuels known to be sold or not | Weekly |
| `v1/au/<state>/unsealed_roads.bin` | Dirt and gravel roads, compressed | Weekly |

## Filling gaps in traffic lights

Victoria's own list comes first. A light from OpenStreetMap is added only if Victoria
has none within 75 m, or within 150 m with the same street names. Ramp meters and
signals for trams, buses and emergency vehicles are left out.

## When something fails

Each source is separate. If one fails, or suddenly has under 70% of its usual
entries, its last good copy stays online. The job then opens an issue saying what
went wrong and marks the run as failed, and GitHub emails both. The issue closes
itself once every source works again.

If a big drop is genuine, run **Actions → Update data → Run workflow** with
**Publish even if a source has far fewer entries** ticked.

## Setup

In **Settings → Secrets and variables → Actions**:

- Secrets: `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`
- Variable, added after the first publish: `DATA_SITE_URL`, the address of the
  published site. Later runs stop without it, so they can't lose the last good copies.

## Running it locally

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest
.venv/bin/python -m wayfolio_data.build --osm never
```

The results go in `public/`. Leave out `--osm never` to include OpenStreetMap,
which downloads about 1 GB. Without it, traffic lights are only renewed if
`--site` gives a published site to take the junctions from.

## Points added by hand

Points are approved on Wayfolio's own page, then put online with **Actions → Publish points →
Run workflow**. It publishes only that file, and keeps a copy in `points/points.json`. If far fewer
points are left than before, it stops unless **Publish even if far fewer points are left than
before** is ticked.

A point can also move a VIC, NSW or ACT camera that the government lists in the wrong place. Moves
are made by **Update data**, from the copy in `points/points.json`, so run that too or wait for
Monday. If the government has since moved the camera more than 10 m or dropped its ID, the move
isn't made and the job's issue says that it needs checking. That isn't counted as a failure.

## Offline maps

A separate monthly job, **Update offline maps**, splits a map of Australia into
about 6,000 small files that the app downloads by area. It reads only Australia's
part of [Protomaps](https://docs.protomaps.com/basemaps/downloads)' daily
OpenStreetMap build, and publishes to its own site. To try a small area:

```sh
python3 -m wayfolio_data.offline_maps --out maps/public/v1 --box 146.8,-36.9,147.1,-36.65
```

The same job makes the road files that the app works out offline routes with, about
10,000 of them (360 MB), from the OpenStreetMap extract. It needs `pyvalhalla` and
Python 3.12 or later:

```sh
python3 -m wayfolio_data.offline_roads --out maps/public/v1 --extract australia.osm.pbf
```

## Licences

See [DATA-LICENCE.md](DATA-LICENCE.md).
