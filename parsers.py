"""
文件格式解析器
"""
import html as html_mod
import re


def _extract_text_from_html(content):
    """从 HTML 提取纯文本"""
    text = re.sub(r'<script[^>]*>.*?</script>', '', content, flags=re.DOTALL)
    text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = html_mod.unescape(text)
    return re.sub(r'\s+', ' ', text).strip()


def _extract_text_from_pdf(filepath):
    """从 PDF 提取文本（需要 PyPDF2 或 pdfplumber）"""
    try:
        import pdfplumber
        text_parts = []
        with pdfplumber.open(filepath) as pdf:
            for page in pdf.pages:
                t = page.extract_text()
                if t:
                    text_parts.append(t)
        return "\n".join(text_parts)
    except ImportError:
        try:
            from PyPDF2 import PdfReader
            reader = PdfReader(filepath)
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except ImportError:
            return "[PDF 解析需要安装 pdfplumber 或 PyPDF2: pip install pdfplumber]"


def _extract_text_from_csv(filepath):
    """从 CSV 提取文本"""
    import csv
    rows = []
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        reader = csv.reader(f)
        for i, row in enumerate(reader):
            rows.append(" | ".join(row))
            if i > 500:
                rows.append(f"... (共 {i}+ 行，已截断)")
                break
    return "\n".join(rows)


def _extract_text_from_excel(filepath):
    """从 Excel 提取文本（需要 openpyxl）"""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
        parts = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            parts.append(f"=== {sheet_name} ===")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                parts.append(" | ".join(str(c) if c is not None else "" for c in row))
                if i > 500:
                    parts.append("... (已截断)")
                    break
        wb.close()
        return "\n".join(parts)
    except ImportError:
        return "[Excel 解析需要安装 openpyxl: pip install openpyxl]"


def _extract_text_from_sqlite(filepath):
    """从 SQLite 数据库提取表结构和数据摘要"""
    import sqlite3
    try:
        conn = sqlite3.connect(filepath)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]
        parts = [f"数据库包含 {len(tables)} 张表: {', '.join(tables)}"]
        for table in tables[:10]:
            cursor.execute(f"SELECT COUNT(*) FROM [{table}]")
            count = cursor.fetchone()[0]
            cursor.execute(f"PRAGMA table_info([{table}])")
            columns = [row[1] for row in cursor.fetchall()]
            parts.append(f"\n=== {table} ({count} 行) ===")
            parts.append(f"字段: {', '.join(columns)}")
            cursor.execute(f"SELECT * FROM [{table}] LIMIT 20")
            rows = cursor.fetchall()
            for row in rows:
                parts.append(" | ".join(str(c) if c is not None else "" for c in row))
            if count > 20:
                parts.append(f"... (仅显示前 20 行，共 {count} 行)")
        conn.close()
        return "\n".join(parts)
    except Exception as e:
        return f"[数据库解析错误] {e}"


def extract_text(filepath, ext):
    """统一入口，根据扩展名分发到对应解析器"""
    import json
    from pathlib import Path

    if ext == ".pdf":
        return _extract_text_from_pdf(str(filepath))
    elif ext in (".html", ".htm"):
        raw = Path(filepath).read_text(encoding="utf-8", errors="replace")
        return _extract_text_from_html(raw)
    elif ext == ".json":
        raw = Path(filepath).read_text(encoding="utf-8", errors="replace")
        data = json.loads(raw)
        if isinstance(data, list):
            return "\n\n".join(
                json.dumps(item, ensure_ascii=False, indent=1) if isinstance(item, dict) else str(item)
                for item in data
            )
        elif isinstance(data, dict):
            return json.dumps(data, ensure_ascii=False, indent=2)
        else:
            return str(data)
    elif ext == ".csv":
        return _extract_text_from_csv(str(filepath))
    elif ext in (".xlsx", ".xls"):
        return _extract_text_from_excel(str(filepath))
    elif ext in (".db", ".sqlite", ".sqlite3"):
        return _extract_text_from_sqlite(str(filepath))
    else:
        # md, txt 等纯文本
        return Path(filepath).read_text(encoding="utf-8", errors="replace")
