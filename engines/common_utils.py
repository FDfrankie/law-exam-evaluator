# -*- coding: utf-8 -*-
"""
engines/common_utils.py
=======================
LawExamData P50 共用工具模組（Phase 5 Consolidation Source of Truth）。

零外部相依（純 Python 標準函式庫；絕不修改執行中之環境變數、絕不記錄或外洩 API 金鑰）。
統一提供以下 7 大核心輔助函式之超集相容介面：
1. `now_iso() -> str`
2. `atomic_write_json(path, obj, *, indent=2, ensure_ascii=False, retries=3) -> Path`
3. `atomic_write_jsonl(path, rows, *, ensure_ascii=False, retries=3) -> Path`
4. `load_jsonl(path, *, skip_bad=True) -> list[dict]`
5. `detect_available_backend(env_paths=None, timeout=1.0, *, probe_local=True) -> dict`
6. `is_procedural_dismissal(case_no="", text="", holding="") -> bool`
7. `normalize_subject(raw, default="綜合", *, topic="", statutes=None) -> str`
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import shutil
import socket
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

logger = logging.getLogger(__name__)

PathLike = Union[str, Path]

# ==============================================================================
# 常數：程序不受理判定與台灣司律考科正規化對照表
# ==============================================================================
_PROC_DISMISS_CASE_RE = re.compile(r"(?:憲裁字?|憲暫裁字?|審裁字?)")
_PROC_DISMISS_HEAD_RE = re.compile(
    r"(?:本件(?:聲請|關於.{0,40})?不受理|聲請不受理|均不受理|程序不合|應不受理"
    r"|暫時處分之聲請駁回|顯無理由|逾期聲請|不合法.{0,12}駁回)"
)
_PROC_DISMISS_TEXT_START_RE = re.compile(
    r"^(?:主文[:：]?)?(?:本件(?:聲請)?不受理|聲請不受理|均不受理|程序不合|應不受理"
    r"|暫時處分之聲請駁回|顯無理由|逾期聲請)"
)
_PROC_EXACT_DISMISSALS = frozenset(
    {"本件不受理。", "本件不受理", "聲請不受理。", "聲請不受理", "均不受理。", "均不受理"}
)
_PROC_SUBSTANTIVE_EXCEPTIONS = (
    "暫時處分准予",
    "准予暫時處分",
    "暫時處分之聲請准予",
    "應暫時停止適用",
    "急迫必要性之法理",
)

_GRAND_CHAMBER_ALIAS_SET = frozenset({"大法庭與決議", "大法庭裁定專題", "裁判先例與決議"})

CANONICAL_SUBJECTS: Tuple[str, ...] = (
    "民法",
    "民事訴訟法",
    "刑法",
    "刑事訴訟法",
    "憲法",
    "行政法",
    "商事法",
    "智慧財產法",
    "家事與強制執行",
    "勞動法",
    "國際私法",
    "國際公法",
    "大法庭與決議",
)

SUBJECT_NORM_MAP: Dict[str, str] = {
    # 民法
    "民法": "民法",
    "民總": "民法",
    "民法總則": "民法",
    "債總": "民法",
    "債各": "民法",
    "民法債編": "民法",
    "物權": "民法",
    "民法物權": "民法",
    "身分法": "民法",
    "親屬": "民法",
    "繼承": "民法",
    "民法親屬繼承": "民法",
    "民事特別法": "民法",
    "消費者保護法": "民法",
    "消保法": "民法",
    # 民事訴訟法
    "民事訴訟法": "民事訴訟法",
    "民訴": "民事訴訟法",
    "民訴法": "民事訴訟法",
    "消費者債務清理條例": "民事訴訟法",
    "非訟事件法": "民事訴訟法",
    # 刑法
    "刑法": "刑法",
    "中華民國刑法": "刑法",
    "刑總": "刑法",
    "刑法總則": "刑法",
    "刑分": "刑法",
    "刑法分則": "刑法",
    # 刑事訴訟法
    "刑事訴訟法": "刑事訴訟法",
    "刑訴": "刑事訴訟法",
    "刑訴法": "刑事訴訟法",
    "國民法官法": "刑事訴訟法",
    # 憲法
    "憲法": "憲法",
    "中華民國憲法": "憲法",
    "憲法增修條文": "憲法",
    "中華民國憲法增修條文": "憲法",
    "憲法訴訟法": "憲法",
    "憲法與公法": "憲法",
    "公法": "憲法",
    # 行政法
    "行政法": "行政法",
    "稅法": "行政法",
    "行政程序法": "行政法",
    "行政訴訟法": "行政法",
    "行訴": "行政法",
    "訴願法": "行政法",
    "行政罰法": "行政法",
    "國家賠償法": "行政法",
    "行政執行法": "行政法",
    # 商事法
    "商事法": "商事法",
    "商法": "商事法",
    "公司法": "商事法",
    "公司法與證交法": "商事法",
    "證券交易法": "商事法",
    "證交法": "商事法",
    "保險法": "商事法",
    "票據法": "商事法",
    "海商法": "商事法",
    "金融消費者保護法": "商事法",
    "銀行法": "商事法",
    "企業併購法": "商事法",
    "期貨交易法": "商事法",
    "信託法": "商事法",
    # 智慧財產法
    "智慧財產法": "智慧財產法",
    "智慧財產與經濟法": "智慧財產法",
    "智慧財產權法與營業秘密": "智慧財產法",
    "智財法與營業秘密": "智慧財產法",
    "智財法": "智慧財產法",
    "智慧財產案件審理法": "智慧財產法",
    "商標法": "智慧財產法",
    "專利法": "智慧財產法",
    "著作權法": "智慧財產法",
    "營業秘密法": "智慧財產法",
    "公平交易法": "智慧財產法",
    "公平法": "智慧財產法",
    # 家事與強制執行
    "家事與強制執行": "家事與強制執行",
    "家事事件法": "家事與強制執行",
    "家事法": "家事與強制執行",
    "強制執行法": "家事與強制執行",
    "強執": "家事與強制執行",
    # 勞動法
    "勞動法": "勞動法",
    "勞動社會法": "勞動法",
    "勞動與社會法": "勞動法",
    "勞動法與社會法": "勞動法",
    "勞動基準法": "勞動法",
    "勞基法": "勞動法",
    "勞資爭議處理法": "勞動法",
    "性別平等工作法": "勞動法",
    "職業安全衛生法": "勞動法",
    "勞動事件法": "勞動法",
    "工會法": "勞動法",
    "勞工職業災害保險及保護法": "勞動法",
    # 國際法
    "國際私法": "國際私法",
    "涉外民事法律適用法": "國際私法",
    "國際公法": "國際公法",
    "國際法": "國際公法",
    # 大法庭與決議（由 topic/statutes 優先細分）
    "大法庭與決議": "大法庭與決議",
    "大法庭裁定專題": "大法庭與決議",
    "裁判先例與決議": "大法庭與決議",
}

# 長鍵優先，避免如 "民事訴訟法..." 誤中 "民法"
_SUBJECT_NORM_KEYS_BY_LEN: Tuple[str, ...] = tuple(
    sorted(SUBJECT_NORM_MAP.keys(), key=len, reverse=True)
)

LAW_TO_SUBJECT: Dict[str, str] = {
    "民法": "民法",
    "民法總則施行法": "民法",
    "民法債編施行法": "民法",
    "民法物權編施行法": "民法",
    "民法親屬編施行法": "民法",
    "民法繼承編施行法": "民法",
    "消費者保護法": "民法",
    "土地法": "民法",
    "民事訴訟法": "民事訴訟法",
    "民事訴訟法施行法": "民事訴訟法",
    "消費者債務清理條例": "民事訴訟法",
    "非訟事件法": "民事訴訟法",
    "中華民國刑法": "刑法",
    "刑法": "刑法",
    "中華民國刑法施行法": "刑法",
    "毒品危害防制條例": "刑法",
    "洗錢防制法": "刑法",
    "貪污治罪條例": "刑法",
    "槍砲彈藥刀械管制條例": "刑法",
    "刑事訴訟法": "刑事訴訟法",
    "刑事訴訟法施行法": "刑事訴訟法",
    "國民法官法": "刑事訴訟法",
    "通訊保障及監察法": "刑事訴訟法",
    "法院組織法": "刑事訴訟法",
    "中華民國憲法": "憲法",
    "憲法": "憲法",
    "中華民國憲法增修條文": "憲法",
    "憲法訴訟法": "憲法",
    "行政程序法": "行政法",
    "行政訴訟法": "行政法",
    "訴願法": "行政法",
    "行政罰法": "行政法",
    "國家賠償法": "行政法",
    "行政執行法": "行政法",
    "中央法規標準法": "行政法",
    "地方制度法": "行政法",
    "政府採購法": "行政法",
    "稅捐稽徵法": "行政法",
    "所得稅法": "行政法",
    "土地稅法": "行政法",
    "公務人員保障法": "行政法",
    "公務員懲戒法": "行政法",
    "道路交通管理處罰條例": "行政法",
    "個人資料保護法": "行政法",
    "都市計畫法": "行政法",
    "建築法": "行政法",
    "社會秩序維護法": "行政法",
    "公司法": "商事法",
    "證券交易法": "商事法",
    "保險法": "商事法",
    "票據法": "商事法",
    "海商法": "商事法",
    "銀行法": "商事法",
    "企業併購法": "商事法",
    "期貨交易法": "商事法",
    "信託法": "商事法",
    "金融消費者保護法": "商事法",
    "商標法": "智慧財產法",
    "專利法": "智慧財產法",
    "著作權法": "智慧財產法",
    "營業秘密法": "智慧財產法",
    "公平交易法": "智慧財產法",
    "智慧財產案件審理法": "智慧財產法",
    "家事事件法": "家事與強制執行",
    "強制執行法": "家事與強制執行",
    "勞動基準法": "勞動法",
    "勞資爭議處理法": "勞動法",
    "性別平等工作法": "勞動法",
    "職業安全衛生法": "勞動法",
    "勞動事件法": "勞動法",
    "工會法": "勞動法",
    "勞工職業災害保險及保護法": "勞動法",
    "涉外民事法律適用法": "國際私法",
}

_FW_ALNUM_TRANS = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
    "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ－",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-",
)

# CJK Radicals Supplement (U+2E80..U+2EFF) 無 NFKC 相容分解之常用正體部首
_CJK_RADICAL_EXTRA_TRANS = str.maketrans({
    "\u2e9f": "母",  # CJK RADICAL MOTHER
    "\u2ea0": "民",  # CJK RADICAL CIVILIAN
    "\u2ec4": "西",  # CJK RADICAL WEST TWO
    "\u2ed1": "長",  # CJK RADICAL LONG ONE
    "\u2ed8": "青",  # CJK RADICAL BLUE
    "\u2edd": "食",  # CJK RADICAL EAT ONE
    "\u2ee1": "首",  # CJK RADICAL HEAD
    "\u2ee9": "黃",  # CJK RADICAL SIMPLIFIED YELLOW
    "\u2ef1": "龜",  # CJK RADICAL TURTLE
})

_CLOUD_API_SPECS: Tuple[Tuple[str, Tuple[str, ...], str, str, str, str], ...] = (
    # (provider, key_env_names, model_env, default_model, endpoint_env, default_endpoint)
    ("gemini", ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "GEMINI_MODEL", "gemini-2.5-flash", "", ""),
    (
        "openai",
        ("OPENAI_API_KEY",),
        "OPENAI_MODEL",
        "gpt-4o-mini",
        "OPENAI_BASE_URL",
        "https://api.openai.com/v1",
    ),
    (
        "anthropic",
        ("ANTHROPIC_API_KEY",),
        "ANTHROPIC_MODEL",
        "claude-3-5-sonnet-latest",
        "ANTHROPIC_BASE_URL",
        "https://api.anthropic.com/v1/messages",
    ),
)

_LOCAL_ENDPOINT_SPECS: Tuple[Tuple[str, Tuple[str, ...], str, str, str, str], ...] = (
    # (provider, endpoint_envs, default_endpoint, model_env, default_model, probe_kind)
    ("ollama", ("OLLAMA_HOST",), "http://127.0.0.1:11434", "OLLAMA_MODEL", "qwen2.5:14b", "ollama"),
    (
        "lmstudio",
        ("LMSTUDIO_URL", "LM_STUDIO_URL"),
        "http://127.0.0.1:1234/v1",
        "LMSTUDIO_MODEL",
        "local-model",
        "openai",
    ),
    (
        "vllm",
        ("VLLM_URL", "VLLM_BASE_URL"),
        "http://127.0.0.1:8000/v1",
        "VLLM_MODEL",
        "default",
        "openai",
    ),
)


# ==============================================================================
# 1. 時間戳
# ==============================================================================
def now_iso() -> str:
    """回傳 UTC ISO-8601 時間戳（秒精度，例如 `2026-01-01T00:00:00+00:00`）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ==============================================================================
