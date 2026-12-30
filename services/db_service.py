# -*- coding: utf-8 -*-
"""Database asset loaders, MillionJudgmentsSQLiteEngine caching & realtime stats."""
from services.app_core import (
    DATA_DIR,
    Dict,
    LawExamBankCrawler,
    MillionJudgmentsSQLiteEngine,
    Path,
    _six_codes_load_error,
    get_all_administrative_rulings,
    get_cross_reference_engine,
    get_question_pool_stats,
    init_directories,
    json,
    load_all_existing_stage1_mcqs,
    load_community_notes,
    load_community_questions,
    load_six_codes_data,
    logger,
    os,
    re,
    safe_requests_get,
    sqlite3,
    st,
    tempfile,
    threading,
    urllib,
)
from config import get_db_path as _config_get_db_path

def _cached_get_full_text(case_id: str, shard_key: str = "") -> str:
    """快取單一裁判全文查詢，避免 MODE_SEARCH 單次 rerun 重複觸發 N+1 SQLite 讀取。"""
    if not case_id:
        return ""
    try:
        return get_million_db_engine().get_full_text(case_id, shard_key) or ""
    except Exception:
        return ""


@st.cache_data(ttl=600, show_spinner=False)
def _cached_get_order_details(order_name: str) -> dict:
    """快取行政法規命令全文詳情，避免分頁與篩選互動時重複查詢 20 筆命令。"""
    if not order_name:
        return {}
    try:
        res = get_cross_reference_engine().get_order_details(order_name)
        return res if isinstance(res, dict) else {}
    except Exception:
        return {}


def get_million_db_engine():
    try:
        return MillionJudgmentsSQLiteEngine()
    except Exception as _eng_err:
        logger.warning("MillionJudgmentsSQLiteEngine init fallback: %s", _eng_err)
        class DummyEngine:
            def get_total_count(self) -> int: return 0
            def batch_upsert_records(self, records, *args, **kwargs) -> int: return 0
            def search_fts_and_meta(self, **kwargs): return []
            def find_by_citation(self, citation): return None
            def get_full_text(self, case_id: str, shard_key: str = "") -> str: return ""
            def get_official_url(self, case_id: str = "", jid: str = "") -> str:
                jid_clean = re.sub(r"\s+", "", str(jid or "")).strip()
                if jid_clean and "," in jid_clean and len(jid_clean.split(",")) >= 4:
                    return f"https://judgment.judicial.gov.tw/FJUD/data.aspx?ty=JD&id={jid_clean}"
                return "https://judgment.judicial.gov.tw/FJUD/default.aspx"
            def get_db_info(self) -> dict:
                return {"mode": "none", "title": "📂 裁判資料庫 (尚未建立或空庫)", "count": 0, "path": "", "has_shards": False}
        return DummyEngine()


