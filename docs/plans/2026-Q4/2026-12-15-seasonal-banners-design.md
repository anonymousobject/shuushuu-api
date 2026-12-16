# Seasonal banners

Date: 2026-12-15
Status: approach chosen by the owner 2026-12-15 ("do the season column");
the details below are the builder's calls unless marked as the owner's
Related: the frontend's Christmas theme
(`<shuushuu-frontend-repo>/docs/plans/2026-Q4/2026-12-15-christmas-theme-design.md`),
rotating banners (`docs/plans/2026-Q1/2026-02-01-rotating-banners-design.md`),
R2 for banners (`docs/plans/2026-Q2/2026-05-08-r2-avatars-banners-design.md`)

## Motivation

The frontend has seasonal themes (Halloween, Christmas) that stand in for a
person's saved theme while their season runs. Christmas has banner art of its
own. That art was first bundled in the frontend repo; the owner moved it out:
"we should upload the banners to r2 instead of committing to the repo". Banner
art lives in R2 with a row in `banners`, so seasonal art should too.

Two things stand in the way today. A row in `banners` joins the normal
rotation, so Christmas art would show up at random all year. And the frontend
only ever learns the URL of the banner currently in rotation, so it cannot
find a seasonal one.

## Goals, non-goals

- A banner row can be marked as belonging to a season. Such a row never
  appears in rotation, in the banner list people pin from, or as a pin.
- The frontend can ask for one season's banners and get their URLs, built the
  same way as every other banner URL (R2 when `in_r2`, local otherwise).
- Seasonal files reach R2 by the existing route: a row, the file in the banner
  directory, `scripts/r2_sync.py banners-backfill`.

Not goals: an upload endpoint (banners are still seeded by hand); the server
knowing when a season runs (the frontend decides the season from the browser's
local date, ADR 0003 in the frontend repo); a list of valid seasons in the API.

## Approaches considered

1. **A `season` column on `banners` (chosen by the owner).** Seasonal art is
   ordinary banner data; "which look and size does this art fit" is already
   expressed by `size`, `supports_light` and `supports_dark`, so filling a gap
   later is a row and an upload, with no deploy.
2. **Fixed filenames beside the current banner.** The frontend would take the
   directory of whatever banner URL it was given and append a known filename.
   No backend change, but it breaks when that banner is in a different store
   than the seasonal files, and it hard-codes filenames in the frontend.
3. **A frontend setting for the banner base URL.** No backend change, but one
   more per-host value to keep in step with this repo's `BANNER_BASE_URL` and
   `R2_PUBLIC_CDN_URL`.

## Decisions

- **Column.** `banners.season`: nullable string, max 32, default NULL. NULL
  means an ordinary banner. The value is the frontend's seasonal theme id
  (`christmas`, `halloween`). It is a free string, not an enum: the list of
  seasons belongs to the frontend, and an enum here would need a migration
  for every new season.
- **Rotation.** `GET /banners/current` only ever picks rows with
  `season IS NULL`. A pinned banner that has since been given a season is
  ignored, like an inactive one.
- **Pins.** Pinning a seasonal banner is refused with 400.
- **Listing.** `GET /banners` gains an optional `season` query parameter.
  Without it the list holds only ordinary banners (`season IS NULL`), so the
  pin picker never shows seasonal art. With `season=christmas` it holds only
  that season's active banners. No new endpoint and no new response model.
- **Response.** `BannerResponse` gains `season: str | None`. The frontend
  needs it as a guard: an API from before this change ignores the unknown
  `season` parameter and returns ordinary banners, and the frontend must not
  mistake those for seasonal ones.
- **No cache.** The seasonal list is one query over a table of tens of rows,
  asked for only while a season is near. If it shows up in timings, cache it
  in Redis the way the current banner is.
- **Backfill.** Unchanged. It walks every row with `in_r2 = false`, whatever
  its season.

## Seeding the Christmas banners (by hand, per environment)

Two finished files, both 1400px wide:

| File | size | supports_light | supports_dark |
|------|------|----------------|---------------|
| `christmas-banner-small.png` (86px, pale) | small | true | false |
| `christmas-banner-large.png` (200px, dark) | large | false | true |

Put the files in `BANNER_STORAGE_PATH`, insert the two rows with
`season = 'christmas'`, `active = true`, `in_r2 = false`, then run
`uv run python scripts/r2_sync.py banners-backfill` where R2 is enabled. A
small dark or a large light banner added later is one more row.

## Testing

- Rotation never returns a seasonal row, including when only seasonal rows
  match the theme and size (404, as for an empty table).
- A pin pointing at a row that later gets a season falls through to rotation.
- Pinning a seasonal row is refused.
- The list without `season` leaves seasonal rows out of `items` and `total`;
  with `season` it holds exactly that season's active rows; an unknown season
  gives an empty list, not an error.
- `BannerResponse` carries `season`, and a cached response from before the
  change (no `season` key) still loads.
- The migration applies and reverses.

## Rollout

Deploy this before the frontend change that reads it. Old frontends are
unaffected: they never send `season`, and no row has one until the Christmas
rows are seeded.
