"""Upload validation, safe storage and text extraction."""
from __future__ import annotations

import hashlib
import re
import zipfile
from io import BytesIO
from pathlib import Path

from app.config import get_settings

MAGIC = {
    ".pdf": [b"%PDF-"],
    ".docx": [b"PK\x03\x04"],
}


class UploadRejected(ValueError):
    pass


def safe_filename(name: str) -> str:
    name = Path(name).name  # strip any path component
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .") or "upload"
    return name[:120]


def validate_upload(filename: str, data: bytes) -> str:
    """Return the normalized extension or raise UploadRejected."""
    s = get_settings()
    ext = Path(filename).suffix.lower()
    if ext not in s.allowed_upload_ext:
        raise UploadRejected(f"file type {ext or '(none)'} not allowed; use {', '.join(s.allowed_upload_ext)}")
    if len(data) == 0:
        raise UploadRejected("file is empty")
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise UploadRejected(f"file larger than {s.max_upload_mb} MB")
    if ext in MAGIC and not any(data.startswith(m) for m in MAGIC[ext]):
        raise UploadRejected(f"content does not match {ext} format")
    if ext == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(data)) as z:
                names = z.namelist()
                if "word/document.xml" not in names:
                    raise UploadRejected("not a valid Word document")
                if any(n.lower().endswith(("vbaproject.bin",)) for n in names):
                    raise UploadRejected("macro-enabled documents are not accepted")
                if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
                    raise UploadRejected("document expands too large (zip bomb protection)")
        except zipfile.BadZipFile as e:
            raise UploadRejected("corrupt .docx file") from e
    if ext in (".txt", ".md"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                data.decode("cp1252")
            except UnicodeDecodeError as e:
                raise UploadRejected("text file is not UTF-8 / Windows-1252") from e
    return ext


def store_upload(filename: str, data: bytes) -> tuple[Path, str]:
    sha = hashlib.sha256(data).hexdigest()
    dest_dir = get_settings().uploads_dir
    dest = dest_dir / f"{sha[:16]}_{safe_filename(filename)}"
    if not dest.exists():
        dest.write_bytes(data)
    return dest, sha


_MOJIBAKE = re.compile(r"[\xc2-\xf4][\x80-\xbf\u0152-\u2122]{1,3}")


def fix_mojibake(text: str) -> str:
    """Repair UTF-8 text that was decoded as Windows-1252 (e.g. 'â€“' -> '–', 'â€¢' -> '•'), as some PDF
    generators produce. Each suspicious run is repaired only if it decodes cleanly; everything else is kept."""
    if "â€" not in text and "Ã" not in text:
        return text

    def fix(m: re.Match) -> str:
        s = m.group(0)
        try:
            return s.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return s
    return _MOJIBAKE.sub(fix, text)


def extract_text(path: Path) -> tuple[str, str]:
    """Return (text, method). Raises on unreadable files."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = [(p.extract_text() or "") for p in reader.pages]
        text = "\n".join(pages)
        method = "pypdf"
        if len(text.strip()) < 40:
            method = "pypdf_low_text"  # likely scanned; OCR not available locally
    elif ext == ".docx":
        import docx

        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        text, method = "\n".join(parts), "python-docx"
    else:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        method = "plain"
    text = fix_mojibake(text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, method