class JudicialBatchMonthCrawler:

    """

    司法院裁判書開放平臺月份資料集全自動爬蟲與下載引擎

    支援：

    1. 透過會員帳密換取 Token (https://opendata.judicial.gov.tw/api/MemberTokens)

    2. 自動檢索取得官方全年度、各月份之裁判打包資料集清單 (7Z / RAR / ZIP)

    3. 全自動依所選月份/年度批次串流下載，並解壓縮寫入本地大庫 (免手動打案號)

    """
    AUTH_URL = "https://opendata.judicial.gov.tw/api/MemberTokens"
    CATEGORIES_URL = "https://opendata.judicial.gov.tw/data/api/rest/categories"


    def __init__(self, account: str = "", password: str = ""):
        self.account = account.strip()
        self.password = password.strip()
        self.token = ""


    def login(self, account: str = None, password: str = None):
        import requests
        acc = (account or self.account or "").strip()
        pwd = (password or self.password or "").strip()
        if not acc or not pwd:
            return {"success": False, "error": "帳號或密碼不可為空"}


        headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
        try:
            resp = requests.post(self.AUTH_URL, headers=headers, json={"memberAccount": acc, "pwd": pwd}, timeout=15, verify=True)
            if resp.status_code == 200:
                data = resp.json()
                tk = data.get("token") or data.get("Token")
                if tk:
                    self.token = tk
                    self.account = acc
                    self.password = pwd
                    return {"success": True, "token": tk, "expires": data.get("expires")}
                return {"success": False, "error": data.get("message") or "帳號或密碼錯誤"}
            return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text[:150]}"}
        except Exception as e:
            return {"success": False, "error": f"連線至開放平臺登入失敗: {e}"}


    def fetch_available_month_datasets(self, token: str = None):
        """爬取所有可用之月份裁判資料集清單"""
        tk = token or self.token
        headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
        if tk:
            headers["Authorization"] = f"Bearer {tk}"


        try:
            r_cat = safe_requests_get(self.CATEGORIES_URL, headers=headers, timeout=15)
            cats = r_cat.json() if r_cat.status_code == 200 else [{"categoryNo": "001"}]
            datasets = []
            for c in cats:
                c_no = c.get("categoryNo")
                if not c_no: continue
                r_res = safe_requests_get(f"https://opendata.judicial.gov.tw/data/api/rest/categories/{c_no}/resources", headers=headers, timeout=20)
                if r_res.status_code == 200 and isinstance(r_res.json(), list):
                    for res_item in r_res.json():
                        title = res_item.get("resourceName") or res_item.get("title") or ""
                        res_id = res_item.get("resourceId") or res_item.get("id")
                        if not res_id: continue
                        r_fs = safe_requests_get(f"https://opendata.judicial.gov.tw/data/api/rest/resources/{res_id}/filesets", headers=headers, timeout=20)
                        if r_fs.status_code == 200 and isinstance(r_fs.json(), list):
                            for fs in r_fs.json():
                                fs_title = fs.get("filesetName") or fs.get("title") or title
                                fs_id = fs.get("filesetId") or fs.get("id")
                                fs_desc = fs.get("description") or ""
                                fs_format = fs.get("fileFormat") or "ZIP/RAR"
                                datasets.append({
                                    "resourceId": res_id,
                                    "fileSetId": fs_id,
                                    "title": fs_title,
                                    "desc": fs_desc,
                                    "format": fs_format,
                                    "download_url": f"https://opendata.judicial.gov.tw/api/FilesetLists/{fs_id}/file"
                                })
            return {"success": True, "datasets": datasets}
        except Exception as e:
            return {"success": False, "error": str(e), "datasets": []}


    def download_and_ingest_dataset(self, file_set_id: int, title: str = "", token: str = None, progress_cb = None):
        """自動下載指定月份壓縮包並解壓匯入大庫（具備 Magic Bytes 自動偵測、Token 錯誤識別與大小寫副檔名相容）"""
        import tempfile
        tk = token or self.token
        headers = {"User-Agent": "Mozilla/5.0"}
        if tk:
            headers["Authorization"] = f"Bearer {tk}"


        url = f"https://opendata.judicial.gov.tw/api/FilesetLists/{file_set_id}/file"
        td_obj = None
        try:
            resp = safe_requests_get(url, headers=headers, stream=True, timeout=180)
            if resp.status_code != 200:
                return {"success": False, "error": f"司法院檔案下載端點回應錯誤 (HTTP {resp.status_code})，可能 Token 已過期或資料集無權限"}


            chunk_iter = resp.iter_content(chunk_size=1024*1024)
            try:
                first_chunk = next(chunk_iter)
            except StopIteration:
                return {"success": False, "error": "司法院伺服器回傳空內容 (0 bytes)"}


            # 1. 檢測是否為 JSON 錯誤訊息 (如 Token 失效/伺服器錯誤)
            first_trimmed = first_chunk.strip()
            if first_trimmed.startswith(b"{") or first_trimmed.startswith(b"["):
                try:
                    err_obj = json.loads(first_chunk.decode("utf-8", errors="ignore"))
                    err_msg = err_obj.get("message") or err_obj.get("error") or err_obj.get("Message") or str(err_obj)
                    return {"success": False, "error": f"司法院 API 回應錯誤（可能 Token 已過期，請重新測試換取 Token）：{err_msg}"}
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)


            # 2. 檢測是否為 HTML 網頁
            if first_trimmed.startswith(b"<!") or first_trimmed.startswith(b"<html") or first_trimmed.startswith(b"<HTML"):
                return {"success": False, "error": "司法院伺服器回傳 HTML 網頁而非檔案，可能為 API 存取權限受限或需重新登入會員"}


            # 3. 依據 Magic Bytes 與 Content-Disposition 自動識別真實壓縮格式
            real_ext = ".7z"
            if first_chunk.startswith(b"PK\x03\x04"):
                real_ext = ".zip"
            elif first_chunk.startswith(b"Rar!\x1a\x07"):
                real_ext = ".rar"
            elif first_chunk.startswith(b"7z\xbc\xaf\x27\x1c"):
                real_ext = ".7z"
            else:
                cd = resp.headers.get("Content-Disposition", "")
                if ".rar" in cd.lower(): real_ext = ".rar"
                elif ".zip" in cd.lower(): real_ext = ".zip"
                elif ".7z" in cd.lower(): real_ext = ".7z"


            td_obj = tempfile.TemporaryDirectory()
            td = td_obj.name
            archive_path = Path(td) / f"dataset_{file_set_id}{real_ext}"
            with open(archive_path, "wb") as f_out:
                f_out.write(first_chunk)
                downloaded = len(first_chunk)
                if progress_cb:
                    progress_cb(downloaded)
                for chunk in chunk_iter:
                    if chunk:
                        f_out.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb:
                            progress_cb(downloaded)


            # 採用超低記憶體串流寫入 SQLite 大庫 (杜絕 OOM 崩潰)
            from ingest_opendata_lowmem import low_memory_ingest
            ingest_res = low_memory_ingest(archive_path, batch_size=50)
            if not ingest_res.get("success"):
                return {"success": False, "error": ingest_res.get("error", "串流解壓入庫失敗")}


            added = ingest_res.get("added", 0)
            total = ingest_res.get("total_in_db", 0)
            return {"success": True, "added": added, "total": total, "format": real_ext}
        except Exception as e:
            return {"success": False, "error": f"下載或匯入異常: {e}"}
        finally:
            if td_obj is not None:
                try:
                    td_obj.cleanup()
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)

