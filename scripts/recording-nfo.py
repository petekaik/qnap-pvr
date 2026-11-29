#!/usr/bin/env python3
"""recording-nfo.py - write Jellyfin NFO sidecars for TVHeadend DVR recordings.

Reads TVHeadend DVR log entries (JSON files without extension) from
/config/dvr/log and writes Jellyfin "episodedetails" .nfo sidecars next to
the recorded .ts files so that a Jellyfin "Shows" library labels them as
episodes.  A minimal tvshow.nfo is written once per directory (only if it
does not exist yet) and a stale movie.nfo (Jellyfin's wrong movie match) is
removed.

The recorded .ts files themselves are never renamed, moved or deleted.

Usage:
  recording-nfo.py <path.ts> [<path.ts> ...]   write NFOs for those recordings
  recording-nfo.py --all [root]                walk root (default /recordings) for *.ts
  --dry-run (anywhere in argv)                 print what would be written, write nothing
"""

import json
import os
import re
import sys
from datetime import datetime
from typing import Optional, Tuple

DVR_LOG_DIR = "/config/dvr/log"
DEFAULT_ROOT = "/recordings"
EPISODE_TITLE_LIMIT = 60
ELLIPSIS = "\u2026"

# SHOW = title with a leading "Elokuva:" / "Elokuva_" prefix removed.
_MOVIE_PREFIX_RE = re.compile(r"^\s*Elokuva\s*[:_]\s*", re.IGNORECASE)


def parse_season_episode(title: str, subtitle: str) -> Tuple[Optional[int], Optional[int]]:
    """Try to extract season and episode numbers from title/subtitle.

    Supports Finnish and English listings:
      "Kausi 4, 4/12. Akvarelli."
      "Kausi 31. Jakso 7-22."
      "Jakso 7-10."
      "4/12."
      "Season 4, 4/12."
      "Season 4 Episode 5"
      "S04E04"
      "s02-e03"
      "Kausi 1, 3/4."
    Returns (season, episode) or (None, None) if not found.
    """
    text = f"{title} {subtitle}"

    # "S04E04", "s02-e03" (also "S31E07" etc.)
    m = re.search(r"[Ss]\s*(\d+)\s*[Ee-]\s*(\d+)", text)
    if m:
        return int(m.group(1)), int(m.group(2))

    # "Kausi 4, 4/12" or "Kausi 4. 4/12" or "Kausi 4 4/12"
    m = re.search(r"[Kk]ausi\s*(\d+)[,.]?\s*(\d+)\s*/\s*\d+", text)
    if m:
        return int(m.group(1)), int(m.group(2))

    # "Kausi 31. Jakso 7-22" or "Kausi 31, Jakso 7-22"
    m = re.search(r"[Kk]ausi\s*(\d+)\D+[Jj]akso\s*(\d+)\D", text)
    if m:
        return int(m.group(1)), int(m.group(2))

    # "Season 4, 4/12" or "Season 4 Episode 4"
    m = re.search(r"[Ss]eason\s*(\d+)[,.]?\s*(?:[Ee]pisode\s*)?(\d+)\s*/?\s*\d*", text)
    if m and m.group(2):
        return int(m.group(1)), int(m.group(2))

    # "Jakso 7-22" - take the first episode number
    m = re.search(r"[Jj]akso\s*(\d+)[-\s]\s*(\d+)", text)
    if m:
        return None, int(m.group(1))

    # Bare "4/12." at the start of the subtitle (Finnish short form)
    m = re.search(r"(?:^|[.])\s*(\d+)\s*/\s*\d+", text)
    if m:
        return None, int(m.group(1))

    # English "Episode 5" or "Ep 5"
    m = re.search(r"[Ee]p(?:isode)?\s*(\d+)", text)
    if m:
        return None, int(m.group(1))

    return None, None


def lang_text(field) -> str:
    """Extract text from a TVH multilang dict: "fin", else first value, else ""."""
    if not isinstance(field, dict):
        return ""
    if "fin" in field:
        value = field["fin"]
        if isinstance(value, str):
            return value
        return "" if value is None else str(value)
    for value in field.values():
        if isinstance(value, str):
            return value
    return ""


