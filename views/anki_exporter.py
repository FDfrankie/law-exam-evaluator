# -*- coding: utf-8 -*-
"""
views/anki_exporter.py
======================
純 Python 標準庫（sqlite3 + zipfile + json）實作之標準 Anki 2.1 (.apkg) 閃卡匯出引擎。
零額外套件依賴，產出之 .apkg 可直接匯入 Anki Desktop / AnkiDroid / AnkiMobile。
"""

import hashlib
import html
import io
import json
import re
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List


def _stable_id(seed: str, mod: int = 10**12) -> int:
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]
    return (int(digest, 16) % mod) + 10**11


def _nl2br_safe(text: Any) -> str:
    return html.escape(str(text or "").strip(), quote=True).replace("\n", "<br>")


def build_anki_apkg(
    cards: List[Dict[str, Any]],
    deck_name: str = "司律考前爭點與錯題閃卡",
) -> bytes:
    """
    將閃卡清單打包為標準 Anki .apkg (collection.anki2 + media) 二進位內容。

    每筆 card 支援欄位：
      - front (str): 卡片正面（題幹／法條／爭點標題）
      - back (str): 卡片背面（解析／法條全文／實務見解）
      - tags (List[str] | str, optional): 標籤（如科目、分類）
    """
    now_sec = int(time.time())
    now_ms = int(time.time() * 1000)
    deck_id = _stable_id(f"deck::{deck_name}")
    model_id = _stable_id("model::LawExamData_Basic_v1")

    model_def = {
        str(model_id): {
            "id": model_id,
            "name": "LawExamData 司律法學閃卡",
            "type": 0,
            "mod": now_sec,
            "usn": -1,
            "sortf": 0,
            "did": deck_id,
            "tmpls": [
                {
                    "name": "Card 1",
                    "ord": 0,
                    "qfmt": "<div class='front'>{{Front}}</div>",
                    "afmt": "{{FrontSide}}<hr id=answer><div class='back'>{{Back}}</div>",
                    "bqfmt": "",
                    "bafmt": "",
                    "did": None,
                    "bfont": "",
                    "bsize": 0,
                }
            ],
            "flds": [
                {"name": "Front", "ord": 0, "sticky": False, "rtl": False, "font": "Arial", "size": 18, "media": []},
                {"name": "Back", "ord": 1, "sticky": False, "rtl": False, "font": "Arial", "size": 16, "media": []},
            ],
            "css": (
                ".card { font-family: 'Microsoft JhengHei', 'Noto Sans TC', sans-serif; "
                "font-size: 16px; line-height: 1.65; text-align: left; color: #1e293b; background: #ffffff; padding: 16px; }"
                ".front { font-weight: 700; font-size: 18px; color: #0f172a; }"
                ".back { margin-top: 10px; color: #334155; }"
            ),
            "latexPre": "",
            "latexPost": "",
            "latexsvg": False,
            "req": [[0, "all", [0]]],
        }
    }

    decks_def = {
        "1": {
            "id": 1,
            "name": "Default",
            "mod": now_sec,
            "usn": -1,
            "lrnToday": [0, 0],
            "revToday": [0, 0],
            "newToday": [0, 0],
            "timeToday": [0, 0],
            "collapsed": False,
            "desc": "",
            "dyn": 0,
            "conf": 1,
            "extendNew": 10,
            "extendRev": 50,
        },
        str(deck_id): {
            "id": deck_id,
            "name": deck_name,
            "mod": now_sec,
            "usn": -1,
            "lrnToday": [0, 0],
            "revToday": [0, 0],
            "newToday": [0, 0],
            "timeToday": [0, 0],
            "collapsed": False,
            "desc": "由 LawExamData 司律 AI 平台匯出",
            "dyn": 0,
            "conf": 1,
            "extendNew": 10,
            "extendRev": 50,
        },
    }

    dconf_def = {
        "1": {
            "id": 1,
            "name": "Default",
            "mod": 0,
            "usn": 0,
            "maxTaken": 60,
            "autoplay": True,
            "timer": 0,
            "replayq": True,
            "new": {"bury": False, "delays": [1, 10], "initialFactor": 2500, "ints": [1, 4, 7], "order": 1, "perDay": 20},
            "rev": {"bury": False, "ease4": 1.3, "fuzz": 0.05, "ivlFct": 1, "maxIvl": 36500, "perDay": 200},
            "lapse": {"delays": [10], "leechAction": 0, "leechFails": 8, "minInt": 1, "mult": 0},
        }
    }

    conf_def = {
        "activeDecks": [deck_id],
        "curDeck": deck_id,
        "newSpread": 0,
        "collapseTime": 1200,
        "timeLim": 0,
        "estTimes": True,
        "dueCounts": True,
        "curModel": str(model_id),
        "nextPos": 1,
        "sortType": "noteFld",
        "sortBackwards": False,
        "addToCur": True,
    }

    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "collection.anki2"
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        try:
            conn.executescript(
                """
                CREATE TABLE col (
                    id integer primary key, crt integer not null, mod integer not null,
                    scm integer not null, ver integer not null, dty integer not null,
                    usn integer not null, ls integer not null, conf text not null,
                    models text not null, decks text not null, dconf text not null, tags text not null
                );
                CREATE TABLE notes (
                    id integer primary key, guid text not null, mid integer not null,
                    mod integer not null, usn integer not null, tags text not null,
                    flds text not null, sfld text not null, csum integer not null,
                    flags integer not null, data text not null
                );
                CREATE TABLE cards (
                    id integer primary key, nid integer not null, did integer not null,
                    ord integer not null, mod integer not null, usn integer not null,
                    type integer not null, queue integer not null, due integer not null,
                    ivl integer not null, factor integer not null, reps integer not null,
                    lapses integer not null, left integer not null, odue integer not null,
                    odid integer not null, flags integer not null, data text not null
                );
                CREATE TABLE revlog (
                    id integer primary key, cid integer not null, usn integer not null,
                    ease integer not null, ivl integer not null, lastIvl integer not null,
                    factor integer not null, time integer not null, type integer not null
                );
                CREATE TABLE graves (usn integer not null, oid integer not null, type integer not null);
                CREATE INDEX ix_notes_usn ON notes (usn);
                CREATE INDEX ix_cards_usn ON cards (usn);
                CREATE INDEX ix_revlog_usn ON revlog (usn);
                CREATE INDEX ix_cards_nid ON cards (nid);
                CREATE INDEX ix_cards_sched ON cards (did, queue, due);
                CREATE INDEX ix_revlog_cid ON revlog (cid);
                CREATE INDEX ix_notes_csum ON notes (csum);
                """
            )
            conn.execute(
                "INSERT INTO col VALUES (1, ?, ?, ?, 11, 0, 0, 0, ?, ?, ?, ?, '{}')",
                (
                    now_sec,
                    now_sec,
                    now_ms,
                    json.dumps(conf_def, ensure_ascii=False),
                    json.dumps(model_def, ensure_ascii=False),
                    json.dumps(decks_def, ensure_ascii=False),
                    json.dumps(dconf_def, ensure_ascii=False),
                ),
            )

            for idx, item in enumerate(cards or [], 1):
                if not isinstance(item, dict):
                    continue
                front_raw = str(item.get("front") or "").strip()
                back_raw = str(item.get("back") or "").strip()
                if not front_raw and not back_raw:
                    continue
                front_html = _nl2br_safe(front_raw)
                back_html = _nl2br_safe(back_raw)
                flds = f"{front_html}\x1f{back_html}"
                sfld = front_raw[:120]
                csum = int(hashlib.sha1(sfld.encode("utf-8")).hexdigest()[:8], 16)
                guid = hashlib.sha1(f"{deck_name}::{front_raw}::{idx}".encode("utf-8")).hexdigest()[:10]
                nid = now_ms + idx * 10
                cid = nid + 1

                raw_tags = item.get("tags", [])
                if isinstance(raw_tags, str):
                    tag_tokens = [re.sub(r"\s+", "_", t.strip()) for t in raw_tags.split(",") if t.strip()]
                elif isinstance(raw_tags, list):
                    tag_tokens = [re.sub(r"\s+", "_", str(t).strip()) for t in raw_tags if str(t).strip()]
                else:
                    tag_tokens = []
                tags_str = f" {' '.join(tag_tokens)} " if tag_tokens else ""

                conn.execute(
                    "INSERT INTO notes VALUES (?, ?, ?, ?, -1, ?, ?, ?, ?, 0, '')",
                    (nid, guid, model_id, now_sec, tags_str, flds, sfld, csum),
                )
                conn.execute(
                    "INSERT INTO cards VALUES (?, ?, ?, 0, ?, -1, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, '')",
                    (cid, nid, deck_id, now_sec, idx),
                )

            conn.commit()
        finally:
            conn.close()

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_path, arcname="collection.anki2")
            zf.writestr("media", "{}")
        return buf.getvalue()