# 頁面配置已於檔案開頭最優先初始化完成 (st.set_page_config)
init_directories()

# 若六法全書或底層模組在 Streamlit Cloud 遭遇載入異常，於此主動向使用者呈現未遮蔽診斷訊息
if _six_codes_load_error:
    st.error("⚠️ **【六法引擎自動安全防護已啟動】**：`six_codes_engine` 模組載入遭遇異常，系統已自動啟用安全模式以維持全部核心功能運作。")
    with st.expander("🔍 查看詳細系統診斷日誌"):
        st.code(_six_codes_load_error)

try:
    from ingest_user_notes_to_sft import (
        get_google_drive_notes_list,
        read_note_text,
        sync_all_drive_notes_to_samsung_notes,
        distill_single_note_file
    )
except ImportError:
    try:
        import ingest_user_notes_to_sft as _iun
        get_google_drive_notes_list = getattr(_iun, "get_google_drive_notes_list", lambda: [])
        read_note_text = getattr(_iun, "read_note_text", lambda p, **kw: "")
        sync_all_drive_notes_to_samsung_notes = getattr(_iun, "sync_all_drive_notes_to_samsung_notes", lambda: 0)
        distill_single_note_file = getattr(_iun, "distill_single_note_file", lambda p, **kw: [])
    except Exception:
        get_google_drive_notes_list = lambda: []
        read_note_text = lambda p, **kw: ""
        sync_all_drive_notes_to_samsung_notes = lambda: 0
        distill_single_note_file = lambda p, **kw: []

@st.cache_data(ttl=600)
def load_all_drive_notes():
    try:
        return get_google_drive_notes_list()
    except Exception:
        return []

@st.cache_data(ttl=600)
def get_cached_stage1_mcqs():
    try:
        return load_all_existing_stage1_mcqs()
    except Exception:
        return []

@st.cache_data(ttl=300)
def get_cached_question_pool_stats():
    try:
        return get_question_pool_stats()
    except Exception:
        return {"total": 0, "stages": {}, "subjects": {}, "community_total": 0}

@st.cache_resource
def get_exam_bank_crawler():
    return LawExamBankCrawler()