def xml_escape(text: str) -> str:
    """Escape &, < and > for use in XML text nodes."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def show_name(title: str) -> str:
    """Title with a leading "Elokuva:" / "Elokuva_" prefix removed, stripped."""
    return _MOVIE_PREFIX_RE.sub("", title).strip()


def aired_date(entry: dict) -> str:
    """Local calendar date (YYYY-MM-DD) of the recording start."""
    try:
        start = int(entry.get("start", 0))
    except (TypeError, ValueError):
        start = 0
    try:
        return datetime.fromtimestamp(start).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


def episode_title(subtitle: str, show: str, aired: str) -> str:
    """Episode title: the subtitle, shortened when needed."""
    sub = subtitle.strip()
    if not sub:
        return (show + " " + aired).strip()
    if len(sub) <= EPISODE_TITLE_LIMIT:
        return sub
    # Longer than the limit: cut at the first ". " within the first N chars...
    cut = sub.find(". ", 0, EPISODE_TITLE_LIMIT)
    if cut > 0:
        return sub[:cut].rstrip()
    # ...otherwise at the last space before the limit, with an ellipsis.
    space = sub.rfind(" ", 0, EPISODE_TITLE_LIMIT)
    if space > 0:
        return sub[:space].rstrip() + ELLIPSIS
    return sub[:EPISODE_TITLE_LIMIT].rstrip() + ELLIPSIS


def episode_nfo(show: str, ep_title: str, plot: str, season, episode, aired: str) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        "<episodedetails>",
        f"  <title>{xml_escape(ep_title)}</title>",
        f"  <showtitle>{xml_escape(show)}</showtitle>",
    ]
    if season is not None:
        lines.append(f"  <season>{season}</season>")
    if episode is not None:
        lines.append(f"  <episode>{episode}</episode>")
    lines.append(f"  <plot>{xml_escape(plot)}</plot>")
    lines.append(f"  <aired>{xml_escape(aired)}</aired>")
    lines.append("  <lockdata>true</lockdata>")
    lines.append("</episodedetails>")
    return "\n".join(lines) + "\n"


def series_nfo(show: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        "<tvshow>\n"
        f"  <title>{xml_escape(show)}</title>\n"
        "</tvshow>\n"
    )


def build_index(log_dir: str = DVR_LOG_DIR):
    """Build the filename -> DVR entry indexes once per run.

    The primary index matches on the exact full path of files[].filename;
    the secondary index maps the basename for the fallback match.
    """
    by_full = {}
    by_base = {}
    try:
        names = sorted(os.listdir(log_dir))
    except OSError as exc:
        print(f"recording-nfo: cannot read DVR log directory {log_dir}: {exc}", file=sys.stderr)
        return by_full, by_base
    for name in names:
        path = os.path.join(log_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                entry = json.load(fh)
        except (OSError, ValueError):
            continue  # unreadable JSON: skip
        if not isinstance(entry, dict):
            continue
        files = entry.get("files")
        if not isinstance(files, list):
            continue
        for info in files:
            if not isinstance(info, dict):
                continue
            filename = info.get("filename")
            if not isinstance(filename, str) or not filename:
                continue
            by_full[filename] = entry
            by_base.setdefault(os.path.basename(filename), entry)
    return by_full, by_base


def find_entry(ts_path: str, by_full: dict, by_base: dict):
    """Entry for a .ts path: exact full path first, basename fallback second."""
    entry = by_full.get(ts_path)
    if entry is None:
        entry = by_full.get(os.path.abspath(ts_path))
    if entry is None:
        entry = by_base.get(os.path.basename(ts_path))
    return entry


def read_text(path: str):
    """Existing file contents, or None if missing/unreadable."""
    try:
        with open(path, "r", encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, ValueError):
        return None


def write_atomic(path: str, content: str) -> None:
    """Write content to <path>.tmp in the same dir, then os.replace."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write_or_report(path: str, content: str, dry_run: bool) -> None:
    if dry_run:
        print(f"wrote {path}")
        return
    try:
        write_atomic(path, content)
        print(f"wrote {path}")
    except OSError as exc:
        print(f"recording-nfo: cannot write {path}: {exc}", file=sys.stderr)