# 2-4. DriveFS 安全原子寫入與容錯 JSONL 讀取
# ==============================================================================
def _safe_unlink(path: Optional[Path]) -> None:
    if path is None:
        return
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _replace_with_retry(src_tmp: Path, target: Path, *, retries: int = 3) -> None:
    """
    對 `os.replace(src_tmp, target)` 執行指數退避重試，以容忍 Google DriveFS / 防毒軟體
    於 Windows 上常見之短暫鎖定 (`PermissionError` / `WinError 5` / `WinError 32`)。
    若遭遇跨磁碟區 (`EXDEV`)，則先複製至目標同目錄隱藏暫存檔並校驗大小再執行替換。
    """
    attempts = max(1, int(retries))
    last_exc: Optional[BaseException] = None

    for attempt in range(attempts):
        try:
            os.replace(str(src_tmp), str(target))
            return
        except OSError as exc:
            last_exc = exc
            if exc.errno == errno.EXDEV:
                sibling_tmp: Optional[Path] = None
                try:
                    expected_size = src_tmp.stat().st_size
                    fd, tmp_name = tempfile.mkstemp(
                        prefix=f".{target.name}.",
                        suffix=".tmp",
                        dir=str(target.parent),
                    )
                    os.close(fd)
                    sibling_tmp = Path(tmp_name)
                    shutil.copy2(str(src_tmp), str(sibling_tmp))
                    if sibling_tmp.stat().st_size != expected_size:
                        raise IOError(
                            f"Atomic copy size mismatch: {src_tmp} ({expected_size}) -> {sibling_tmp}"
                        )
                    for sib_attempt in range(attempts):
                        try:
                            os.replace(str(sibling_tmp), str(target))
                            sibling_tmp = None
                            return
                        except OSError as sib_exc:
                            last_exc = sib_exc
                            if sib_attempt + 1 < attempts:
                                time.sleep(0.08 * (2**sib_attempt))
                finally:
                    _safe_unlink(sibling_tmp)
                break
            if attempt + 1 < attempts:
                time.sleep(0.08 * (2**attempt))

    assert last_exc is not None
    raise last_exc


