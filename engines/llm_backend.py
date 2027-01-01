# -*- coding: utf-8 -*-
"""
engines/llm_backend.py
======================
LawExamData P49 共用 3-Tier 自適應 LLM 後端模組。

架構：
- Tier 1 (`api_llm`): 自動偵測外部 API 金鑰（`GEMINI_API_KEY`、`OPENAI_API_KEY`、
  `ANTHROPIC_API_KEY`）或執行中之本機 LLM 服務（Ollama / LM Studio / vLLM），
  支援 `ThreadPoolExecutor` 併發批次呼叫與指數退避重試（rate-limit retry）。
- Tier 2 (`native_llm`): Checkpoint 驅動之原生 LLM 精煉管線（`data/llm_enrichment/`），
  可將待精煉批次匯出為結構化 JSONL，由 Antigravity 或外部工作流程完成精煉後，
  經嚴格 schema 與法條實存驗證回匯。
- Tier 3 (`grounded_nlp`): 確定性、零幻覺規則＋NLP 備援，所有法條引用強制通過
  `engines.statute_registry`（51,450 條全國現行法規實存白名單）與
  `six_codes_engine.get_article_content()` 雙重查驗。

安全規範：
- 絕不寫入三大母庫或直接改寫執行中之 SQLite DB。
- Checkpoint 與輸出檔採原子寫入（先寫暫存檔再 `os.replace`），適配 Google DriveFS。
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from config import DATA_DIR
from engines.statute_registry import (
    CANON_STATUTE_STRICT_RE,
    extract_grounded_statutes,
    get_statute_registry,
    normalize_article_no,
    normalize_canonical_law,
)

logger = logging.getLogger(__name__)

ENRICHMENT_ROOT = Path(DATA_DIR) / "llm_enrichment"

_FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９－—　（）", "0123456789-- ()")

_TRANSIENT_HTTP_CODES = {408, 429, 500, 502, 503, 504}

# 既有已驗證之法條實存快取（避免對同一條重複呼叫 six_codes_engine）
_SIX_CODES_VERIFY_CACHE: Dict[str, bool] = {}
_SIX_CODES_LOCK = threading.Lock()
_SIX_CODES_AVAILABLE: Optional[bool] = None


# ==============================================================================
# 資料結構與偵測邏輯
# ==============================================================================
@dataclass
class BackendInfo:
    """描述目前偵測到的最佳 LLM 後端。"""

    tier: int  # 1=api_llm, 2=native_llm, 3=grounded_nlp
    source_backend: str  # "api_llm" | "native_llm" | "grounded_nlp"
    provider: str  # "gemini" | "openai" | "anthropic" | "ollama" | "lmstudio" | "vllm" | "native_llm" | "grounded_nlp"
    model: str = ""
    endpoint: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tier": self.tier,
            "source_backend": self.source_backend,
            "provider": self.provider,
            "model": self.model,
            "endpoint": self.endpoint,
            "extra": self.extra,
        }


def _tcp_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_openai_models(base_url: str, timeout: float = 0.8) -> List[str]:
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        models = data.get("data") or []
        return [str(m.get("id") or "") for m in models if m.get("id")]
    except Exception:
        return []


def _probe_ollama_models(base_url: str, timeout: float = 0.8) -> List[str]:
    url = base_url.rstrip("/") + "/api/tags"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        models = data.get("models") or []
        return [str(m.get("name") or "") for m in models if m.get("name")]
    except Exception:
        return []


def detect_available_backend(
    *,
    prefer_provider: Optional[str] = None,
    probe_local: bool = False,
    native_results_path: Optional[Path] = None,
) -> BackendInfo:
    """
    依序自動偵測 3-Tier LLM 後端：
    1. Tier 1 (`api_llm`): GEMINI_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY，
       或明確設定之 OLLAMA_HOST / LMSTUDIO_URL / VLLM_URL（`probe_local=True` 時才主動探測預設本機 port）。
    2. Tier 2 (`native_llm`): 若提供 `native_results_path` 且存在有效精煉結果檔，標記為 native_llm。
    3. Tier 3 (`grounded_nlp`): 確定性規則＋嚴格法條驗證備援。
    """
    pref = (prefer_provider or "").strip().lower()

    def _match(name: str) -> bool:
        return not pref or pref == name

    # --- Tier 1a: Cloud API keys ---
    if _match("gemini"):
        key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        if not key:
            try:
                from config import get_gemini_api_key
                key = get_gemini_api_key()
            except Exception:
                key = ""
        if key:
            model = os.getenv("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
            return BackendInfo(tier=1, source_backend="api_llm", provider="gemini", model=model)

    if _match("openai"):
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if key:
            model = os.getenv("OPENAI_MODEL", "").strip() or "gpt-4o-mini"
            endpoint = os.getenv("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1"
            return BackendInfo(tier=1, source_backend="api_llm", provider="openai", model=model, endpoint=endpoint)

    if _match("anthropic"):
        key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if key:
            model = os.getenv("ANTHROPIC_MODEL", "").strip() or "claude-3-5-sonnet-latest"
            endpoint = os.getenv("ANTHROPIC_BASE_URL", "").strip() or "https://api.anthropic.com/v1/messages"
            return BackendInfo(tier=1, source_backend="api_llm", provider="anthropic", model=model, endpoint=endpoint)

    # --- Tier 1b: Local LLM servers ---
    ollama_env = os.getenv("OLLAMA_HOST", "").strip()
    if _match("ollama") and (ollama_env or probe_local):
        ep = ollama_env or "http://127.0.0.1:11434"
        if not ep.startswith("http"):
            ep = "http://" + ep
        parsed = urllib.parse.urlparse(ep)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 11434
        if _tcp_port_open(host, port):
            models = _probe_ollama_models(ep)
            model = os.getenv("OLLAMA_MODEL", "").strip() or (models[0] if models else "qwen2.5:14b")
            return BackendInfo(tier=1, source_backend="api_llm", provider="ollama", model=model, endpoint=ep)

    lm_env = os.getenv("LMSTUDIO_URL", "").strip() or os.getenv("LM_STUDIO_URL", "").strip()
    if _match("lmstudio") and (lm_env or probe_local):
        ep = lm_env or "http://127.0.0.1:1234/v1"
        parsed = urllib.parse.urlparse(ep)
        if _tcp_port_open(parsed.hostname or "127.0.0.1", parsed.port or 1234):
            models = _probe_openai_models(ep)
            model = os.getenv("LMSTUDIO_MODEL", "").strip() or (models[0] if models else "local-model")
            return BackendInfo(tier=1, source_backend="api_llm", provider="lmstudio", model=model, endpoint=ep)

    vllm_env = os.getenv("VLLM_URL", "").strip()
    if _match("vllm") and (vllm_env or probe_local):
        ep = vllm_env or "http://127.0.0.1:8000/v1"
        parsed = urllib.parse.urlparse(ep)
        if _tcp_port_open(parsed.hostname or "127.0.0.1", parsed.port or 8000):
            models = _probe_openai_models(ep)
            model = os.getenv("VLLM_MODEL", "").strip() or (models[0] if models else "default")
            return BackendInfo(tier=1, source_backend="api_llm", provider="vllm", model=model, endpoint=ep)

    # --- Tier 2: Native LLM checkpoint enrichment ---
    if native_results_path is not None and Path(native_results_path).exists():
        try:
            if Path(native_results_path).stat().st_size > 2:
                return BackendInfo(
                    tier=2,
                    source_backend="native_llm",
                    provider="native_llm",
                    model="antigravity-native",
                    endpoint=str(native_results_path),
                )
        except OSError:
            pass

    # --- Tier 3: Grounded deterministic NLP fallback ---
    return BackendInfo(
        tier=3,
        source_backend="grounded_nlp",
        provider="grounded_nlp",
        model="deterministic-grounded-v1",
    )


# ==============================================================================
# Tier 1: API / Local LLM 併發呼叫與指數退避重試
# ==============================================================================
def _http_post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout: float = 60.0) -> Dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
    return json.loads(raw)


def _call_single_api(
    backend: BackendInfo,
    prompt: str,
    *,
    system_prompt: str = "",
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 60.0,
) -> str:
    if backend.provider == "gemini":
        key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        if not key:
            from config import get_gemini_api_key
            key = get_gemini_api_key()
        try:
            from google import genai
            from google.genai import types as gtypes
            client = genai.Client(api_key=key)
            cfg = gtypes.GenerateContentConfig(
                temperature=temperature,
                max_output_tokens=max_tokens,
                system_instruction=system_prompt or None,
                response_mime_type="application/json",
            )
            resp = client.models.generate_content(model=backend.model, contents=prompt, config=cfg)
            return str(getattr(resp, "text", "") or "")
        except ImportError:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{urllib.parse.quote(backend.model)}:generateContent?key={urllib.parse.quote(key)}"
            )
            payload: Dict[str, Any] = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": temperature,
                    "maxOutputTokens": max_tokens,
                    "responseMimeType": "application/json",
                },
            }
            if system_prompt:
                payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
            data = _http_post_json(url, payload, {"Content-Type": "application/json"}, timeout=timeout)
            cands = data.get("candidates") or []
            if not cands:
                return ""
            parts = ((cands[0].get("content") or {}).get("parts") or [])
            return "".join(str(p.get("text") or "") for p in parts)

    if backend.provider in ("openai", "lmstudio", "vllm"):
        ep = backend.endpoint.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if backend.provider == "openai":
            key = os.getenv("OPENAI_API_KEY", "").strip()
            headers["Authorization"] = f"Bearer {key}"
        msgs: List[Dict[str, str]] = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": prompt})
        payload = {
            "model": backend.model,
            "messages": msgs,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _http_post_json(ep, payload, headers, timeout=timeout)
        choices = data.get("choices") or []
        return str(((choices[0].get("message") or {}).get("content") or "")) if choices else ""

    if backend.provider == "anthropic":
        key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        headers = {
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
        payload = {
            "model": backend.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_prompt:
            payload["system"] = system_prompt
        data = _http_post_json(backend.endpoint, payload, headers, timeout=timeout)
        blocks = data.get("content") or []
        return "".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text")

    if backend.provider == "ollama":
        ep = backend.endpoint.rstrip("/") + "/api/generate"
        payload = {
            "model": backend.model,
            "prompt": f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt,
            "format": "json",
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        data = _http_post_json(ep, payload, {"Content-Type": "application/json"}, timeout=timeout)
        return str(data.get("response") or "")

    raise RuntimeError(f"Unsupported API backend provider: {backend.provider}")


def _is_retryable_error(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in _TRANSIENT_HTTP_CODES
    if isinstance(exc, (urllib.error.URLError, TimeoutError, socket.timeout)):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in ("429", "503", "502", "504", "rate limit", "resource_exhausted", "timeout", "quota"))


def call_llm_with_retry(
    backend: BackendInfo,
    prompt: str,
    *,
    system_prompt: str = "",
    temperature: float = 0.1,
    max_tokens: int = 1024,
    max_retries: int = 4,
    timeout: float = 60.0,
    caller_override: Optional[Callable[[str], str]] = None,
) -> str:
    """呼叫 Tier 1 API/Local LLM，內建指數退避與隨機抖動重試。"""
    last_exc: Optional[BaseException] = None
    for attempt in range(max(1, max_retries)):
        try:
            if caller_override is not None:
                return caller_override(prompt)
            return _call_single_api(
                backend,
                prompt,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        except Exception as exc:
            last_exc = exc
            if attempt >= max_retries - 1 or not _is_retryable_error(exc):
                raise
            backoff = min(20.0, (2 ** attempt) * 0.75) + random.uniform(0.05, 0.35)
            logger.warning(
                "LLM call retry %d/%d (%s): %s; sleeping %.2fs",
                attempt + 1,
                max_retries,
                backend.provider,
                exc,
                backoff,
            )
            time.sleep(backoff)
    raise RuntimeError(f"LLM call failed after {max_retries} retries: {last_exc}")


def run_concurrent_batch(
    items: Sequence[Any],
    prompt_fn: Callable[[Any], str],
    backend: BackendInfo,
    *,
    system_prompt: str = "",
    max_workers: int = 4,
    max_retries: int = 4,
    temperature: float = 0.1,
    max_tokens: int = 1024,
    rate_limit_sec: float = 0.0,
    caller_override: Optional[Callable[[str], str]] = None,
) -> List[Tuple[Any, Optional[str], Optional[str]]]:
    """
    併發執行批次 LLM 呼叫。
    回傳 `[(item, raw_text_or_None, error_str_or_None), ...]`（保留輸入順序）。
    """
    results: List[Tuple[Any, Optional[str], Optional[str]]] = [("", None, None)] * len(items)  # type: ignore[list-item]

    def _worker(idx: int, item: Any) -> Tuple[int, Optional[str], Optional[str]]:
        if rate_limit_sec > 0:
            time.sleep(rate_limit_sec)
        try:
            txt = call_llm_with_retry(
                backend,
                prompt_fn(item),
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                max_retries=max_retries,
                caller_override=caller_override,
            )
            return idx, txt, None
        except Exception as exc:
            return idx, None, str(exc)

    workers = max(1, min(int(max_workers), len(items) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_worker, i, it) for i, it in enumerate(items)]
        for fut in as_completed(futs):
            idx, txt, err = fut.result()
            results[idx] = (items[idx], txt, err)
    return results


def extract_json_payload(raw_text: str) -> Optional[Any]:
    """從 LLM 回應安全抽取 JSON 物件或陣列（去除 markdown code fence）。"""
    s = str(raw_text or "").strip()
    if not s:
        return None
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    # 嘗試平衡解析第一個 {...} 或 [...]
    start_obj = s.find("{")
    start_arr = s.find("[")
    starts = [x for x in (start_obj, start_arr) if x >= 0]
    if not starts:
        return None
    start = min(starts)
    opener = s[start]
    closer = "}" if opener == "{" else "]"
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(s[start : i + 1])
                except Exception:
                    return None
    return None


# ==============================================================================
# 原子檔案 I/O（DriveFS 安全）與 Tier 2 Native LLM 批次匯出 / 匯入
# ==============================================================================
def atomic_write_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> None:
    """原子寫入文字檔：先寫入同目錄暫存檔再 `os.replace`，防止 DriveFS 半寫損壞。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, str(target))
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def atomic_write_json(path: Path | str, obj: Any, *, indent: int = 2) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=indent) + "\n")


