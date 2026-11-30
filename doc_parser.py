"""
文件解析模組：支援 PDF、Word (.docx)、文字檔以及手寫/掃描影像辨識 (Gemini Multimodal OCR)
精確支援打字與手寫體法學筆記、實務講義及試卷影像辨識
"""
from pathlib import Path
from typing import List, Union, Tuple, Optional
import io
from PIL import Image
import pdfplumber
import docx

import logging

from llm_client import LlmCallError, MissingApiKeyError, generate_content

logger = logging.getLogger(__name__)

def ocr_handwritten_images(images: List[Image.Image], prompt_hint: Optional[str] = None) -> str:
    """
    使用 Gemini 多模態神經網路，精確辨識法律手寫筆記、手寫試卷或掃描圖檔之文字、法條與爭點論述。
    :param images: PIL Image 清單
    :param prompt_hint: 額外的提示語（例如指定考科或重點方向）
    :return: 辨識謄錄之完整繁體中文文字
    """
    if not images:
        return ""
        

    prompt = """
你是一位精通台灣法學與繁體中文手寫辨識的專家與權威法學助理。
請仔細辨識這份手寫/掃描筆記/試卷圖片的文字與法學架構：
1. 【逐字逐段精確謄錄】：精準轉錄手寫字跡，包括筆記中的法條（含條項款）、構成要件、權利義務、爭點、實務裁判字號（如最高法院XX台上字第XX號、最高行政法院判決、憲法法庭判決、司法院釋字、大法庭裁定）、學者見解（如王澤鑑、林山田、黃榮堅、陳敏、姜世明等通說有力說）。
2. 【法學結構重現】：保留筆記的大標題、小標題、開標、爭點提示、肯否兩說、折衷說、結論等論理架構。
3. 【模糊修正】：若遇潦草或沾染之手寫字跡，請依據台灣法律專有名詞與上下文法理邏輯合理推敲辨正，並於括號附註。
4. 【重點萃取】：文末請彙整此筆記之【核心法條】、【關鍵爭點】與【重要實務裁判出處】，以利後續客製化命題與測驗。

請直接輸出完整辨識與結構排版之繁體中文法學筆記內容。
"""
    if prompt_hint:
        prompt += f"\n【考生補充提示】：{prompt_hint}\n"

    # 若頁數過多，分批處理（每批最多 4 頁以確保最高辨識解析度）
    batch_size = 4
    results = []

    for i in range(0, len(images), batch_size):
        end_idx = min(i + batch_size, len(images))
        chunk = images[i:end_idx]
        contents = [prompt] + chunk
        try:
            text = generate_content(contents, temperature=0.2)
            if text and text.strip():
                results.append(text.strip())
            else:
                logger.warning("OCR 第 %d~%d 頁回傳空白內容", i + 1, end_idx)
                results.append(f"[第 {i+1}~{end_idx} 頁辨識異常: 模型回傳空白內容]")
        except MissingApiKeyError:
            logger.warning("未配置 GEMINI_API_KEY，無法執行手寫/影像 OCR 辨識")
            return "[提示] 未配置 GEMINI_API_KEY，無法執行手寫/影像 OCR 辨識。"
        except (LlmCallError, Exception) as e:
            logger.warning("OCR 第 %d~%d 頁辨識異常: %s", i + 1, end_idx, e)
            results.append(f"[第 {i+1}~{end_idx} 頁辨識異常: {e}]")

    return "\n\n---\n\n".join(results)