@st.cache_data(ttl=600)
def get_cached_coursework_index(path_str: str):
    try:
        p = Path(path_str)
        if not p.exists():
            return []
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []

@st.cache_data(ttl=300)
def get_cached_community_questions():
    try:
        return load_community_questions()
    except Exception:
        return []

@st.cache_data(ttl=300)
def get_cached_community_notes():
    try:
        return load_community_notes()
    except Exception:
        return []

@st.cache_data(ttl=600)
def get_cached_user_sft_samples(path_str: str):
    samples = []
    try:
        p = Path(path_str)
        if not p.exists():
            return []
        with open(p, "r", encoding="utf-8") as f_us:
            for line in f_us:
                l = line.strip()
                if l:
                    samples.append(json.loads(l))
    except Exception as _sft_err:
        logger.warning("讀取個人筆記 SFT JSONL 失敗: %s", _sft_err)
    return samples


class _LazyDriveNotes(list):

    """

    延遲加載個人法學筆記與講義清單，避免每次頁面渲染重新掃描實體雲端硬碟。

    完全委託 @st.cache_data 快取，支援即時快取清理與動態迭代。

    """

    def _get_data(self):
        return load_all_drive_notes()


    def __iter__(self):
        return iter(self._get_data())


    def __len__(self):
        return len(self._get_data())


    def __getitem__(self, idx):
        return self._get_data()[idx]


    def __bool__(self):
        return len(self._get_data()) > 0


    def __contains__(self, item):
        return item in self._get_data()


    def index(self, value, *args):
        return self._get_data().index(value, *args)


    def count(self, value):
        return self._get_data().count(value)


    def __reversed__(self):
        return reversed(self._get_data())


    def copy(self):
        return list(self._get_data())


    def clear(self):
        load_all_drive_notes.clear()


drive_notes = _LazyDriveNotes()

RELEASE_DB_VERSION = "v1.0.1-11991"

RELEASE_DB_URL = "https://github.com/FDfrankie/law-exam-evaluator/releases/download/v1.0.1-11991/judicial_authority.db"

RELEASE_TAG_URL = "https://github.com/FDfrankie/law-exam-evaluator/releases/tag/v1.0.1-11991"

MIN_VALID_DB_SIZE = 120 * 1024 * 1024  # 120MB 閥值（全量釋字813+憲判+萬則判例為 147MB+，小於 120MB 為舊版或殘檔）


_DB_ASSETS_INITIALIZED = False
_DB_ASSETS_LOCK = threading.Lock()


