"""Download call recordings from links (e.g. a dialer's S3 recording URL) so they can be reviewed like uploads."""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from urllib.parse import unquote, urlparse

import httpx

MAX_MB = 200
AUDIO_EXT = {"wav", "mp3", "m4a", "aac", "amr", "ogg", "opus", "flac", "3gp", "mp4", "webm"}


def links_in(text: str) -> list[str]:
    """Every http(s) link in pasted text (one per line, or mixed with other text), in order, without repeats."""
    found = re.findall(r"https?://[^\s,;\"'<>]+", text or "")
    return list(dict.fromkeys(u.rstrip(").]") for u in found))


def name_from_url(url: str) -> str:
    name = unquote(PurePosixPath(urlparse(url).path).name) or "recording"
    return name if "." in name else name + ".mp3"


def download(url: str) -> tuple[bytes, str]:
    """(audio bytes, file name). Raises RuntimeError with a plain reason when the link can't be used."""
    if urlparse(url).scheme not in ("http", "https"):
        raise RuntimeError("Only http:// or https:// links can be downloaded.")
    name = name_from_url(url)
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30, read=120)) as r:
            if r.status_code in (401, 403):
                raise RuntimeError("The link refused access (it may have expired or be private). Get a fresh link "
                                   "from the dialer, or download the recording and upload the file instead.")
            if r.status_code == 404:
                raise RuntimeError("No recording at this link (404 not found).")
            if r.status_code >= 400:
                raise RuntimeError(f"The link returned an error ({r.status_code}).")
            ctype = r.headers.get("content-type", "").lower()
            if "text/html" in ctype:
                raise RuntimeError("The link opens a web page, not an audio file. Use the direct recording link.")
            cd = r.headers.get("content-disposition", "")
            m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', cd)
            if m:
                name = unquote(m.group(1)).strip()
            chunks, size = [], 0
            for chunk in r.iter_bytes():
                size += len(chunk)
                if size > MAX_MB * 1024 * 1024:
                    raise RuntimeError(f"The recording is larger than {MAX_MB} MB.")
                chunks.append(chunk)
    except httpx.HTTPError as e:
        raise RuntimeError(f"Couldn't download the recording ({type(e).__name__}). Check the link and your internet.") from e
    data = b"".join(chunks)
    if len(data) < 1000:
        raise RuntimeError("The link returned an empty or tiny file, not a recording.")
    return data, name


# Column names people use in a sheet of links -> our fields
SHEET_COLUMNS = {
    "url": ("url", "link", "recording", "recording url", "recording link", "call recording", "file", "audio"),
    "executive": ("executive", "agent", "agent name", "caller", "employee", "user", "executive name"),
    "mobile": ("mobile", "phone", "customer mobile", "customer number", "number", "contact", "mobile number"),
    "date": ("date", "call date", "call time", "start time", "time", "created"),
    "campaign": ("campaign", "list", "process", "disposition", "queue"),
    "call_type": ("call type", "type"),
    "pitch_version": ("pitch version", "pitch", "script"),
}


def read_sheet(frame) -> list[dict]:
    """Rows of a CSV/Excel sheet with a link column -> [{url, executive, mobile, date, campaign, ...}]."""
    import pandas as pd
    cols = {str(c).strip().lower(): c for c in frame.columns}
    pick = {}
    for field, names in SHEET_COLUMNS.items():
        for n in names:
            if n in cols:
                pick[field] = cols[n]
                break
    if "url" not in pick:          # no obvious header: use the first column that holds links
        for c in frame.columns:
            if frame[c].astype(str).str.contains(r"^https?://", regex=True).any():
                pick["url"] = c
                break
    if "url" not in pick:
        return []
    rows = []
    for _, r in frame.iterrows():
        link = links_in(str(r[pick["url"]]))
        if not link:
            continue
        row = {"url": link[0]}
        for field, c in pick.items():
            if field != "url":
                v = r[c]
                if isinstance(v, float) and v == v and v.is_integer():
                    v = int(v)          # Excel turns phone numbers into 9812345678.0
                row[field] = "" if v is None or (isinstance(v, float) and v != v) else v
        if row.get("date") not in ("", None):
            d = pd.to_datetime(row["date"], errors="coerce", dayfirst=True)
            row["date"] = d.date() if not pd.isna(d) else ""
        rows.append(row)
    return rows
