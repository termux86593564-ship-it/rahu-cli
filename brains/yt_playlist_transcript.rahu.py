# @rahu {"v":3,"id":"yt_playlist_transcript","name":"YT Playlist Transcript","desc":"YouTube Playlist တစ်ခုလုံး၏ Transcript များကို ဗီဒီယိုမဒေါင်းဘဲ .md / .txt / .srt အဖြစ် အမြန်ဆွဲထုတ်ရန်","engine":"python","mode":"oneshot","libs":["yt-dlp","requests"],"perms":["internet","storage"],"accept_share":["youtube.com","youtu.be"],"chain_input":"PLAYLIST_URL","ui":[{"key":"PLAYLIST_URL","label":"1. YouTube Playlist (သို့) Video Link","type":"url","required":true,"placeholder":"https://www.youtube.com/playlist?list=..."},{"key":"LANG_PREF","label":"2. ဦးစားပေး ဘာသာစကား","type":"select","options":["en,my","my,en","en","Auto (Any)"],"default":"en,my"},{"key":"OUTPUT_FORMAT","label":"3. Output ဖိုင်အမျိုးအစား","type":"select","options":["Combined (.md)","Individual (.txt)","Both (.md + .txt)","Subtitles (.srt)"],"default":"Combined (.md)"},{"key":"INCLUDE_TIMESTAMPS","label":"Timestamp ([00:15]) ထည့်သွင်းမည်","type":"toggle","default":false,"placeholder":"စာကြောင်းရှေ့တွင် ဗီဒီယိုအချိန်မှတ်တမ်း ထည့်ပေးမည်"},{"key":"ALLOW_AUTO_SUBS","label":"Auto-Captions ပါ ဆွဲမည် (Recommended)","type":"toggle","default":true,"placeholder":"Manual Subtitle မပါသော ဗီဒီယိုများအတွက် YouTube Auto-Captions ကို သုံးမည်"},{"key":"MAX_VIDEOS","label":"4. အများဆုံး ဆွဲမည့် Video အရေအတွက်","type":"select","options":["All","10","25","50","100"],"default":"All"},{"key":"DELAY_SEC","label":"5. Video တစ်ခုနှင့်တစ်ခုကြား စောင့်ချိန် (စက္ကန့်)","type":"number","default":2},{"key":"SUBFOLDER_NAME","label":"6. သိမ်းမည့် Folder နာမည် (မထည့်လည်းရ)","type":"text","required":false,"placeholder":"အလွတ်ထားလျှင် Playlist နာမည်ဖြင့် သိမ်းမည်"}]}
# -*- coding: utf-8 -*-
"""
===============================================================================
RAHU Brain: YouTube Playlist Transcript Downloader (yt_playlist_transcript.rahu.py)
Target Engine : RAHU v2 & v3.1 (Uses bundled `yt-dlp` + `requests`, Zero FFmpeg)
Features      :
  1. Works with full YouTube Playlists AND single YouTube Videos seamlessly.
  2. Never downloads video/audio media — fetches only subtitle/caption streams.
  3. Supports Manual Subtitles first, with optional Auto-Generated Captions.
  4. Smart Parser for YouTube `json3`, `vtt`, and `srt` streams:
     - Strips HTML/VTT inline cue tags and decodes HTML entities cleanly.
     - Removes rolling duplicate lines common in YouTube auto-captions.
  5. Flexible Output Modes:
     - Combined (.md)       : Single NotebookLM/Gemini-ready Markdown file.
     - Individual (.txt)    : One clean .txt file per video in a folder.
     - Both (.md + .txt)    : Both master Markdown and per-video .txt files.
     - Subtitles (.srt)     : Standard timestamped .srt subtitle per video.
  6. Rate-Limit Protection: Configurable delay + HTTP 429 retry/backoff.
===============================================================================
"""

import os
import re
import sys
import html
import json
import time
import random
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import requests
import yt_dlp

# Reusable HTTP session for downloading subtitle payload URLs
HTTP = requests.Session()
HTTP.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Mobile Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,my;q=0.8",
})