def _create_temp_file(target: Path) -> Tuple[int, Path, bool]:
    """優先在目標同目錄建立隱藏暫存檔；若目標目錄無法建立暫存檔則退回 `%TEMP%`。"""
    prefix = f".{target.name}."
    try:
        fd, name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=str(target.parent))
        return fd, Path(name), True
    except OSError:
        fd, name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=tempfile.gettempdir())
        return fd, Path(name), False


def atomic_write_text(
    path: PathLike,
    text: str,
    *,
    encoding: str = "utf-8",
    retries: int = 3,
) -> Path:
    """DriveFS 安全原子文字檔寫入（暫存檔 + fsync + 重試 `os.replace`）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_path, _same_dir = _create_temp_file(target)
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_path, target, retries=retries)
        tmp_path = None
        return target
    finally:
        _safe_unlink(tmp_path)


def atomic_write_json(
    path: PathLike,
    obj: Any,
    *,
    indent: int = 2,
    ensure_ascii: bool = False,
    retries: int = 3,
) -> Path:
    """DriveFS 安全原子 JSON 寫入，回傳目標 `Path`。"""
    payload = json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent) + "\n"
    return atomic_write_text(path, payload, encoding="utf-8", retries=retries)


def atomic_write_jsonl(
    path: PathLike,
    rows: Iterable[Any],
    *,
    ensure_ascii: bool = False,
    retries: int = 3,
) -> Path:
    """DriveFS 安全原子 JSONL 串流寫入（暫存檔 + fsync + 重試 `os.replace`），回傳目標 `Path`。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_path, _same_dir = _create_temp_file(target)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=ensure_ascii) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_path, target, retries=retries)
        tmp_path = None
        return target
    finally:
        _safe_unlink(tmp_path)