def atomic_write_jsonl(path: Path | str, records: Iterable[Dict[str, Any]]) -> int:
    """原子寫入 JSONL 檔並回傳筆數。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    count = 0
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                count += 1
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, str(target))
        return count
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def load_jsonl(path: Path | str) -> List[Dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    out: List[Dict[str, Any]] = []
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError as exc:
                logger.warning("Skipping malformed JSONL line in %s: %s", p.name, exc)
    return out


def load_checkpoint(checkpoint_path: Path | str) -> Dict[str, Any]:
    p = Path(checkpoint_path)
    if not p.exists():
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning("Checkpoint load failed (%s): %s", p, exc)
        return {}


def save_checkpoint(checkpoint_path: Path | str, state: Dict[str, Any]) -> None:
    payload = dict(state)
    payload["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    atomic_write_json(checkpoint_path, payload)


def export_batch_for_native_llm(
    items: Sequence[Dict[str, Any]],
    out_dir: Path | str,
    *,
    task_name: str,
    batch_size: int = 50,
    max_batches: Optional[int] = None,
) -> List[Path]:
    """將待精煉資料匯出為結構化 JSONL 批次，供 Antigravity 原生 LLM 逐批精煉。"""
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    bs = max(1, int(batch_size))
    for b_idx in range(0, len(items), bs):
        if max_batches is not None and len(written) >= max_batches:
            break
        chunk = list(items[b_idx : b_idx + bs])
        batch_no = (b_idx // bs) + 1
        out_p = dest / f"{task_name}_batch_{batch_no:03d}.jsonl"
        atomic_write_jsonl(out_p, chunk)
        written.append(out_p)
    return written


def load_native_llm_results(
    path: Path | str,
    *,
    id_key: str = "jid",
) -> Dict[str, Dict[str, Any]]:
    """載入已完成原生 LLM 精煉之 JSONL / JSON 結果檔並以 `id_key` 建索引。"""
    p = Path(path)
    if not p.exists():
        return {}
    records: List[Dict[str, Any]] = []
    if p.suffix.lower() == ".jsonl":
        records = load_jsonl(p)
    else:
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                records = [r for r in raw if isinstance(r, dict)]
            elif isinstance(raw, dict):
                records = [r for r in raw.values() if isinstance(r, dict)]
        except Exception as exc:
            logger.warning("Failed to load native LLM results from %s: %s", p, exc)
            return {}
    indexed: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        rid = str(rec.get(id_key) or "").strip()
        if rid:
            indexed[rid] = rec
    return indexed


# ==============================================================================
# Tier 3 / 共用：嚴格法條實存驗證（100% Strict Groundedness）
# ==============================================================================
def verify_single_statute_strict(
    raw_canon: str,
    *,
    for_display: bool = True,
    check_six_codes_fallback: bool = True,
) -> Optional[str]:
    """
    嚴格驗證單一法條字串並回傳正規化鍵名（如 `民法第184條`、`刑法第339條`、`中華民國憲法第23條`）。
    1. 優先走 `engines.statute_registry` O(1) 實存白名單（51,450 條全國現行法規 + 經典廢止舊法）。
    2. 未通過者，若 `check_six_codes_fallback=True` 且為合法結構，再查 `six_codes_engine.get_article_content()`。
    3. 任何未通過或疑似案號誤抽者一律回傳 `None`（絕不放行幻覺法條）。
    """
    global _SIX_CODES_AVAILABLE
    s = str(raw_canon or "").strip()
    if not s:
        return None
    reg = get_statute_registry()
    resolved = reg.resolve_and_validate_canonical(s, for_display=for_display)
    if resolved and reg.is_valid_canonical_statute(resolved):
        return resolved

    if not check_six_codes_fallback:
        return None
    m = CANON_STATUTE_STRICT_RE.match(s)
    if not m:
        return None
    law_raw, art_raw = m.group(1), m.group(2)
    ano = normalize_article_no(art_raw)
    if not ano:
        return None
    cache_key = f"{normalize_canonical_law(law_raw, for_display=False)}第{ano}條"
    with _SIX_CODES_LOCK:
        cached = _SIX_CODES_VERIFY_CACHE.get(cache_key)
    if cached is not None:
        if not cached:
            return None
        disp = normalize_canonical_law(law_raw, for_display=for_display)
        cand = f"{disp}第{ano}條"
        return cand if reg.is_valid_canonical_statute(cand) else None

    ok = False
    if _SIX_CODES_AVAILABLE is not False:
        try:
            from six_codes_engine import get_article_content
            _SIX_CODES_AVAILABLE = True
            txt = get_article_content(normalize_canonical_law(law_raw, for_display=False), ano)
            ok = bool(txt and len(str(txt).strip()) > 3)
        except Exception:
            _SIX_CODES_AVAILABLE = False
            ok = False
    with _SIX_CODES_LOCK:
        if len(_SIX_CODES_VERIFY_CACHE) < 50000:
            _SIX_CODES_VERIFY_CACHE[cache_key] = ok
    if not ok:
        return None
    disp = normalize_canonical_law(law_raw, for_display=for_display)
    cand = f"{disp}第{ano}條"
    return cand if reg.is_valid_canonical_statute(cand) else None


def verify_and_ground_statutes(
    raw_candidates: Iterable[str],
    *,
    source_text: str = "",
    limit: int = 12,
    for_display: bool = True,
) -> Tuple[List[str], List[str]]:
    """
    將候選法條清單（加上內文自動抽取補充）全部經由 Strict Groundedness 驗證。
    回傳 `(accepted_statutes, rejected_statutes)`。
    """
    accepted: List[str] = []
    rejected: List[str] = []
    seen_ok: Set[str] = set()
    seen_bad: Set[str] = set()

    for raw in raw_candidates:
        s = str(raw or "").strip()
        if not s:
            continue
        verified = verify_single_statute_strict(s, for_display=for_display, check_six_codes_fallback=False)
        if verified:
            if verified not in seen_ok:
                seen_ok.add(verified)
                accepted.append(verified)
        else:
            if s not in seen_bad:
                seen_bad.add(s)
                rejected.append(s)

    if source_text and len(accepted) < limit:
        for ex in extract_grounded_statutes(source_text, limit=limit, for_display=for_display):
            if ex not in seen_ok and verify_single_statute_strict(ex, for_display=for_display, check_six_codes_fallback=False):
                seen_ok.add(ex)
                accepted.append(ex)
                if len(accepted) >= limit:
                    break

    return accepted[:limit], rejected


def verify_statute_list_all_grounded(statute_refs: Sequence[str]) -> bool:
    """驗證清單中每一筆法條皆 100% 為合法實存法條（空清單視為 True）。"""
    reg = get_statute_registry()
    for st in statute_refs:
        if not reg.is_valid_canonical_statute(st):
            return False
    return True


def normalize_roc_or_iso_date(raw_date: str, case_no: str = "") -> str:
    """
    正規化裁判日期並攔截已知來源轉碼錯誤（如 113–115 年裁判被誤植為 `1937-MM-DD`）。
    絕不捏造月日；若偵測到 `1937-` 與案號民國年明顯矛盾，僅保留真實可確定之西元年或回傳 `民國N年`。
    """
    s = str(raw_date or "").translate(_FULLWIDTH_TRANS).strip()
    m_roc_case = re.search(r"(?<!\d)(\d{2,3})\s*年(?:度)?", str(case_no or "").translate(_FULLWIDTH_TRANS))
    case_roc_yr = int(m_roc_case.group(1)) if m_roc_case else None

    m_iso = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1912 <= y <= 1940:
            # 已知上游轉碼錯誤：`20XX` 被誤算為 `1911 + XX`（整整少 89 年）
            m_jy = re.search(r"釋字\s*第?\s*(\d+)\s*號", str(case_no or ""))
            if m_jy and int(m_jy.group(1)) >= 500 and (y + 89) <= 2022:
                return f"{y + 89:04d}-{mo:02d}-{d:02d}"
            if case_roc_yr is not None and case_roc_yr >= 90:
                fixed_y = y + 89
                case_gy = case_roc_yr + 1911
                if (case_gy - 2) <= fixed_y <= (case_gy + 6) and fixed_y <= 2030:
                    return f"{fixed_y:04d}-{mo:02d}-{d:02d}"
                return f"{case_gy}"
        if 1912 <= y <= 2030 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"

    m_roc = re.match(r"^(?:民國)?\s*(\d{2,3})\s*年\s*(\d{1,2})?\s*月?\s*(\d{1,2})?\s*日?", s)
    if m_roc:
        y = int(m_roc.group(1)) + 1911
        if m_roc.group(2) and m_roc.group(3):
            return f"{y:04d}-{int(m_roc.group(2)):02d}-{int(m_roc.group(3)):02d}"
        if m_roc.group(2):
            return f"{y:04d}-{int(m_roc.group(2)):02d}"
        return f"{y:04d}"

    if case_roc_yr is not None and 1 <= case_roc_yr <= 130:
        return f"{case_roc_yr + 1911}"
    return s[:10] if s else ""


def clean_legal_text(text: str) -> str:
    """清理裁判文字中之多餘空白、換行與 OCR/網頁殘留頁碼。"""
    s = str(text or "")
    if not s:
        return ""
    s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\u3000", " ")
    # 移除獨立行之純頁碼數字
    s = re.sub(r"\n\s*\d{1,3}\s*\n", "\n", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()