# ---------------------------------------------------------------------------
# 1. RAHU TELEMETRY & UTILITY HELPERS
# ---------------------------------------------------------------------------
def emit_progress(pct: int, label: str, speed: str = "") -> None:
    """Emit structured progress event for RAHU HUD."""
    clamped = max(0, min(100, int(pct)))
    print(f"[RAHU_PROGRESS] {clamped}|{label}|{speed}", flush=True)


def emit_metric(data: dict) -> None:
    """Emit live counters for RAHU metric cards."""
    print(f"[RAHU_METRIC] {json.dumps(data, ensure_ascii=False)}", flush=True)


def emit_result(title: str, text: str) -> None:
    """Emit final copyable summary card via rahu_native or stdout protocol."""
    clean = str(text).strip()
    try:
        import rahu_native
        rahu_native.result(title, clean, True)
    except Exception:
        one_line = clean.replace("\r\n", "\n").replace("\n", " | ")
        print(f"[RAHU_RESULT] {title}|{one_line[:1800]}", flush=True)


def parse_bool(raw: str, default: bool = False) -> bool:
    val = (raw or "").strip().lower()
    if not val:
        return default
    return val in {"1", "true", "yes", "y", "on"}


def parse_int(raw: str, default: int = 0) -> int:
    val = (raw or "").strip().lower()
    if not val or "all" in val:
        return default
    m = re.search(r"\d+", val)
    return int(m.group(0)) if m else default


def sanitize_filename(name: str, fallback: str = "youtube_transcript") -> str:
    """Create Android-safe folder/file names while preserving Unicode/Burmese."""
    clean = re.sub(r'[\\/*?:"<>|\r\n\t]+', " ", str(name or ""))
    clean = re.sub(r"\s+", " ", clean).strip(" ._")
    return clean[:70] if clean else fallback


def format_mmss(seconds: float) -> str:
    """Format seconds into [MM:SS] or [HH:MM:SS]."""
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def format_srt_time(ms: int) -> str:
    """Format milliseconds into standard SRT timestamp HH:MM:SS,mmm."""
    ms = max(0, int(ms))
    sec, rem_ms = divmod(ms, 1000)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{rem_ms:03d}"


def get_base_output_dir() -> str:
    """Resolve writable /Download/Rahu output folder."""
    candidates = [
        os.environ.get("RAHU_OUTPUT_DIR", "").strip(),
        "/storage/emulated/0/Download/Rahu",
        "/sdcard/Download/Rahu",
        os.path.join(os.getcwd(), "yt_transcripts"),
    ]
    for path in candidates:
        if not path:
            continue
        try:
            os.makedirs(path, exist_ok=True)
            probe = os.path.join(path, ".rahu_yttr_probe")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            return path
        except OSError:
            continue
    return os.getcwd()


# ---------------------------------------------------------------------------
# 2. SUBTITLE TRACK SELECTION & PARSING (JSON3 / VTT / SRT)
# ---------------------------------------------------------------------------
def parse_lang_preferences(pref_raw: str) -> List[str]:
    """Return ordered list of preferred language codes, or empty for 'Auto (Any)'."""
    val = (pref_raw or "en,my").strip().lower()
    if "auto" in val or "any" in val:
        return []
    return [p.strip() for p in val.split(",") if p.strip()]


def match_language_key(available: Dict[str, list], preferred_langs: List[str], orig_lang: str = "") -> Optional[str]:
    """Find best matching language key in a yt-dlp subtitles dict."""
    if not available:
        return None
    keys = list(available.keys())
    lower_map = {k.lower(): k for k in keys}

    # 1. Try user-preferred languages in exact order (then prefix match like en-US / en-orig)
    for pref in preferred_langs:
        if pref in lower_map:
            return lower_map[pref]
        for k in keys:
            kl = k.lower()
            if kl.startswith(pref + "-") or kl.startswith(pref + "_"):
                return k

    # 2. If user chose Auto (Any), prefer video's original language -> English -> first non-live-chat
    if not preferred_langs:
        if orig_lang:
            ol = orig_lang.lower()
            if ol in lower_map:
                return lower_map[ol]
            for k in keys:
                if k.lower().startswith(ol.split("-")[0]):
                    return k
        for fallback_lang in ("en", "en-us", "en-gb", "my"):
            if fallback_lang in lower_map:
                return lower_map[fallback_lang]
        for k in keys:
            if k.lower() != "live_chat":
                return k

    return None


