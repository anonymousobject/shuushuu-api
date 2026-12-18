# Seasonal banner art is a banners row marked with a season

The frontend's seasonal themes (Halloween, Christmas) can have banner art of
their own. That art is stored like every other banner: a row in `banners`, the
file in R2. `banners.season` marks the row. It is a nullable string holding the
frontend's seasonal theme id (`christmas`); NULL means an ordinary banner.

A seasonal row is kept out of everything ordinary banners do. `GET
/banners/current` only picks rows with `season IS NULL`, `GET /banners` without
a `season` parameter lists only those, and pinning a seasonal banner is refused
with 400. `GET /banners?season=christmas` lists that season's active banners,
and `BannerResponse.season` tells the frontend which rows are seasonal
(api#472, design `docs/plans/2026-Q4/2026-12-15-seasonal-banners-design.md`).

The API does not know when a season runs or which seasons exist. The frontend
decides the season from the browser's date (ADR 0003 in the frontend repo) and
asks for that season's banners by id.

## Considered Options

- **Bundling the images in the frontend repo** was built first and removed
  before it merged. It puts binary art in git and in the frontend's build, and
  it makes filling a gap (a small dark banner, a large light one) a code change
  and a deploy. As rows, `size`, `supports_light` and `supports_dark` already
  say which look and size a piece of art fits, so a new banner is a row and an
  upload.
- **Fixed filenames beside the current banner**, with the frontend deriving the
  URL from the directory of whatever banner it was given, needs no API change.
  It breaks when that banner is in a different store than the seasonal files
  (one local, one in R2), and it hard-codes filenames in the frontend.
- **A frontend setting for the banner base URL** also needs no API change, but
  adds a per-host value that must stay in step with `BANNER_BASE_URL` and
  `R2_PUBLIC_CDN_URL` here.
- **An enum or a table of seasons** was rejected for the column's type. The
  list of seasons belongs to the frontend, and an enum here would need a
  migration for every new one.
- **A separate endpoint for seasonal banners** was not needed: the existing
  list already returns `BannerResponse` with the URLs built the usual way.

## Consequences

- A season's banners are seeded by hand per environment: the files into
  `BANNER_STORAGE_PATH`, the rows with `season` set, then
  `scripts/r2_sync.py banners-backfill`. There is still no upload endpoint.
- Nothing validates `season`. A typo in a seeded row gives a banner that no
  frontend ever asks for, and it fails silently: the site shows its ordinary
  banner.
- A seasonal row with `active = false` is hidden from its season's list as
  well, so that is the way to pull one piece of art without deleting the row.
- An ordinary banner given a season later drops out of rotation at once, and a
  pin that pointed at it falls through to rotation.
- The seasonal list is not cached. It is one query over a table of tens of
  rows, asked for only while a season is within a day. If it shows up in
  timings, cache it in Redis the way the current banner is.
- A frontend talking to an API from before this change gets ordinary banners
  back, because the unknown `season` parameter is ignored. The frontend guards
  against that by using only rows whose `season` matches what it asked for.
