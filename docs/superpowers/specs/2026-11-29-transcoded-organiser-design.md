# Transcoded organiser: design

## Why

TVH recordings are raw data. The transcoded MP4s are what people watch, so they
need to land in Jellyfin with the right show, season, episode, posters and
banners. Today they don't, for two reasons:

- They keep the recording's name, `Futurama_-_Bender-ryhtyy-selvitt.mp4`, which
  has no season or episode number.
- Their `.nfo` files were written by Jellyfin itself and are empty.

102 of the 113 transcoded files are Futurama.

## Goals

- Every transcoded episode is identified as a TMDB show plus season and episode,
  and every movie as a TMDB movie. It is then named and placed the way Jellyfin
  expects, and Jellyfin fetches the art.
- When the program can't tell which episode a file is, it says so and leaves the
  file where it is. A wrong episode number is worse than none.
- The model is used only for uncertain matches, and only free-tier models.

## Non-goals

- Renaming, moving or tagging anything under `recordings/`. That stays TVH's raw
  data.
- Changing the CuBox worker.

## The constraint that shapes it

The CuBox worker treats a recording as finished when its output exists at the
mirrored path: `worker.sh` `is_done()` checks `<out>/<rel>.mp4`. Moving that
file would make the worker transcode the recording again, for as long as the
recording exists.

So the organiser never moves the worker's output. It **hardlinks** it into a
separate library tree. Both trees are on the same volume, so the link costs no
extra space.

Once TVH has deleted the source recording, nothing can redo the transcode. At
that point the organiser removes the mirror copy, and the library link is the
only copy left.

## Layout

```
media/transcoded/...                                worker output, untouched (Jellyfin stops reading it)
media/library/Shows/Futurama (1999)/Season 03/Futurama (1999) - S03E08 - Episode Title.mp4
                                     (+ .edl, -thumb.jpg, .srt with the same base name)
media/library/Shows/Futurama (1999)/tvshow.nfo      <uniqueid type="tmdb">615</uniqueid>
media/library/Movies/Title (Year)/Title (Year).mp4  (+ movie.nfo with the tmdb uniqueid)
media/library/.unmatched.log                        one line per file it could not place, and why
media/library/.duplicates/                          a second copy of an episode already placed
```

You point two Jellyfin libraries at it, as a manual step: **Shows** →
`/media/library/Shows` and **Movies** → `/media/library/Movies`. Then delete
the old "Transcoded" library.

## How a file is matched

1. **Gather what is known about the file**, in this order:
   - the recording's DVR log entry: title, subtitle, description, start,
     `content_type`;
   - the recording's `.nfo` written by `recording-nfo.py` (it outlives the DVR
     entry);
   - for files whose recording is already gone, only the folder name and the
     subtitle fragment in the filename.
2. **Find the TMDB show or movie.** Use DVB content type 1 or the `Elokuva:`
   prefix to decide movie versus series, then search TMDB by title. Results are
   cached per title.
3. **Find the episode.** Fetch every season's episodes once per show, in `fi-FI`
   and `en-US`, and cache them. Score each episode's Finnish overview and title
   against the guide description, or against the filename fragment.
   - If the best score is high and clearly ahead of the second, accept it.
4. **Use the model only for uncertain cases.** Send a free OpenRouter model the
   guide text and the top 5 candidates, in both languages. It must return one
   TMDB episode id from that list, or `none`. Anything else counts as `none`.
5. **When nothing is accepted**, log the file to `.unmatched.log` and leave it.
   It is retried on the next run, and the cache keeps a retry cheap.

## Where it runs

It runs as a new `organiser` service in qnap-pvr's `compose.yml`:
`python:3.12-alpine`, standard library only. It mounts:

- `${DATA}/media` as one volume, so hardlinks work;
- the TVH DVR log, read-only;
- a cache directory.

It runs hourly, after the worker's passes. Secrets come from `.env`:
`TMDB_API_KEY` and `OPENROUTER_API_KEY`. It is idempotent and has a `--dry-run`
mode that prints the plan without touching anything.

## Decided by Claude, correct if wrong

- Use hardlinks plus pruning the mirror copy, rather than changing the worker's
  done-test. It is fleet-side code, and T2 delivery is heavier.
- A duplicate episode goes to `.duplicates/` rather than becoming a second
  Jellyfin "version".
- The thresholds for "clearly ahead" start conservative and are tuned against
  the first dry run.

## First live run (2026-11-30)

It ran over the 113 transcoded files. The figures come from the organiser's
own summary line: `linked=59 unchanged=0 duplicates=7 unmatched=47 pruned=48`.

| Outcome | Files | What it means |
|---|---|---|
| Linked | 59 | Hardlinked into `media/library/Shows` under a TMDB episode |
| Duplicates | 7 | A second recording of an episode already linked; kept in `media/library/.duplicates/` |
| Unmatched | 47 | Left in place and listed in `media/library/.unmatched.log`, not guessed |
| Pruned | 48 | Linked copies whose source recording TVH had already deleted; the library link keeps the file |

Of the 47 unmatched, 40 were a defect in reading the model's reply, not
real uncertainty. 25 were the model answering "none of these", and 15 were
empty replies that had been cached. Fixed in `0270888`; the next hourly run
asks those files again.
