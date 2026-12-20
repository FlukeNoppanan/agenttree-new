"""Private bounded chat uploads. Uploaded documents are data, never executables."""
import csv
import hashlib
import json
import mimetypes
from pathlib import Path
import subprocess
import sys
from backend.core.config import settings

MAX_UPLOAD_BYTES = 50_000_000
MAX_ROOM_BYTES = 500_000_000
MAX_EXCERPT = 16000
MAX_TABLE_PROFILE_BYTES = 4_000_000

def upload_path(identifier):
    from uuid import UUID
    # No caller filename or path participates in the storage location.
    safe = str(UUID(identifier))
    return settings.artifact_store_root.parent / "chat-uploads" / (safe + ".blob")

def upload_read(item):
    return {"id": item.id, "name": item.name, "media_type": item.media_type,
            "size_bytes": item.size_bytes, "extraction_status": item.extraction_status,
            "excerpt_truncated": item.excerpt_truncated, "excerpt_characters": len(item.excerpt)}


def table_profile(path, filename):
    extension = Path(filename).suffix.casefold()
    if extension not in {".csv", ".tsv"} or path.stat().st_size > MAX_TABLE_PROFILE_BYTES:
        return None
    with path.open("rb") as stream:
        bom = stream.read(2)
    encoding = "utf-16" if bom in {b"\xff\xfe", b"\xfe\xff"} else "utf-8-sig"
    try:
        with path.open(encoding=encoding, newline="") as stream:
            rows = csv.reader(stream, delimiter="\t" if extension == ".tsv" else ",", strict=True)
            width = None
            count = uneven = 0
            for row in rows:
                if not row:
                    continue
                if width is None:
                    width = len(row)
                count += 1
                uneven += len(row) != width
            if width:
                return {"records_including_header": count, "first_record_columns": width, "uneven_records": uneven}
    except (csv.Error, OSError, UnicodeError):
        return None
    return None

def extract(path, filename):
    suffix = Path(filename).suffix.lower()
    text_types = {".txt", ".md", ".csv", ".tsv", ".json", ".log", ".py", ".js", ".ts", ".html", ".css", ".yaml", ".yml", ".xml"}
    if suffix in text_types:
        with path.open("rb") as stream:
            data = stream.read(MAX_EXCERPT * 4 + 4)
        try:
            encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            # Incremental decoding tolerates a byte cut inside the final Unicode character.
            import codecs
            value = codecs.getincrementaldecoder(encoding)(errors="strict").decode(data, final=path.stat().st_size == len(data))
            if "\x00" in value:
                return "", "unreadable", False
            return value[:MAX_EXCERPT], "ready" if value.strip() else "no_text", len(value) > MAX_EXCERPT or path.stat().st_size > len(data)
        except UnicodeError:
            return "", "unreadable", False
    if suffix not in {".pdf", ".docx"}:
        return "", "unsupported", False
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("chat_extract.py")), str(path), suffix],
                                capture_output=True, timeout=10, check=True)
        item = json.loads(result.stdout)
        return item["text"], item["status"], item["truncated"]
    except (subprocess.SubprocessError, ValueError, OSError, KeyError):
        return "", "unreadable", False

def checked_path(item):
    path = upload_path(item.id)
    if not path.is_file() or path.stat().st_size != item.size_bytes:
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(256 * 1024):
            digest.update(chunk)
    return path if digest.hexdigest() == item.sha256 else None