def load_jsonl(path: PathLike, *, skip_bad: bool = True) -> List[Dict[str, Any]]:
    """
    安全讀取 JSONL 檔並回傳 `list[dict]`：
    - 檔案不存在時靜默回傳 `[]`。
    - 自動跳過空白行與 optional UTF-8 BOM。
    - `skip_bad=True` 時跳過損壞的 JSON 行或非 dict JSON 列並記錄 warning。
    - `skip_bad=False` 時遇損壞列立即拋出 `ValueError`。
    """
    if path is None:
        return []
    p = Path(path)
    if not p.exists():
        return []
    out: List[Dict[str, Any]] = []
    with p.open("r", encoding="utf-8-sig") as fh:
        for line_no, raw in enumerate(fh, 1):
            s = raw.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError as exc:
                if skip_bad:
                    logger.warning("Skipping malformed JSONL line %s:%d: %s", p.name, line_no, exc)
                    continue
                raise ValueError(f"Invalid JSON in {p} line {line_no}: {exc}") from exc
            if not isinstance(obj, dict):
                if skip_bad:
                    logger.warning(
                        "Skipping non-object JSONL line %s:%d (type=%s)",
                        p.name,
                        line_no,
                        type(obj).__name__,
                    )
                    continue
                raise ValueError(
                    f"Expected JSON object in {p} line {line_no}, got {type(obj).__name__}"
                )
            out.append(obj)
    return out


