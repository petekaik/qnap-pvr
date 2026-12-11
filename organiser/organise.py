#!/usr/bin/env python3
"""organise.py - hardlink transcoded TVHeadend MP4s into a Jellyfin library.

SRC holds transcoder output that mirrors the TVHeadend recording tree; those
names carry no season/episode info.  Identity comes from the DVR log, optional
recording .nfo files and TMDB (OpenRouter as a fallback chooser).  Files are
hardlinked (never copied, never moved) into LIB; SRC copies are pruned only
once the original recording is gone and the link is verified as same-inode.
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple

TMDB_BASE = "https://api.themoviedb.org/3"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
TMDB_TIMEOUT = 20
CACHE_TTL = 7 * 24 * 3600
SCORE_ACCEPT = 0.5
SCORE_MARGIN = 0.15
LLM_MIN_CONFIDENCE = 0.7

SE_STEM_RE = re.compile(r"[Ss](\d{1,2})[Ee](\d{1,3})")
RATING_RE = re.compile(r"\s*\((?:S|\d{1,2})\)$")
ELOKUVA_RE = re.compile(r"^\s*Elokuva[:_]\s*")
ELOKUVA_WORD_RE = re.compile(r"^Elokuva(?:[:_\s]|$)")
SIDE_REMAINDERS = {".edl", "-thumb.jpg", ".srt"}
SIDE_LANG_SRT_RE = re.compile(r"^\.[a-z]{2,3}(\.forced)?\.srt$")
XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>\n'


# ------------------------------------------------------------- text helpers

def pick_lang(value) -> str:
    """DVR fields may be {"fin": "..."} dicts: prefer "fin", else first value."""
    if isinstance(value, dict):
        if value.get("fin"):
            return str(value["fin"])
        for v in value.values():
            if v:
                return str(v)
        return ""
    return str(value) if value else ""


def norm_tokens(text: str) -> List[str]:
    text = unicodedata.normalize("NFC", text or "").lower()
    return [w for w in re.findall(r"[^\W\d_]+", text, re.UNICODE) if len(w) >= 3]


def sim(a: str, b: str) -> float:
    """Coverage of a's tokens by b's; tokens match when first 5 chars equal."""
    ta, tb = norm_tokens(a), norm_tokens(b)
    if not ta:
        return 0.0
    return sum(1 for t in ta if any(t[:5] == u[:5] for u in tb)) / len(ta)


def norm_title(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "").lower()
    return re.sub(r"[\W_]+", " ", text, flags=re.UNICODE).strip()


def sanitize(name: str) -> str:
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, " ")
    return re.sub(r"\s+", " ", name).strip(" .")


def tidy_folder(folder: str) -> str:
    name = folder.replace("_", " ")
    while True:
        trimmed = RATING_RE.sub("", name).rstrip("-").strip()
        if trimmed == name:
            break
        name = trimmed
    return ELOKUVA_RE.sub("", name).strip()


def show_from(entry, nfo, folder: str) -> str:
    show = pick_lang(entry.get("title")).strip() if entry else ""
    if not show and nfo:
        show = (nfo.get("showtitle") or "").strip()
    if show:
        return ELOKUVA_RE.sub("", show).strip()
    return tidy_folder(folder)


def text_from(entry, nfo, stem: str) -> str:
    text = ""
    if entry:
        text = pick_lang(entry.get("description")).strip()
        if not text:
            text = pick_lang(entry.get("subtitle")).strip()
    if not text and nfo:
        text = (nfo.get("plot") or "").strip()
    if not text:
        marker = stem.find("_-_")
        if marker >= 0:
            text = re.sub(r"[-_]+", " ", stem[marker + 3:]).strip()
    return text


def looks_like_movie(entry, folder: str) -> bool:
    if str((entry or {}).get("content_type", "")).strip() == "1":
        return True
    title = (entry or {}).get("title")
    values = title.values() if isinstance(title, dict) else [title]
    for value in values:
        if isinstance(value, str) and ELOKUVA_WORD_RE.match(value.strip()):
            return True
    return bool(ELOKUVA_WORD_RE.match((folder or "").strip()))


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
    m = re.search(r"[Ee]p(?:isode)?\\s*(\d+)", text)
    if m:
        return None, int(m.group(1))

    return None, None


def showdir_name(name: str, year: str) -> str:
    base = sanitize(name) or "Unknown"
    return f"{base} ({year})" if year else base


def dest_for_episode(lib, show_name: str, year: str, cand: dict) -> str:
    """Library path (relative to lib) for a matched episode."""
    showdir = showdir_name(show_name, year)
    s, e = int(cand.get("s") or 0), int(cand.get("e") or 0)
    name = sanitize(cand.get("en_name") or cand.get("fi_name") or "")
    tail = f" - {name}" if name else ""
    return f"Shows/{showdir}/Season {s:02d}/{showdir} - S{s:02d}E{e:02d}{tail}.mp4"


def score_candidates(text: str, candidates: List[dict]) -> List[Tuple[float, dict]]:
    """Rank episodes by how much of the guide text they cover, WEIGHTED BY
    RARITY. Plain coverage let a three-word filename fragment such as
    "Bender saa kuulla" match whichever episode mentions Bender first: the
    characters' names are in nearly every overview. A token's weight is its
    inverse document frequency across this show's episodes, so a word every
    episode shares counts for ~nothing and a distinctive one decides."""
    def stems(t: str) -> set:
        return {w[:5] for w in norm_tokens(t)}
    docs = [stems(" ".join([c.get("fi_overview") or "", c.get("fi_name") or "",
                            c.get("en_overview") or "", c.get("en_name") or ""]))
            for c in candidates]
    n = len(docs)
    df: Dict[str, int] = {}
    for d in docs:
        for w in d:
            df[w] = df.get(w, 0) + 1
    want = stems(text)
    weight = {w: math.log((n + 1) / (df.get(w, 0) + 1)) for w in want}
    total = sum(weight.values())
    ranked = []
    for cand, doc in zip(candidates, docs):
        score = (sum(weight[w] for w in want if w in doc) / total) if total > 0 else 0.0
        ranked.append((score, cand))
    ranked.sort(key=lambda item: (-item[0], item[1].get("s") or 0, item[1].get("e") or 0))
    return ranked


def choose_episode(text: str, s: Optional[int], e: Optional[int],
                   candidates: List[dict], llm=None) -> Tuple[Optional[dict], str]:
    """Pick the TMDB episode candidate. Returns (candidate|None, reason)."""
    if not candidates:
        return None, "no episodes"
    if s is not None and e is not None:
        for cand in candidates:
            if cand.get("s") == s and cand.get("e") == e:
                return cand, "numbered"
        # THE BROADCASTER'S NUMBER OUTRANKS TMDB'S GAPS. Teknavi's season 32
        # is not on TMDB, but the guide says S32E02: a guess from the text
        # would be worse than the stated number, so keep it with no title.
        return {"id": None, "s": s, "e": e, "fi_name": "", "en_name": ""}, \
            "numbered (episode not on TMDB)"
    ranked = score_candidates(text, candidates)
    best, best_cand = ranked[0]
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    if best >= SCORE_ACCEPT and best - second >= SCORE_MARGIN:
        return best_cand, "scored"
    reason = f"uncertain: best={best:.2f} second={second:.2f}"
    if llm is None:
        return None, reason
    cand, note = llm(text, [c for _, c in ranked[:8]])
    if cand is not None:
        return cand, "llm"
    return None, f"{reason}; llm: {note}"


# -------------------------------------------------------------- TMDB client

class TMDB:
    """Minimal TMDB v3 client: Bearer/api_key auth, 20 s timeout, disk cache."""

    def __init__(self, api_key: str, cache_root: Path):
        self.key = api_key
        self.bearer = api_key.startswith("eyJ")
        self.cache_dir = Path(cache_root) / "tmdb"

    def _urls(self, path: str, params: Dict[str, str]) -> Tuple[str, str]:
        clean = {k: str(v) for k, v in params.items() if k != "api_key"}
        safe = TMDB_BASE + path + "?" + urllib.parse.urlencode(clean)
        if not self.bearer:
            clean["api_key"] = self.key        # never lands in the cache name
        return TMDB_BASE + path + "?" + urllib.parse.urlencode(clean), safe

    def get(self, path: str, params: Dict[str, str]) -> Optional[dict]:
        fetch_url, cache_url = self._urls(path, params)
        cpath = self.cache_dir / (
            hashlib.sha1(cache_url.encode("utf-8")).hexdigest() + ".json")
        if cpath.exists() and time.time() - cpath.stat().st_mtime < CACHE_TTL:
            return self._read(cpath)
        headers = {"Accept": "application/json"}
        if self.bearer:
            headers["Authorization"] = "Bearer " + self.key
        data = None
        for attempt in range(2):
            try:
                req = urllib.request.Request(fetch_url, headers=headers)
                with urllib.request.urlopen(req, timeout=TMDB_TIMEOUT) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt == 0:
                    time.sleep(2)
                    continue
                break
            except (urllib.error.URLError, OSError, ValueError):
                break
        if data is not None:
            self._write(cpath, data)
            return data
        print(f"tmdb: request failed: {path}", file=sys.stderr)
        return self._read(cpath)  # stale cache beats nothing

    @staticmethod
    def _read(cpath: Path) -> Optional[dict]:
        try:
            return json.loads(cpath.read_text("utf-8"))
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write(cpath: Path, data) -> None:
        try:
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cpath.write_text(json.dumps(data), "utf-8")
        except OSError:
            pass

    def search_tv(self, show: str) -> Optional[dict]:
        data = self.get("/search/tv", {"query": show, "language": "fi-FI"}) or {}
        results = data.get("results") or []
        if not results:
            return None
        want = norm_title(show)
        for r in results:
            if norm_title(r.get("name")) == want or \
                    norm_title(r.get("original_name")) == want:
                return r
        return results[0]

    def search_movie(self, show: str) -> Optional[dict]:
        data = self.get("/search/movie", {"query": show, "language": "fi-FI"}) or {}
        results = data.get("results") or []
        return results[0] if results else None

    def series(self, show: str):
        """-> (show_id, name, year, candidates) or None when no show found."""
        pick = self.search_tv(show)
        if not pick or pick.get("id") is None:
            return None
        sid = pick.get("id")
        detail = self.get(f"/tv/{sid}", {"language": "en-US"}) or {}
        cands: Dict[Tuple[int, int], dict] = {}
        for season in detail.get("seasons") or []:
            number = int(season.get("season_number") or 0)
            if number < 1:
                continue
            self._merge_season(cands, sid, number, "fi-FI", "fi")
            self._merge_season(cands, sid, number, "en-US", "en")
        year = (detail.get("first_air_date") or pick.get("first_air_date") or "")[:4]
        name = detail.get("name") or pick.get("name") or show
        return sid, name, year, [cands[k] for k in sorted(cands)]

    def _merge_season(self, cands: Dict[Tuple[int, int], dict],
                      sid, number: int, lang: str, tag: str) -> None:
        data = self.get(f"/tv/{sid}/season/{number}", {"language": lang}) or {}
        for ep in data.get("episodes") or []:
            s, e = ep.get("season_number"), ep.get("episode_number")
            if s is None or e is None:
                continue
            cand = cands.setdefault((s, e), {
                "id": ep.get("id"), "s": s, "e": e, "fi_name": "", "fi_overview": "",
                "en_name": "", "en_overview": ""})
            if cand.get("id") in (None, 0) and ep.get("id"):
                cand["id"] = ep.get("id")
            cand[tag + "_name"] = ep.get("name") or ""
            cand[tag + "_overview"] = ep.get("overview") or ""


# ------------------------------------------------------------- LLM fallback

def make_llm(api_key: str, model: str, cache_root: Path, show_id,
             show_name: str, dry_run: bool):
    """OpenRouter chooser; answers must name one of the offered candidate ids."""
    cache_path = Path(cache_root) / "llm.json"
    cache: Dict[str, dict] = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text("utf-8"))
        except (OSError, ValueError):
            cache = {}

    def save() -> None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache), "utf-8")
        except OSError:
            pass

    def judge(answer, ranked: List[dict]):
        if not isinstance(answer, dict):
            return None, "reply had no JSON object"
        try:
            confidence = float(answer.get("confidence"))
        except (TypeError, ValueError):
            return None, "unreadable confidence"
        choice = answer.get("choice")
        if choice is None:
            return None, f"model: none of the candidates ({confidence:.2f})"
        try:
            choice = int(choice)
        except (TypeError, ValueError):
            return None, "unreadable choice"
        for cand in ranked:
            if cand.get("id") == choice:
                if confidence >= LLM_MIN_CONFIDENCE:
                    return cand, "ok"
                return None, f"confidence {confidence:.2f} below {LLM_MIN_CONFIDENCE}"
        return None, f"choice {choice} not among the offered ids"

    def llm(text: str, ranked: List[dict]):
        sha = hashlib.sha1(f"{text}{show_id}".encode("utf-8")).hexdigest()
        if sha in cache:
            return judge(cache[sha], ranked)
        if dry_run:
            return None, "no cached LLM answer (dry-run)"
        lines = []
        for cand in ranked:
            sn, en = int(cand.get("s") or 0), int(cand.get("e") or 0)
            lines.append(
                f"id={cand.get('id')} S{sn:02d}E{en:02d} | "
                f"fi: {(cand.get('fi_name') or '')[:300]} / "
                f"{(cand.get('fi_overview') or '')[:300]} | "
                f"en: {(cand.get('en_name') or '')[:300]} / "
                f"{(cand.get('en_overview') or '')[:300]}")
        payload = json.dumps({
            "model": model, "temperature": 0, "max_tokens": 4000,
            "messages": [
                {"role": "system",
                 "content": 'You match a Finnish TV guide text to one TMDB episode '
                            'candidate. Answer ONLY JSON {"choice": <candidate id or '
                            'null>, "confidence": <0..1>}.'},
                {"role": "user",
                 "content": f"Show: {show_name} (TMDB id {show_id})\n"
                            f"Guide text: {text}\nCandidates:\n" + "\n".join(lines) +
                            '\nWhich candidate matches? Answer ONLY JSON '
                            '{"choice": <candidate id or null>, "confidence": <0..1>}.'},
            ],
        }).encode("utf-8")
        request = urllib.request.Request(
            OPENROUTER_URL, data=payload,
            headers={"Authorization": "Bearer " + api_key,
                     "Content-Type": "application/json"})
        content = ""
        try:
            with urllib.request.urlopen(request, timeout=180) as resp:
                reply = json.loads(resp.read().decode("utf-8"))
            content = str(reply["choices"][0]["message"]["content"])
        except Exception as exc:
            return None, f"error: {type(exc).__name__}"
        finally:
            time.sleep(3)
        answer: dict = {}
        found = re.search(r"\{[^{}]*\}", content, re.S)
        if found:
            try:
                answer = json.loads(found.group(0))
            except ValueError:
                answer = {}
        # ONLY A REAL ANSWER IS CACHED. An empty reply (a rate-limited free
        # model, or a reasoning model that spent its budget before answering)
        # was cached as {} and would never have been asked again.
        if "confidence" not in answer:
            return None, "model gave no answer (will retry next run)"
        cache[sha] = answer
        save()
        return judge(answer, ranked)

    return llm


# ------------------------------------------------------------ file handling

def load_dvr_index(dvr_dir: Path) -> Dict[str, dict]:
    index: Dict[str, dict] = {}
    if not dvr_dir.is_dir():
        return index
    for path in sorted(dvr_dir.iterdir()):
        if not path.is_file():
            continue
        try:
            entry = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(entry, dict):
            continue
        start = entry.get("start") or 0
        for finfo in entry.get("files") or []:
            filename = (finfo or {}).get("filename")
            if not filename:
                continue
            stem = Path(filename).stem
            current = index.get(stem)
            if current is None or start >= (current.get("start") or 0):
                index[stem] = entry
    return index


def load_recording_nfo(rec_root: Path, rel: Path) -> Optional[dict]:
    plain = rel.with_suffix("")
    for path in (rec_root / (plain.as_posix() + ".nfo"),
                 rec_root / (rel.as_posix() + ".nfo"),
                 rec_root / (rel.with_suffix(".ts").as_posix() + ".nfo")):
        try:
            root = ET.parse(str(path)).getroot()
        except (OSError, ValueError, ET.ParseError):
            continue
        data = {}
        for field in ("title", "showtitle", "plot", "aired"):
            element = root.find(field)
            if element is not None and (element.text or "").strip():
                data[field] = element.text.strip()
        if data:
            return data
    return None


def find_sidecars(src: Path) -> List[Path]:
    stem = src.stem
    found: List[Path] = []
    try:
        siblings = sorted(src.parent.iterdir())
    except OSError:
        return found
    for path in siblings:
        if path == src or not path.is_file() or not path.name.startswith(stem):
            continue
        rest = path.name[len(stem):].lower()
        if rest in SIDE_REMAINDERS or SIDE_LANG_SRT_RE.match(rest):
            found.append(path)
    return found


def arrange(src: Path, dest: Path, dry: bool) -> str:
    """Hardlink src at dest (never copy). -> linked | unchanged | dup | error."""
    if dest.exists():
        try:
            return "unchanged" if os.path.samefile(src, dest) else "dup"
        except OSError:
            return "dup"
    if dry:
        return "linked"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.link(src, dest)
        return "linked"
    except FileExistsError:
        try:
            return "unchanged" if os.path.samefile(src, dest) else "dup"
        except OSError:
            return "dup"
    except OSError:
        return "error"


def nfo_doc(kind: str, name: str, tmdb_id) -> str:
    from xml.sax.saxutils import escape
    body = (f"<title>{escape(name or '')}</title>"
            f'<uniqueid type="tmdb" default="true">{tmdb_id}</uniqueid>'
            f"<tmdbid>{tmdb_id}</tmdbid>")
    return f"{XML_DECL}<{kind}>{body}</{kind}>\n"


def write_nfo(path: Path, content: str, dry: bool) -> None:
    if dry or path.exists():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, "utf-8")
    except OSError:
        pass


def scan_files(src: Path) -> List[Path]:
    if not src.is_dir():
        return []
    files = []
    for path in sorted(src.rglob("*")):
        if path.name.endswith(".part"):
            continue
        if path.is_file() and path.name.endswith(".mp4"):
            files.append(path)
    return files


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="organise.py",
        description="Hardlink transcoded TVHeadend MP4s into a Jellyfin library "
                    "using TMDB lookups.")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan, touch nothing (TMDB cache may fill)")
    ap.add_argument("--no-llm", action="store_true",
                    help="never call OpenRouter, even if a key is set")
    ap.add_argument("--no-prune", action="store_true",
                    help="never delete files under SRC")
    ap.add_argument("--only", metavar="SUBSTRING", default="",
                    help="process only recordings whose relative path contains this")
    ap.add_argument("--limit", type=int, default=0,
                    help="process at most N files (0 = no limit)")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)

    tmdb_key = os.environ.get("TMDB_API_KEY", "").strip()
    if not tmdb_key:
        print("TMDB_API_KEY is not set - cannot identify recordings via TMDB.",
              file=sys.stderr)
        return 2

    src = Path(os.environ.get("SRC", "/media/transcoded"))
    rec = Path(os.environ.get("REC", "/recordings"))
    dvr_dir = Path(os.environ.get("DVR_LOG", "/config/dvr/log"))
    lib = Path(os.environ.get("LIB", "/media/library"))
    cache_root = Path(os.environ.get("CACHE", "/cache"))
    model = os.environ.get("OPENROUTER_MODEL") or DEFAULT_MODEL
    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()

    if not src.is_dir():
        print(f"SRC directory not found: {src}", file=sys.stderr)

    tmdb = TMDB(tmdb_key, cache_root)
    dvr_index = load_dvr_index(dvr_dir)

    counts = {"linked": 0, "unchanged": 0, "duplicates": 0,
              "unmatched": 0, "pruned": 0}
    unmatched: List[Tuple[str, str]] = []
    done = 0

    def bail(relposix: str, reason: str) -> None:
        unmatched.append((relposix, reason))
        counts["unmatched"] += 1
        print(f"UNMATCHED {relposix}: {reason}")

    # PRUNING READS "THE RECORDING IS GONE" FROM ITS ABSENCE, so an unmounted
    # or empty recordings tree would read as "every recording is gone" and
    # prune the whole transcoded tree. Prune only when REC visibly holds
    # recordings.
    rec_ok = rec.is_dir() and next(rec.rglob("*.ts"), None) is not None
    if not rec_ok and not args.no_prune:
        print(f"NOTE {rec} holds no .ts files; pruning is off for this run")
    for mp4 in scan_files(src):
        rel = mp4.relative_to(src)
        parts = rel.parts
        if any(part.startswith(".") for part in parts):
            continue
        relposix = rel.as_posix()
        if args.only and args.only.lower() not in relposix.lower():
            continue
        if args.limit and done >= args.limit:
            break
        done += 1

        stem = mp4.stem
        folder = parts[0]
        entry = dvr_index.get(stem)
        nfo = load_recording_nfo(rec, rel)

        text = text_from(entry, nfo, stem)
        show_base = folder if len(parts) > 1 else stem.split("_-_", 1)[0]
        show = show_from(entry, nfo, show_base)
        if not show or show.casefold() == "elokuva":
            show = text or re.sub(r"[-_]+", " ", stem).strip()

        m = SE_STEM_RE.search(stem)
        if m:
            s, e = int(m.group(1)), int(m.group(2))
        else:
            s, e = parse_season_episode(show, text)

        if looks_like_movie(entry, folder):
            movie = tmdb.search_movie(show)
            if not movie:
                bail(relposix, "no TMDB movie")
                continue
            title = str(movie.get("title") or show).strip() or "Unknown"
            year = (movie.get("release_date") or "")[:4]
            showdir = showdir_name(title, year)
            dest_rel = f"Movies/{showdir}/{showdir}.mp4"
            nfo_rel = f"Movies/{showdir}/movie.nfo"
            nfo_text = nfo_doc("movie", title, movie.get("id"))
        else:
            found = tmdb.series(show)
            if not found:
                bail(relposix, "no TMDB show")
                continue
            show_id, show_name, year, candidates = found
            if not candidates:
                bail(relposix, "no episodes")
                continue
            llm = None
            if openrouter_key and not args.no_llm:
                llm = make_llm(openrouter_key, model, cache_root,
                               show_id, show_name, args.dry_run)
            cand, reason = choose_episode(text, s, e, candidates, llm=llm)
            if cand is None:
                bail(relposix, reason)
                continue
            showdir = showdir_name(show_name, year)
            dest_rel = dest_for_episode(lib, show_name, year, cand)
            nfo_rel = f"Shows/{showdir}/tvshow.nfo"
            nfo_text = nfo_doc("tvshow", show_name, show_id)

        dest = lib / dest_rel
        state = arrange(mp4, dest, args.dry_run)
        if state == "error":
            bail(relposix, "hardlink failed (cross-device or permissions?)")
            continue
        if state == "dup":
            dup_rel = ".duplicates/" + relposix
            arrange(mp4, lib / dup_rel, args.dry_run)
            print(f"DUP {relposix} -> {dup_rel}")
            counts["duplicates"] += 1
            continue
        if state == "linked":
            print(f"LINK {relposix} -> {dest_rel}")
            counts["linked"] += 1
        else:
            print(f"UNCHANGED {relposix} -> {dest_rel}")
            counts["unchanged"] += 1

        write_nfo(lib / nfo_rel, nfo_text, args.dry_run)
        prunable: List[Path] = []
        for sidecar in find_sidecars(mp4):
            rest = sidecar.name[len(stem):]
            if arrange(sidecar, dest.parent / (dest.stem + rest),
                       args.dry_run) in ("linked", "unchanged"):
                prunable.append(sidecar)

        if args.no_prune or not rec_ok:
            continue
        if (rec / rel.with_suffix(".ts").as_posix()).exists():
            continue
        if args.dry_run:
            print(f"PRUNE {relposix}")
            counts["pruned"] += 1
            continue
        try:
            same = os.path.samefile(mp4, dest)
        except OSError:
            continue
        if not same:
            continue
        try:
            mp4.unlink()
        except OSError:
            continue
        for sidecar in prunable:
            try:
                sidecar.unlink()
            except OSError:
                pass
        print(f"PRUNE {relposix}")
        counts["pruned"] += 1

    if not args.dry_run:
        try:
            lib.mkdir(parents=True, exist_ok=True)
            (lib / ".unmatched.log").write_text(
                "".join(f"{rp}\t{why}\n" for rp, why in unmatched), "utf-8")
        except OSError:
            pass

    print(f"linked={counts['linked']} unchanged={counts['unchanged']} "
          f"duplicates={counts['duplicates']} unmatched={counts['unmatched']} "
          f"pruned={counts['pruned']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