def pick_best_subtitle_track(
    info: dict,
    preferred_langs: List[str],
    allow_auto: bool,
) -> Optional[Tuple[str, str, str, str]]:
    """
    Choose the highest-quality subtitle track from yt-dlp video info.
    Returns (lang_code, source_type['manual'|'auto'], ext, download_url) or None.
    """
    orig_lang = str(info.get("language") or "")
    manual_subs = info.get("subtitles") or {}
    auto_subs = info.get("automatic_captions") or {}

    sources = [("manual", manual_subs)]
    if allow_auto:
        sources.append(("auto", auto_subs))

    # Prefer json3 (cleanest timestamps & text), then vtt, then srt
    preferred_exts = ("json3", "vtt", "srt", "srv3")

    for src_type, sub_dict in sources:
        lang_key = match_language_key(sub_dict, preferred_langs, orig_lang)
        # Fallback: if specific language not found in manual, try auto before giving up
        if not lang_key:
            continue
        formats = sub_dict.get(lang_key) or []
        if not formats:
            continue
        for ext in preferred_exts:
            for fmt in formats:
                if str(fmt.get("ext", "")).lower() == ext and fmt.get("url"):
                    return lang_key, src_type, ext, fmt["url"]
        # Last resort: first format with a URL
        for fmt in formats:
            if fmt.get("url"):
                return lang_key, src_type, str(fmt.get("ext") or "vtt").lower(), fmt["url"]

    # If user picked specific langs (e.g. en,my) and none matched, fallback to any available track
    if preferred_langs:
        return pick_best_subtitle_track(info, [], allow_auto)

    return None


def download_subtitle_payload(url: str) -> str:
    """Download subtitle text with simple HTTP 429 retry handling."""
    for attempt in range(3):
        resp = HTTP.get(url, timeout=25)
        if resp.status_code == 429:
            wait_s = 4 + attempt * 4
            print(f"[WAIT] YouTube 429 rate-limit -> sleeping {wait_s}s...", flush=True)
            time.sleep(wait_s)
            continue
        resp.raise_for_status()
        resp.encoding = "utf-8"
        return resp.text
    raise RuntimeError("YouTube 429 Too Many Requests while fetching subtitle.")


def clean_caption_text(raw: str) -> str:
    """Strip VTT/HTML tags, decode entities, and normalize whitespace."""
    s = re.sub(r"<[^>]+>", "", raw or "")
    s = html.unescape(s)
    s = s.replace("\u200b", "").replace("\ufeff", "")
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def parse_json3_cues(raw_text: str) -> List[Tuple[int, int, str]]:
    """Parse YouTube json3 subtitle payload into [(start_ms, end_ms, text), ...]."""
    data = json.loads(raw_text)
    cues: List[Tuple[int, int, str]] = []
    for ev in data.get("events") or []:
        segs = ev.get("segs")
        if not segs:
            continue
        text = "".join(str(seg.get("utf8") or "") for seg in segs)
        text = clean_caption_text(text.replace("\n", " "))
        if not text:
            continue
        start_ms = int(ev.get("tStartMs") or 0)
        dur_ms = int(ev.get("dDurationMs") or 2000)
        end_ms = start_ms + max(500, dur_ms)
        if cues and cues[-1][2] == text:
            continue
        cues.append((start_ms, end_ms, text))
    return cues


def _parse_ts_to_ms(ts: str) -> int:
    """Convert VTT/SRT timestamp (HH:MM:SS.mmm or MM:SS.mmm) to milliseconds."""
    parts = ts.replace(",", ".").strip().split(":")
    try:
        if len(parts) == 3:
            h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
        elif len(parts) == 2:
            h, m, s = 0, int(parts[0]), float(parts[1])
        else:
            return 0
        return int((h * 3600 + m * 60 + s) * 1000)
    except ValueError:
        return 0