# ==============================================================================
# 5. LLM 後端偵測（零金鑰外洩）
# ==============================================================================
def _parse_env_file(env_file: Path) -> Dict[str, str]:
    """純 stdlib 解析 `.env` 檔，不修改 `os.environ` 且不記錄任何值。"""
    parsed: Dict[str, str] = {}
    if not env_file.exists() or not env_file.is_file():
        return parsed
    try:
        content = env_file.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return parsed
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].strip()
        parsed[key] = val
    return parsed


def _tcp_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_local_models(base_url: str, probe_kind: str, timeout: float) -> List[str]:
    suffix = "/api/tags" if probe_kind == "ollama" else "/models"
    url = base_url.rstrip("/") + suffix
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if probe_kind == "ollama":
            items = data.get("models") or []
            return [str(m.get("name") or "") for m in items if isinstance(m, dict) and m.get("name")]
        items = data.get("data") or []
        return [str(m.get("id") or "") for m in items if isinstance(m, dict) and m.get("id")]
    except Exception:
        return []


def detect_available_backend(
    env_paths: Optional[Union[PathLike, Sequence[PathLike]]] = None,
    timeout: float = 1.0,
    *,
    probe_local: bool = True,
) -> Dict[str, Any]:
    """
    偵測目前可用的 LLM 後端：
    - 依序檢查 `GEMINI_API_KEY` / `GOOGLE_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`
    - 檢查本機端點 Ollama / LM Studio / vLLM（有設定 env 或 `probe_local=True` 時探測）
    - **絕不記錄、回傳或外洩任何金鑰字串**（僅於 `detected_keys` 記錄環境變數名稱）。
    """
    eff_timeout = max(0.05, float(timeout))
    tcp_timeout = min(eff_timeout, 0.25)

    # 合併選填 .env 檔（環境變數優先，絕不寫回 os.environ）
    env_map: Dict[str, str] = {}
    if env_paths is not None:
        paths_iter: Iterable[PathLike]
        if isinstance(env_paths, (str, Path)):
            paths_iter = (env_paths,)
        else:
            paths_iter = env_paths
        for ep in paths_iter:
            if ep:
                env_map.update(_parse_env_file(Path(ep)))

    def _get_env(name: str) -> str:
        val = os.getenv(name)
        if val is not None and val.strip():
            return val.strip()
        return env_map.get(name, "").strip()

    # 只收集偵測到的環境變數名稱，絕不儲存金鑰值
    detected_keys: List[str] = []
    for _prov, key_names, *_rest in _CLOUD_API_SPECS:
        for kname in key_names:
            if _get_env(kname):
                detected_keys.append(kname)

    local_endpoints: Dict[str, bool] = {}

    # 1) 雲端 API（依優先順序回傳第一個可用）
    for provider, key_names, model_env, default_model, ep_env, default_ep in _CLOUD_API_SPECS:
        if any(_get_env(kname) for kname in key_names):
            model = _get_env(model_env) or default_model
            endpoint = (_get_env(ep_env) or default_ep) if (ep_env or default_ep) else ""
            return {
                "available": True,
                "tier": 1,
                "backend": "api_llm",
                "source_backend": "api_llm",
                "provider": provider,
                "model": model,
                "endpoint": endpoint,
                "detected_keys": detected_keys,
                "local_endpoints": local_endpoints,
            }

    # 2) 本機 LLM 端點
    selected_local: Optional[Dict[str, Any]] = None
    for provider, ep_envs, default_ep, model_env, default_model, probe_kind in _LOCAL_ENDPOINT_SPECS:
        explicit_ep = ""
        for ename in ep_envs:
            explicit_ep = _get_env(ename)
            if explicit_ep:
                break
        if not (explicit_ep or probe_local):
            local_endpoints[provider] = False
            continue

        ep = explicit_ep or default_ep
        if not ep.startswith(("http://", "https://")):
            ep = "http://" + ep
        parsed = urllib.parse.urlparse(ep)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)

        is_open = _tcp_port_open(host, port, timeout=tcp_timeout)
        local_endpoints[provider] = is_open
        if is_open and selected_local is None:
            models = _probe_local_models(ep, probe_kind, timeout=eff_timeout)
            model = _get_env(model_env) or (models[0] if models else default_model)
            selected_local = {
                "available": True,
                "tier": 1,
                "backend": "api_llm",
                "source_backend": "api_llm",
                "provider": provider,
                "model": model,
                "endpoint": ep,
                "detected_keys": detected_keys,
                "local_endpoints": local_endpoints,
            }

    if selected_local is not None:
        return selected_local

    # 3) 離線確定性備援
    return {
        "available": False,
        "tier": 3,
        "backend": "grounded_nlp",
        "source_backend": "grounded_nlp",
        "provider": "grounded_nlp",
        "model": "deterministic-grounded-v1",
        "endpoint": "",
        "detected_keys": detected_keys,
        "local_endpoints": local_endpoints,
    }