def ensure_database_assets() -> bool:
    """
    檢查實體 SQLite 資料庫是否存在；支援優先自動解壓隨附的 `judicial_exam_core.db.gz`
    或於雲端環境無實體權威庫時，從 GitHub Release 拉取至 PROJECT_ROOT/data/ 目錄。
    使用 threading.Lock 與記憶體標記防止重複執行與併發覆寫。
    """
    global _DB_ASSETS_INITIALIZED
    if _DB_ASSETS_INITIALIZED:
        return True
    with _DB_ASSETS_LOCK:
        if _DB_ASSETS_INITIALIZED:
            return True
        base_dir = Path(__file__).resolve().parent.parent
        data_dir = base_dir.parent / "data" if (base_dir.parent / "data").exists() else base_dir / "data"
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
        db_target = data_dir / "judicial_authority.db"

        # 先嘗試自動解壓隨附之司律精華子庫 (judicial_exam_core.db.gz -> judicial_exam_core.db)
        core_ready = False
        try:
            from config import DATA_DIR as _CFG_DATA_DIR
            core_cands = [
                Path(_CFG_DATA_DIR) / "judicial_exam_core.db",
                base_dir / "data" / "judicial_exam_core.db",
                base_dir.parent / "data" / "judicial_exam_core.db",
                Path(tempfile.gettempdir()) / "judicial_exam_core.db",
            ]
            for cc in core_cands:
                unpacked = MillionJudgmentsSQLiteEngine._unpack_gz_if_needed(cc)
                if unpacked and MillionJudgmentsSQLiteEngine.is_valid_db(unpacked):
                    core_ready = True
                    break
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
        version_file = data_dir / "judicial_authority.version"
        needs_refresh = False
        if db_target.exists():
            try:
                cur_ver = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else ""
                if db_target.stat().st_size < MIN_VALID_DB_SIZE or (version_file.exists() and cur_ver != RELEASE_DB_VERSION):
                    needs_refresh = True
                else:
                    _DB_ASSETS_INITIALIZED = True
                    return True
            except OSError:
                needs_refresh = True

        # 檢查其他常見候選路徑是否存在現成資料庫（避免本機環境重複下載）
        try:
            from config import DATA_DIR
            cands = [
                Path(DATA_DIR) / "judicial_authority.db",
                base_dir / "data" / "judicial_authority.db",
                base_dir.parent / "data" / "judicial_authority.db",
                Path("data/judicial_authority.db"),
            ]
            db_target_resolved = db_target.resolve()
            for c in cands:
                if needs_refresh and c.resolve() == db_target_resolved:
                    continue
                if c.exists() and c.is_file() and c.stat().st_size >= MIN_VALID_DB_SIZE:
                    _DB_ASSETS_INITIALIZED = True
                    return True
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)

        # 若雲端已備妥解壓後之司律精華子庫 (含全量釋字/憲判/判例與精萃裁判)，可立即運作免卡下載
        if core_ready:
            _DB_ASSETS_INITIALIZED = True
            return True

        # 開始自 Release 串流下載至唯一暫存檔，通過校驗後再原子替換（絕不預先刪除既有資料庫）
        download_urls = [
            RELEASE_DB_URL,
            RELEASE_TAG_URL.replace("/releases/tag/", "/releases/download/") + "/judicial_authority.db",
        ]
        for url in download_urls:
            tmp_target = None
            try:
                tmp_fd, tmp_name = tempfile.mkstemp(prefix="judicial_authority_", suffix=".db.tmp", dir=str(data_dir))
                os.close(tmp_fd)
                tmp_target = Path(tmp_name)
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                )
                with urllib.request.urlopen(req, timeout=180) as resp, open(tmp_target, "wb") as f_out:
                    while chunk := resp.read(1024 * 1024):  # 每次讀取 1MB
                        f_out.write(chunk)

                # 驗證檔案大小、SQLite magic header 與 PRAGMA quick_check 後再進行原子替換
                is_valid_sqlite = False
                if tmp_target.exists() and tmp_target.stat().st_size >= MIN_VALID_DB_SIZE:
                    with open(tmp_target, "rb") as chk_f:
                        if chk_f.read(16) == b"SQLite format 3\x00":
                            chk_conn = sqlite3.connect(f"{tmp_target.resolve().as_uri()}?mode=ro", uri=True, timeout=10.0)
                            try:
                                qc_row = chk_conn.execute("PRAGMA quick_check").fetchone()
                                is_valid_sqlite = bool(qc_row and str(qc_row[0]).lower() == "ok")
                            finally:
                                chk_conn.close()
                if is_valid_sqlite:
                    os.replace(tmp_target, db_target)
                    tmp_target = None
                    try:
                        v_fd, v_name = tempfile.mkstemp(prefix="judicial_authority_", suffix=".version.tmp", dir=str(data_dir))
                        os.close(v_fd)
                        v_tmp = Path(v_name)
                        v_tmp.write_text(RELEASE_DB_VERSION, encoding="utf-8")
                        os.replace(v_tmp, version_file)
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)
                    try:
                        st.toast("✅ 權威裁判大庫（釋字 + 憲判 + 經典判例）下載並載入完成！", icon="🎉")
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)
                    _DB_ASSETS_INITIALIZED = True
                    return True
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
            finally:
                if tmp_target is not None:
                    try:
                        tmp_target.unlink(missing_ok=True)
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)
        if core_ready or (db_target.exists() and db_target.stat().st_size >= MIN_VALID_DB_SIZE):
            _DB_ASSETS_INITIALIZED = True
            return True
        return False


def get_db_path() -> str:
    """獲取權威見解與判例資料庫之最優先實體路徑（統一委派 config.get_db_path，消除重複實作）。"""
    from config import get_db_path as _config_get_db_path
    return str(_config_get_db_path())