def remove_or_report(path: str, dry_run: bool) -> None:
    if dry_run:
        print(f"removed {path}")
        return
    try:
        os.remove(path)
        print(f"removed {path}")
    except OSError as exc:
        print(f"recording-nfo: cannot remove {path}: {exc}", file=sys.stderr)


def process_recording(ts_path: str, entry: dict, dry_run: bool, planned_tvshow: set) -> None:
    """Write sidecars for one recording (episode NFO, tvshow.nfo, movie.nfo)."""
    directory = os.path.dirname(ts_path) or "."
    nfo_path = os.path.splitext(ts_path)[0] + ".nfo"

    title = lang_text(entry.get("title"))
    subtitle = lang_text(entry.get("subtitle"))
    description = lang_text(entry.get("description"))
    show = show_name(title)
    plot = description if description.strip() else subtitle
    aired = aired_date(entry)
    ep_title = episode_title(subtitle, show, aired)
    season, episode = parse_season_episode(title, subtitle + " " + description)

    # 1) episode sidecar next to the .ts (skip when identical)
    content = episode_nfo(show, ep_title, plot, season, episode, aired)
    if read_text(nfo_path) == content:
        print(f"unchanged {nfo_path}")
    else:
        write_or_report(nfo_path, content, dry_run)

    # 2) series NFO in the directory, only if it does not exist yet
    tvshow_path = os.path.join(directory, "tvshow.nfo")
    if tvshow_path not in planned_tvshow and not os.path.exists(tvshow_path):
        planned_tvshow.add(tvshow_path)
        write_or_report(tvshow_path, series_nfo(show), dry_run)

    # 3) remove a wrong movie match that Jellyfin left behind
    movie_path = os.path.join(directory, "movie.nfo")
    if os.path.exists(movie_path):
        remove_or_report(movie_path, dry_run)


def walk_ts(root: str) -> list:
    """All *.ts files under root, sorted for deterministic order."""
    found = []
    if not os.path.isdir(root):
        print(f"recording-nfo: root directory not found: {root}", file=sys.stderr)
        return found
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if name.lower().endswith(".ts"):
                found.append(os.path.join(dirpath, name))
    return found


def dedupe(paths) -> list:
    """Keep the first occurrence of each path (normalised key), in order."""
    seen = set()
    kept = []
    for path in paths:
        key = os.path.abspath(path)
        if key in seen:
            continue
        seen.add(key)
        kept.append(path)
    return kept


def print_usage() -> None:
    print(
        "usage: recording-nfo.py <path.ts> [<path.ts> ...]\n"
        "       recording-nfo.py --all [root]\n"
        "       --dry-run (anywhere in argv): print what would be written, write nothing",
        file=sys.stderr,
    )


def main(argv) -> int:
    dry_run = "--dry-run" in argv
    args = [arg for arg in argv if arg != "--dry-run"]
    if not args:
        print_usage()
        return 2

    if "--all" in args:
        positional = [arg for arg in args if arg != "--all"]
        if len(positional) > 1 or any(arg.startswith("-") for arg in positional):
            print_usage()
            return 2
        root = os.path.abspath(positional[0]) if positional else DEFAULT_ROOT
        paths = dedupe(walk_ts(root))
    else:
        positional = args
        if any(arg.startswith("-") for arg in positional):
            print_usage()
            return 2
        paths = dedupe(positional)

    by_full, by_base = build_index(DVR_LOG_DIR)
    planned_tvshow: set = set()

    for ts_path in paths:
        entry = find_entry(ts_path, by_full, by_base)
        if entry is None:
            print(f"no DVR entry for {ts_path}")
            continue
        try:
            process_recording(ts_path, entry, dry_run, planned_tvshow)
        except Exception as exc:  # keep going with the remaining recordings
            print(f"recording-nfo: error processing {ts_path}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