# ==============================================================================
# 6. 程序不受理判定
# ==============================================================================
def is_procedural_dismissal(case_no: str = "", text: str = "", holding: str = "") -> bool:
    """
    統一判斷裁判是否屬於程序不受理裁定（`憲裁字` / `憲暫裁` / `審裁` /
    `本件不受理` / `聲請不受理` / `程序不合` / `顯無理由` 等），
    同時保留實質准予暫時處分等例外案件與 `憲判` / `釋字` 本案裁判。
    """
    cn = str(case_no or "").strip()
    h_raw = str(holding or "")
    t_raw = str(text or "")
    h_compact = re.sub(r"\s+", "", h_raw)[:200]
    t_compact = re.sub(r"\s+", "", t_raw)[:260]

    # 主文完全符合典型不受理字樣
    if h_compact in _PROC_EXACT_DISMISSALS:
        return True

    # 憲裁字 / 憲暫裁 / 審裁
    if _PROC_DISMISS_CASE_RE.search(cn):
        if _PROC_DISMISS_HEAD_RE.search(h_compact):
            return True
        if _PROC_DISMISS_HEAD_RE.search(t_compact):
            # 若明確屬暫時處分駁回或不受理，直接判定為程序駁回
            return True
        combined = f"{h_raw} {t_raw[:800]}"
        if any(exc in combined for exc in _PROC_SUBSTANTIVE_EXCEPTIONS):
            return False
        # 憲裁字絕大多數為程序不受理裁定
        return True

    # 非憲判/釋字之一般裁定：檢查主文或開頭程序不受理特徵
    is_merits_const = ("憲判" in cn) or ("釋字" in cn)
    if not is_merits_const:
        if h_compact and _PROC_DISMISS_HEAD_RE.search(h_compact):
            return True
        if not h_compact and t_compact and _PROC_DISMISS_TEXT_START_RE.search(t_compact):
            return True

    return False