def parse_document(file_bytes: bytes, filename: str, auto_ocr_handwriting: bool = True) -> Tuple[str, List[Image.Image]]:
    """
    解析上傳的檔案。
    :param file_bytes: 檔案二進位資料
    :param filename: 檔案名稱
    :param auto_ocr_handwriting: 若文字提取為空且有圖片，是否自動調用 Gemini 多模態進行手寫/掃描辨識
    :return: (純文字內容, 圖片清單)
    - 若為 docx：解析出文字內容
    - 若為 pdf：嘗試擷取文字，並同時將頁面轉為高解析圖片（供手寫/掃描卷辨識）
    - 若為圖片 (png/jpg/jpeg/webp/bmp)：放入圖片清單，若開啟 auto_ocr 則直接辨識出文字
    """
    if not file_bytes:
        return "", []
    ext = Path(str(filename or "upload")).suffix.lower()
    extracted_text = ""
    images = []

    if ext in [".png", ".jpg", ".jpeg", ".webp", ".bmp"]:
        try:
            img = Image.open(io.BytesIO(file_bytes))
            img.load()
            images.append(img)
        except Exception as img_exc:
            logger.warning("Failed to decode uploaded image %s: %s", filename, img_exc)
            return f"[影像檔解析失敗：{img_exc}]", []
        
    elif ext in [".txt", ".md"]:
        try:
            extracted_text = file_bytes.decode('utf-8')
        except UnicodeDecodeError:
            extracted_text = file_bytes.decode('cp950', errors='ignore')

    elif ext == ".docx":
        doc = docx.Document(io.BytesIO(file_bytes))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for tbl in doc.tables:
            for row in tbl.rows:
                seen_tc = set()
                cells_txt = []
                for c in row.cells:
                    tc_id = id(getattr(c, "_tc", c))
                    if tc_id in seen_tc:
                        continue
                    seen_tc.add(tc_id)
                    ct = c.text.strip()
                    if ct:
                        cells_txt.append(ct)
                row_txt = " | ".join(cells_txt)
                if row_txt:
                    parts.append(row_txt)
        extracted_text = "\n".join(parts)
        
    elif ext == ".pdf":
        # 延遲轉圖（防止大 PDF 吃爆 RAM）：先以純文字萃取各頁，僅在文字量低於門檻且啟用 OCR 時才分頁轉為 150 DPI 影像
        low_text_page_indices: List[int] = []
        pdf_text_parts = []
        total_pages = 0

        try:
            import pypdfium2 as pdfium
            pdf_doc = pdfium.PdfDocument(file_bytes)
            try:
                total_pages = len(pdf_doc)
                for idx in range(total_pages):
                    tp = pdf_doc[idx].get_textpage()
                    try:
                        t = tp.get_text_range().strip()
                    finally:
                        if hasattr(tp, "close"):
                            try:
                                tp.close()
                            except Exception:
                                pass
                    if t:
                        pdf_text_parts.append(t)
                    if len(t) < 80:
                        low_text_page_indices.append(idx)
                extracted_text = "\n\n".join(pdf_text_parts)

                stripped_len = len(extracted_text.strip())
                needs_pdf_ocr = auto_ocr_handwriting and total_pages > 0 and (
                    stripped_len < 60 or (stripped_len / total_pages) < 80 or len(low_text_page_indices) == total_pages
                )
                if needs_pdf_ocr:
                    target_indices = low_text_page_indices if low_text_page_indices else list(range(total_pages))
                    scale_150 = 150.0 / 72.0
                    ocr_chunks = []
                    for b_start in range(0, len(target_indices), 4):
                        batch_imgs = []
                        for idx in target_indices[b_start:b_start + 4]:
                            try:
                                batch_imgs.append(pdf_doc[idx].render(scale=scale_150).to_pil())
                            except Exception as e:
                                logger.warning("PDF page %d render failed: %s", idx + 1, e)
                        if batch_imgs:
                            try:
                                chunk_txt = ocr_handwritten_images(batch_imgs, prompt_hint=f"試卷/筆記檔名：{filename}")
                                if chunk_txt and chunk_txt.strip():
                                    ocr_chunks.append(chunk_txt.strip())
                            finally:
                                for _im in batch_imgs:
                                    try:
                                        _im.close()
                                    except Exception:
                                        pass
                    if ocr_chunks:
                        ocr_joined = "\n\n---\n\n".join(ocr_chunks)
                        extracted_text = f"【數位檢定文字】：\n{extracted_text}\n\n---\n【視覺手寫OCR解析】：\n{ocr_joined}" if len(extracted_text.strip()) > 30 else ocr_joined
            finally:
                try:
                    pdf_doc.close()
                except Exception:
                    pass
        except Exception:
            pdf_text_parts.clear()
            low_text_page_indices.clear()
            extracted_text = ""
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                total_pages = len(pdf.pages)
                for idx, page in enumerate(pdf.pages):
                    t = (page.extract_text() or "").strip()
                    if t:
                        pdf_text_parts.append(t)
                    if len(t) < 80:
                        low_text_page_indices.append(idx)
                extracted_text = "\n\n".join(pdf_text_parts)

                stripped_len = len(extracted_text.strip())
                needs_pdf_ocr = auto_ocr_handwriting and total_pages > 0 and (
                    stripped_len < 60 or (stripped_len / total_pages) < 80 or len(low_text_page_indices) == total_pages
                )
                if needs_pdf_ocr:
                    target_indices = low_text_page_indices if low_text_page_indices else list(range(total_pages))
                    ocr_chunks = []
                    for b_start in range(0, len(target_indices), 4):
                        batch_imgs = []
                        batch_page_objs = []
                        for idx in target_indices[b_start:b_start + 4]:
                            try:
                                page_img_obj = pdf.pages[idx].to_image(resolution=150)
                                batch_page_objs.append(page_img_obj)
                                batch_imgs.append(page_img_obj.original)
                            except Exception as e:
                                logger.warning("PDF page %d render failed: %s", idx + 1, e)
                        try:
                            if batch_imgs:
                                chunk_txt = ocr_handwritten_images(batch_imgs, prompt_hint=f"試卷/筆記檔名：{filename}")
                                if chunk_txt and chunk_txt.strip():
                                    ocr_chunks.append(chunk_txt.strip())
                        finally:
                            for _im in batch_imgs:
                                try:
                                    _im.close()
                                except Exception:
                                    pass
                            for _pobj in batch_page_objs:
                                try:
                                    if hasattr(_pobj, "close"):
                                        _pobj.close()
                                except Exception:
                                    pass
                    if ocr_chunks:
                        ocr_joined = "\n\n---\n\n".join(ocr_chunks)
                        extracted_text = f"【數位檢定文字】：\n{extracted_text}\n\n---\n【視覺手寫OCR解析】：\n{ocr_joined}" if len(extracted_text.strip()) > 30 else ocr_joined

    # 智能判定是否需要手寫/掃描視覺 OCR：
    # 條件 1：完全無數位文字或極短 (< 60 字元) 且有影像頁面
    # 條件 2：平均每頁文字量過低 (< 80 字元/頁)，通常為手寫試卷/掃描講義僅含頁首小標
    needs_ocr = False
    if len(images) > 0:
        stripped_len = len(extracted_text.strip())
        if stripped_len < 60:
            needs_ocr = True
        elif len(images) >= 1 and (stripped_len / len(images)) < 80:
            needs_ocr = True

    if auto_ocr_handwriting and needs_ocr:
        try:
            ocr_text = ocr_handwritten_images(images, prompt_hint=f"試卷/筆記檔名：{filename}")
            if ocr_text.strip():
                if len(extracted_text.strip()) > 30:
                    extracted_text = f"【數位檢定文字】：\n{extracted_text}\n\n---\n【視覺手寫OCR解析】：\n{ocr_text}"
                else:
                    extracted_text = ocr_text
        except Exception as e:
            print(f"[OCR 辨識提示] {e}")

    return extracted_text, images