def parse_vtt_or_srt_cues(raw_text: str) -> List[Tuple[int, int, str]]:
    """Parse WebVTT or SRT subtitle text into deduplicated [(start_ms, end_ms, text), ...]."""
    cues: List[Tuple[int, int, str]] = []
    time_re = re.compile(r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})")

    blocks = re.split(r"\r?\n\r?\n+", raw_text.strip())
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        m_time = None
        text_start_idx = 0
        for i, ln in enumerate(lines):
            m = time_re.search(ln)
            if m:
                m_time = m
                text_start_idx = i + 1
                break
        if not m_time:
            continue

        start_ms = _parse_ts_to_ms(m_time.group(1))
        end_ms = _parse_ts_to_ms(m_time.group(2))
        body_lines = [clean_caption_text(ln) for ln in lines[text_start_idx:]]
        body_lines = [ln for ln in body_lines if ln]
        if not body_lines:
            continue

        joined = " ".join(body_lines)
        # Deduplicate rolling auto-caption overlap (where cue N+1 starts with cue N)
        if cues:
            prev_text = cues[-1][2]
            if joined == prev_text or prev_text.endswith(joined):
                continue
            if joined.startswith(prev_text):
                # Replace shorter partial line with the completed rolling line
                cues[-1] = (cues[-1][0], max(cues[-1][1], end_ms), joined)
                continue
        cues.append((start_ms, max(end_ms, start_ms + 500), joined))

    return cues


def parse_subtitles_to_cues(raw_text: str, ext: str) -> List[Tuple[int, int, str]]:
    if ext == "json3":
        try:
            return parse_json3_cues(raw_text)
        except Exception:
            pass
    return parse_vtt_or_srt_cues(raw_text)


def render_plain_text(cues: List[Tuple[int, int, str]], include_timestamps: bool) -> str:
    """Format cues into clean readable text (with or without [MM:SS] timestamps)."""
    if not cues:
        return ""
    if include_timestamps:
        return "\n".join(f"[{format_mmss(st / 1000.0)}] {txt}" for st, _, txt in cues)

    # Group sentences cleanly into readable paragraphs (~5 cues per paragraph)
    paragraphs: List[str] = []
    buf: List[str] = []
    for _, _, txt in cues:
        buf.append(txt)
        if len(buf) >= 5 or txt.endswith((".", "?", "!", "။")):
            paragraphs.append(" ".join(buf))
            buf = []
    if buf:
        paragraphs.append(" ".join(buf))
    return "\n\n".join(paragraphs)


def render_srt(cues: List[Tuple[int, int, str]]) -> str:
    """Format cues into standard valid .srt subtitle file."""
    out: List[str] = []
    for idx, (st, en, txt) in enumerate(cues, 1):
        out.append(f"{idx}\n{format_srt_time(st)} --> {format_srt_time(en)}\n{txt}\n")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 3. PLAYLIST DISCOVERY & MAIN RUNNER
# ---------------------------------------------------------------------------
def fetch_playlist_entries(url: str) -> Tuple[str, List[dict]]:
    """Fast flat extraction of playlist title + video URLs (works for single video too)."""
    opts = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        raise RuntimeError("YouTube Link မှ အချက်အလက် မရယူနိုင်ပါ။ Link မှန်/မမှန် သို့မဟုတ် VPN စစ်ပါ။")

    entries_raw = info.get("entries")
    if entries_raw is not None:
        pl_title = info.get("title") or "YouTube_Playlist"
        entries = []
        for item in entries_raw:
            if not item:
                continue
            vid_id = item.get("id")
            vid_url = item.get("url") or (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else "")
            if vid_url and not vid_url.startswith("http"):
                vid_url = f"https://www.youtube.com/watch?v={vid_url}"
            if not vid_url:
                continue
            entries.append({
                "id": vid_id or "",
                "title": item.get("title") or f"Video_{len(entries) + 1}",
                "url": vid_url,
            })
        return pl_title, entries

    # Single video URL
    vid_id = info.get("id") or ""
    vid_url = info.get("webpage_url") or url
    title = info.get("title") or f"YouTube_{vid_id or 'Video'}"
    return title, [{"id": vid_id, "title": title, "url": vid_url}]