# ==============================================================================
# 7. 台灣司律考科正規化
# ==============================================================================
def _clean_subject_text(text: str) -> str:
    if not text:
        return ""
    chars: List[str] = []
    for ch in str(text):
        cp = ord(ch)
        if 0x2E80 <= cp <= 0x2FDF or 0xF900 <= cp <= 0xFAFF:
            chars.append(unicodedata.normalize("NFKC", ch))
        else:
            chars.append(ch)
    s = "".join(chars).translate(_CJK_RADICAL_EXTRA_TRANS).translate(_FW_ALNUM_TRANS)
    s = s.replace("\u3000", " ").replace("\xa0", " ").strip()
    return re.sub(r"\s+", " ", s)


def _infer_subject_from_context(topic: str, statutes: Optional[Sequence[str]]) -> Optional[str]:
    if statutes:
        for st in statutes:
            st_clean = _clean_subject_text(st)
            if not st_clean:
                continue
            law_name = st_clean.split("第", 1)[0].strip()
            if law_name in LAW_TO_SUBJECT:
                return LAW_TO_SUBJECT[law_name]
    blob = f"{topic} {' '.join(str(x) for x in (statutes or ()))}"
    if any(k in blob for k in ("行政大法庭", "行政訴訟", "最高行政法院")):
        return "行政法"
    if any(k in blob for k in ("刑事大法庭", "刑事庭會議")):
        return "刑法"
    if any(k in blob for k in ("民事大法庭", "民事庭會議")):
        return "民法"
    return None


def normalize_subject(
    raw: str,
    default: str = "綜合",
    *,
    topic: str = "",
    statutes: Optional[Sequence[str]] = None,
) -> str:
    """
    統一正規化台灣司律考科名稱（涵蓋 `dataset_synthesizer`、`rubric_distiller`
    與 `statute_system_tree` 所有別名與法條反查）。
    """
    s = _clean_subject_text(raw)

    if s in SUBJECT_NORM_MAP:
        mapped = SUBJECT_NORM_MAP[s]
        if mapped in _GRAND_CHAMBER_ALIAS_SET:
            inferred = _infer_subject_from_context(topic, statutes)
            return inferred or mapped
        return mapped

    if s:
        for key in _SUBJECT_NORM_KEYS_BY_LEN:
            if key in s:
                mapped = SUBJECT_NORM_MAP[key]
                if mapped in _GRAND_CHAMBER_ALIAS_SET:
                    inferred = _infer_subject_from_context(topic, statutes)
                    return inferred or mapped
                return mapped

    inferred = _infer_subject_from_context(topic, statutes)
    if inferred:
        return inferred

    return default


__all__ = [
    "CANONICAL_SUBJECTS",
    "SUBJECT_NORM_MAP",
    "LAW_TO_SUBJECT",
    "now_iso",
    "atomic_write_text",
    "atomic_write_json",
    "atomic_write_jsonl",
    "load_jsonl",
    "detect_available_backend",
    "is_procedural_dismissal",
    "normalize_subject",
]
