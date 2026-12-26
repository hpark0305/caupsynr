"""Read-only source coverage check. Never replay a withdrawn or edited record."""
import hashlib
import io
import logging
import re
import time
from collections import Counter
from datetime import datetime, time as clock

import openpyxl

import drive_sync

# Digests of the approved file sets, never participant identifiers or Drive links.
# Fail closed on changes to the sharing scope, including new participant files.
APPROVED = {
    "wardy": "9c93714d7f8829903b09b57ec0fb673413dc22967198a9fe06aeafdef49375f8",
    "mindmate": "59954594679fb0cc253b2d830a3ca05e5456443780a7c772ad29aaa2d5981355",
}
LOG = logging.getLogger("gunicorn.error")


def _sources(http):
    groups = {name: [] for name in APPROVED}
    params = dict(q="trashed=false and mimeType='application/vnd.google-apps.spreadsheet'",
                  fields="nextPageToken,files(id,name)", pageSize=1000)
    while True:
        response = http.get("https://www.googleapis.com/drive/v3/files", params=params, timeout=30)
        response.raise_for_status()
        page = response.json()
        for item in page["files"]:
            if item["name"] == "Wardy_데이터_통합":
                groups["wardy"].append(item["id"])
            elif re.fullmatch(r".*_.*_[0-9a-fA-F-]{32,36}", item["name"]):
                groups["mindmate"].append(item["id"])
        if not page.get("nextPageToken"):
            return groups
        params["pageToken"] = page["nextPageToken"]


def _text(value):
    if value is None:
        return ""
    if isinstance(value, clock):
        return value.strftime("%H:%M:%S")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _ward_key(name, stamp, state, level):
    return (_text(name), _text(stamp).replace("T", " "), _text(state).lower(), _text(level))


def _read(book, group, keys, portal):
    if group == "wardy":
        for row in book["데이터"].iter_rows(min_row=2, max_col=4, values_only=True):
            if any(v is not None for v in row):
                keys["wardy"][_ward_key(*row)] += 1
        return
    if not {"상시데이터", "일일데이터"}.intersection(book.sheetnames):
        raise ValueError("Missing Mind Mate sheet")
    for name, kind, width in [("상시데이터", "music", 3), ("일일데이터", "daily", 2)]:
        if name not in book.sheetnames:
            continue
        sheet = book[name]
        if _text(sheet.cell(3, 2).value) != "날짜":
            raise ValueError("Unexpected header")
        for row in sheet.iter_rows(min_row=4, max_col=width, values_only=True):
            if not any(v is not None for v in row):
                continue
            person = portal._participant_key(_text(row[0]))
            day = row[1].strftime("%y%m%d") if isinstance(row[1], datetime) else _text(row[1])
            keys[kind][portal._deterministic_id(kind, person, day, *map(_text, row[2:]))] += 1


def compare(group, ids, http, portal):
    digest = hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()
    if digest != APPROVED[group]:
        raise ValueError("Source inventory changed")
    keys = {kind: Counter() for kind in (["wardy"] if group == "wardy" else ["daily", "music"])}
    tabs = Counter()
    for file_id in ids:
        response = http.get(f"https://www.googleapis.com/drive/v3/files/{file_id}/export",
                            params={"mimeType": drive_sync._EXPORT["application/vnd.google-apps.spreadsheet"][0]},
                            timeout=45)
        response.raise_for_status()
        book = openpyxl.load_workbook(io.BytesIO(response.content), read_only=True, data_only=True)
        try:
            _read(book, group, keys, portal)
            tabs.update(book.sheetnames)
        finally:
            book.close()
    if group == "mindmate" and len(ids) == 33 and (tabs["상시데이터"], tabs["일일데이터"]) != (30, 30):
        raise ValueError("Source tab inventory changed")
    results = {}
    for kind, expected in keys.items():
        if not expected:
            raise ValueError("Empty source")
        if kind == "wardy":
            rows = portal._sb_get_paged("wardy_events", "?select=user_name,event_time,state,game_level")
            actual = Counter(_ward_key(r["user_name"], r["event_time"], r["state"], r["game_level"])
                             for r in rows)
            results[kind] = sum((expected - actual).values())
        else:
            table = "mindmate_music_log" if kind == "music" else "mindmate_daily_survey"
            actual = {r["id"] for r in portal._sb_get_paged(table, "?select=id")}
            results[kind] = len(expected.keys() - actual)
    return results


def check():
    import app as portal
    from google.auth.transport.requests import AuthorizedSession
    with AuthorizedSession(drive_sync._credentials()) as http:
        sources = _sources(http)
        for group, ids in sources.items():
            try:
                for kind, count in compare(group, ids, http, portal).items():
                    # Exact matches only. Legacy numeric nicknames can lose leading zeros.
                    LOG.log(logging.WARNING if count else logging.INFO,
                            "Relay audit %s unmatched=%d", kind, count)
            except Exception as exc:
                LOG.error("Relay audit %s incomplete (%s)", group, type(exc).__name__)


def monitor():
    """One active reader per instance. A standby worker can take over on restart."""
    import fcntl
    time.sleep(60)
    with open("/tmp/caupsynr-relay.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        while True:
            try:
                check()
            except Exception as exc:
                LOG.error("Relay audit unavailable (%s)", type(exc).__name__)
            time.sleep(6 * 3600)