def main() -> None:
    playlist_url = os.environ.get("PLAYLIST_URL", "").strip()
    lang_pref_raw = os.environ.get("LANG_PREF", "en,my").strip()
    output_fmt_raw = os.environ.get("OUTPUT_FORMAT", "Combined (.md)").strip().lower()
    include_ts = parse_bool(os.environ.get("INCLUDE_TIMESTAMPS", "false"), False)
    allow_auto = parse_bool(os.environ.get("ALLOW_AUTO_SUBS", "true"), True)
    max_videos = parse_int(os.environ.get("MAX_VIDEOS", "All"), 0)
    delay_sec = max(0, min(15, parse_int(os.environ.get("DELAY_SEC", "2"), 2)))
    subfolder_custom = os.environ.get("SUBFOLDER_NAME", "").strip()

    if not playlist_url:
        print("[ERR] 1. YouTube Playlist (သို့) Video Link ထည့်ပေးပါ။", flush=True)
        emit_result("Missing URL", "Please enter a YouTube playlist or video link.")
        sys.exit(1)

    want_md = ("combined" in output_fmt_raw) or ("both" in output_fmt_raw)
    want_txt = ("individual" in output_fmt_raw) or ("both" in output_fmt_raw)
    want_srt = "srt" in output_fmt_raw
    if not (want_md or want_txt or want_srt):
        want_md = True

    preferred_langs = parse_lang_preferences(lang_pref_raw)

    emit_progress(5, "YouTube Playlist စာရင်း ဖတ်နေပါတယ်...", "SCAN")
    print(f"[CFG] Lang={lang_pref_raw} | Format={output_fmt_raw} | AutoSubs={allow_auto} | Delay={delay_sec}s", flush=True)

    try:
        pl_title, entries = fetch_playlist_entries(playlist_url)
    except Exception as exc:
        print(f"[ERR] {exc}", flush=True)
        emit_result("Fetch Failed", str(exc))
        sys.exit(1)

    if not entries:
        print("[ERR] Playlist ထဲတွင် ဗီဒီယို မတွေ့ပါ (Private Playlist ဖြစ်နေနိုင်သည်)။", flush=True)
        emit_result("Empty Playlist", "No accessible videos found in this link.")
        sys.exit(1)

    if max_videos > 0 and len(entries) > max_videos:
        entries = entries[:max_videos]

    total = len(entries)
    base_dir = get_base_output_dir()
    folder_name = sanitize_filename(subfolder_custom or pl_title, "yt_playlist_transcripts")
    target_dir = os.path.join(base_dir, folder_name) if (want_txt or want_srt) else base_dir
    os.makedirs(target_dir, exist_ok=True)

    print(f"[PLAYLIST] {pl_title} ({total} video(s)) -> {target_dir}", flush=True)

    ydl_opts = {
        "skip_download": True,
        "writesubtitles": False,
        "writeautomaticsub": False,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "socket_timeout": 25,
    }

    ok_count = 0
    no_sub_count = 0
    err_count = 0
    total_words = 0
    md_sections: List[str] = []
    toc_lines: List[str] = []
    saved_individual_count = 0

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        for idx, entry in enumerate(entries, 1):
            vid_url = entry["url"]
            fallback_title = entry["title"]
            pct = 10 + int(((idx - 1) / max(1, total)) * 84)
            emit_progress(pct, f"({idx}/{total}) {fallback_title[:28]}", f"OK:{ok_count}")

            try:
                info = ydl.extract_info(vid_url, download=False)
                if not info:
                    err_count += 1
                    print(f"[SKIP] ({idx}/{total}) {fallback_title} — Video unavailable/private.", flush=True)
                    continue

                title = info.get("title") or fallback_title
                vid_id = info.get("id") or entry["id"] or f"v{idx}"
                duration = int(info.get("duration") or 0)
                channel = info.get("channel") or info.get("uploader") or ""

                track = pick_best_subtitle_track(info, preferred_langs, allow_auto)
                if not track:
                    no_sub_count += 1
                    print(f"[SKIP] ({idx}/{total}) {title[:45]} — Transcript/Subtitle မပါဝင်ပါ။", flush=True)
                    continue

                lang_code, src_type, ext, sub_url = track
                raw_payload = download_subtitle_payload(sub_url)
                cues = parse_subtitles_to_cues(raw_payload, ext)
                if not cues:
                    no_sub_count += 1
                    print(f"[SKIP] ({idx}/{total}) {title[:45]} — Subtitle စာသား ဗလာဖြစ်နေပါသည်။", flush=True)
                    continue

                plain_text = render_plain_text(cues, include_ts)
                word_cnt = len(plain_text.split())
                total_words += word_cnt
                ok_count += 1

                safe_vid_name = f"{idx:03d}_{sanitize_filename(title, vid_id)}"

                if want_txt:
                    txt_path = os.path.join(target_dir, f"{safe_vid_name}.txt")
                    with open(txt_path, "w", encoding="utf-8") as f:
                        f.write(f"Title    : {title}\n")
                        f.write(f"Channel  : {channel}\n")
                        f.write(f"URL      : {vid_url}\n")
                        f.write(f"Duration : {format_mmss(duration)} | Lang: {lang_code} ({src_type})\n")
                        f.write("=" * 60 + "\n\n")
                        f.write(plain_text + "\n")
                    saved_individual_count += 1

                if want_srt:
                    srt_path = os.path.join(target_dir, f"{safe_vid_name}.srt")
                    with open(srt_path, "w", encoding="utf-8") as f:
                        f.write(render_srt(cues))
                    saved_individual_count += 1

                if want_md:
                    toc_lines.append(f"{idx}. **{title}** (`{format_mmss(duration)}` · `{lang_code}/{src_type}` · {word_cnt:,} words)")
                    md_sections.append(
                        f"## {idx}. {title}\n\n"
                        f"- **URL:** {vid_url}\n"
                        f"- **Channel:** {channel or '-'} | **Duration:** {format_mmss(duration)} | **Caption:** `{lang_code}` ({src_type})\n\n"
                        f"{plain_text}\n\n---\n"
                    )

                print(f"[OK] ({idx}/{total}) {title[:46]} [{lang_code}/{src_type}, {word_cnt:,} words]", flush=True)

            except Exception as exc:
                err_count += 1
                print(f"[WARN] ({idx}/{total}) {fallback_title[:40]}: {exc}", flush=True)

            emit_metric({
                "done": f"{idx}/{total}",
                "saved": ok_count,
                "no_sub": no_sub_count,
                "words": f"{total_words:,}",
            })

            # Gentle pacing between videos to avoid YouTube HTTP 429 rate-limits
            if idx < total and delay_sec > 0:
                time.sleep(delay_sec + random.uniform(0.1, 0.6))

    # Write combined master Markdown file if requested
    combined_path = ""
    if want_md and md_sections:
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        md_name = f"{sanitize_filename(subfolder_custom or pl_title, 'playlist')}_transcripts_{stamp}.md"
        combined_path = os.path.join(base_dir, md_name)
        with open(combined_path, "w", encoding="utf-8") as mf:
            mf.write(f"# {pl_title} — Full Transcripts\n\n")
            mf.write(f"- **Source:** {playlist_url}\n")
            mf.write(f"- **Extracted:** {ok_count}/{total} videos ({total_words:,} words total)\n")
            mf.write(f"- **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n")
            mf.write("## Table of Contents\n\n")
            mf.write("\n".join(toc_lines) + "\n\n---\n\n")
            mf.write("\n".join(md_sections))
        print(f"[SAVE] Master Markdown -> {combined_path}", flush=True)

    if ok_count == 0:
        emit_progress(100, "No transcripts found", "DONE")
        emit_result(
            "NO TRANSCRIPTS FOUND",
            f"Scanned {total} video(s) | No Subtitles: {no_sub_count} | Errors: {err_count}\n"
            "(VPN ဖွင့်ပြီး စစ်ကြည့်ပါ သို့မဟုတ် SYSTEM ➔ yt-dlp Update လုပ်ပြီး ပြန်စမ်းပါ)",
        )
        sys.exit(1 if err_count > 0 else 0)

    emit_progress(100, f"Done! {ok_count}/{total} transcripts", f"{total_words:,} words")

    out_lines = [
        f"Playlist : {pl_title}",
        f"Success  : {ok_count}/{total} videos (No sub: {no_sub_count}, Err: {err_count})",
        f"Words    : {total_words:,} words",
    ]
    if combined_path:
        out_lines.append(f"Master MD: {os.path.basename(combined_path)}")
    if saved_individual_count > 0:
        out_lines.append(f"Files Dir: /Download/Rahu/{folder_name}/ ({saved_individual_count} files)")

    emit_result("TRANSCRIPTS EXTRACTED", "\n".join(out_lines))
    print(f"[DONE] Extracted {ok_count}/{total} transcripts ({total_words:,} words).", flush=True)


if __name__ == "__main__":
    main()