def get_realtime_database_stats() -> dict:

    """

    動態穿透快取，即時查詢 SQLite 資料庫內的真實判例、憲判裁定與百萬裁判母庫總數。

    全程強制唯讀 URI 連線 (?mode=ro)，零鎖定風險。

    """
    try:
        ensure_database_assets()
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    stats = {
        "total_precedents": 0,
        "total_constitutional": 0,
        "total_authority": 0,
        "total_judgments": 0,
        "db_mode": "core",
        "db_title": "📂 裁判資料庫",
        "is_fallback": True,
        "is_cloud_fallback": True
    }
    try:
        mdb_inf = get_million_db_engine().get_db_info()
        stats["total_judgments"] = int(mdb_inf.get("count", 0) or 0)
        stats["db_mode"] = mdb_inf.get("mode", "empty")
        stats["db_title"] = mdb_inf.get("title", "📂 裁判資料庫")
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    try:
        db_path = get_db_path()
        if os.path.exists(db_path) and os.path.getsize(db_path) > 4096:
            uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
            try:
                cur = conn.cursor()
                # 1. 查詢判例真實筆數
                p_cnt = 0
                try:
                    cur.execute("SELECT COUNT(*) FROM precedents")
                    p_cnt = cur.fetchone()[0] or 0
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)
                if p_cnt > 0:
                    stats["total_precedents"] = p_cnt

                # 2. 查詢憲法裁決與解釋筆數
                auth_cnt = 0
                try:
                    cur.execute("SELECT COUNT(*) FROM authority_records")
                    auth_cnt = cur.fetchone()[0] or 0
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)
                if auth_cnt == 0:
                    try:
                        cur.execute("SELECT COUNT(*) FROM constitutional_orders")
                        auth_cnt = cur.fetchone()[0] or 0
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)
                if auth_cnt > 0:
                    stats["total_constitutional"] = auth_cnt
                stats["is_fallback"] = False
                stats["is_cloud_fallback"] = False
            finally:
                conn.close()
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)


    stats["total_authority"] = stats["total_precedents"] + stats["total_constitutional"]


    # 兼容舊有鍵名與別名
    stats["precedents"] = stats["total_precedents"]
    stats["constitutional_orders"] = stats["total_constitutional"]
    stats["total"] = stats["total_authority"]
    return stats


@st.cache_data(ttl=1800, show_spinner=False)
def get_cached_home_corpus_stats() -> Dict[str, int]:
    """動態彙整首頁儀表板法規、條文與中央部會行政函釋即時筆數（含輕量 JSON 磁碟快取消除 18s 冷啟動）。"""
    import json as _json
    import time as _time
    stats_cache_p = Path(DATA_DIR) / "corpus_stats_cache.json"
    if stats_cache_p.exists():
        try:
            age_s = _time.time() - stats_cache_p.stat().st_mtime
            if age_s < 86400 * 7:
                cached = _json.loads(stats_cache_p.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("laws", 0) > 0 and cached.get("articles", 0) > 0:
                    return {
                        "laws": int(cached.get("laws", 0)),
                        "articles": int(cached.get("articles", 0)),
                        "admin_rulings": int(cached.get("admin_rulings", 0)),
                        "orders_count": int(cached.get("orders_count", 0)),
                    }
        except Exception as _exc:
            logger.debug("corpus_stats_cache read skipped: %s", _exc)

    stats = {"laws": 0, "articles": 0, "admin_rulings": 0, "orders_count": 0}
    try:
        articles, _meta, law_map = load_six_codes_data()
        stats["laws"] = len(law_map) if isinstance(law_map, dict) else 0
        stats["articles"] = len(articles) if isinstance(articles, list) else 0
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    try:
        rulings = get_all_administrative_rulings()
        stats["admin_rulings"] = len(rulings) if isinstance(rulings, (list, dict)) else 0
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    try:
        cre = get_cross_reference_engine()
        if cre:
            cre._ensure_orders_loaded()
            stats["orders_count"] = len(cre._orders_cache or {})
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    if stats["laws"] > 0 and stats["articles"] > 0:
        try:
            stats_cache_p.write_text(_json.dumps(stats, ensure_ascii=False), encoding="utf-8")
        except Exception as _exc:
            logger.debug("corpus_stats_cache write skipped: %s", _exc)
    return stats
