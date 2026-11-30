"""開發者資料健康度與一鍵同步儀表板 (Lazy-loaded view)。"""
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import streamlit as st
from config import DATA_DIR


def _rel_display(path: Path) -> str:
    try:
        return f"{path.parent.name}/{path.name}" if path.parent.name else path.name
    except Exception:
        return path.name


def _file_stat_row(label: str, path: Path, count_sql: str = "") -> dict:
    disp = _rel_display(path)
    if not path.exists():
        return {"項目": label, "路徑": disp, "大小": "不存在", "筆數": "—", "最後更新": "—"}
    stt = path.stat()
    size_mb = f"{stt.st_size / (1024 * 1024):.2f} MB"
    mtime = datetime.fromtimestamp(stt.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    cnt_str = "—"
    if count_sql and path.suffix == ".db":
        try:
            conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
            try:
                if "judgments_meta" in count_sql:
                    tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    tbl = "exam_judgments_meta" if "exam_judgments_meta" in tbls else ("judgments_meta" if "judgments_meta" in tbls else "")
                    if tbl == "judgments_meta":
                        cnt_val = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM judgments_meta").fetchone()[0]
                        cnt_str = f"{int(cnt_val or 0):,}"
                    elif tbl == "exam_judgments_meta":
                        cnt_val = conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM exam_judgments_meta").fetchone()[0]
                        cnt_str = f"{int(cnt_val or 0):,}"
                    else:
                        cnt_str = "0"
                else:
                    cnt_str = f"{conn.execute(count_sql).fetchone()[0]:,}"
            finally:
                conn.close()
        except Exception:
            cnt_str = "讀取失敗"
    return {"項目": label, "路徑": disp, "大小": size_mb, "筆數": cnt_str, "最後更新": mtime}


def render_dev_health_dashboard() -> None:
    """顯示各核心 DB 筆數、最後修改時間，以及一鍵蒸餾 / 萃取 / 測試控制按鈕。"""
    if not st.session_state.get("is_developer_authenticated", False):
        st.error("🔒 【開發者權限不足】此儀表板僅限已驗證之系統開發者使用。")
        return
    st.subheader("🩺 資料健康度與一鍵同步儀表板")
    code_dir = Path(__file__).resolve().parent.parent
    data_dir = Path(DATA_DIR)

    rows = [
        _file_stat_row("權威裁判庫 (judicial_authority.db)", data_dir / "judicial_authority.db", "SELECT COUNT(*) FROM authority_records"),
        _file_stat_row("經典判例表 (precedents)", data_dir / "judicial_authority.db", "SELECT COUNT(*) FROM precedents"),
        _file_stat_row("個人筆記表 (user_notes)", data_dir / "judicial_authority.db", "SELECT COUNT(*) FROM user_notes"),
        _file_stat_row("百萬裁判母庫 (judicial_1m_index.db)", data_dir / "judicial_1m_db" / "judicial_1m_index.db", "SELECT COUNT(*) FROM judgments_meta"),
        _file_stat_row("雲端精華子庫 (judicial_exam_core.db)", data_dir / "judicial_exam_core.db", "SELECT COUNT(*) FROM judgments_meta"),
        _file_stat_row("精華壓縮檔 (data/judicial_exam_core.db.gz)", data_dir / "judicial_exam_core.db.gz"),
        _file_stat_row("精華壓縮檔 (code/data/judicial_exam_core.db.gz)", code_dir / "data" / "judicial_exam_core.db.gz"),
        _file_stat_row("雲端筆記快取 (DATA_DIR)", data_dir / "samsung_notes_cache.json"),
        _file_stat_row("雲端筆記快取 (code/data)", code_dir / "data" / "samsung_notes_cache.json"),
        _file_stat_row("全國法規庫 (ChLaw.json)", data_dir / "national_laws" / "ChLaw.json"),
    ]
    st.table(rows)

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("🔄 增量蒸餾新版 Samsung Notes", use_container_width=True, key="btn_dev_health_distill"):
            with st.spinner("正在執行增量蒸餾與雙路徑同步..."):
                try:
                    import distill_samsung_notes as dsn
                    res = dsn.run_batch_distillation(incremental=True, max_pages=0)
                    sft_path = dsn.export_gemini_sft_chat_jsonl()
                    st.success(f"完成：{res}｜SFT 匯出：{sft_path}")
                except Exception as exc:
                    st.error(f"增量蒸餾失敗：{exc}")
    with c2:
        if st.button("📦 淬鍊新版 60MB 精華子庫", use_container_width=True, key="btn_dev_health_core"):
            with st.spinner("正在執行 export_exam_core_db.py --gzip..."):
                try:
                    from export_exam_core_db import export_exam_core_database
                    out = export_exam_core_database(gzip_output=True)
                    st.success(f"完成：{out}")
                except Exception as exc:
                    st.error(f"精華子庫淬鍊失敗：{exc}")
    with c3:
        if st.button("🧪 執行全套自動化測試", use_container_width=True, key="btn_dev_health_tests"):
            with st.spinner("正在執行 tests/verify_full_app.py..."):
                try:
                    proc = subprocess.run(
                        [sys.executable, "tests/verify_full_app.py"],
                        cwd=str(code_dir),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=300,
                    )
                    if proc.returncode == 0:
                        st.success("全套自動化測試通過！")
                    else:
                        st.error(f"測試結束（returncode={proc.returncode}）")
                    out_txt = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
                    st.code(out_txt[-3000:] if out_txt else "(無輸出)")
                except Exception as exc:
                    st.error(f"測試執行失敗：{exc}")
