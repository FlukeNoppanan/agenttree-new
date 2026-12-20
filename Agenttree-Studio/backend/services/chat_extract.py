"""Isolated document parser with bounded memory, CPU, pages and output."""
import json
from pathlib import Path
import sys
import zipfile
import xml.etree.ElementTree as ET

LIMIT = 16000

def parse(path, suffix):
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted:
            return {"text": "", "status": "unreadable", "truncated": False}
        parts = []
        length = 0
        pages = len(reader.pages)
        for page in reader.pages[:100]:
            value = page.extract_text() or ""
            parts.append(value[:LIMIT + 1 - length])
            length += len(parts[-1]) + 1
            if length > LIMIT:
                break
        text = "\n".join(parts)
        truncated = len(text) > LIMIT or pages > len(parts)
    else:
        with zipfile.ZipFile(path) as archive:
            member = archive.getinfo("word/document.xml")
            if member.file_size > 8_000_000 or member.compress_size == 0:
                raise ValueError("Document XML too large")
            data = archive.read(member)
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise ValueError("XML entities unsupported")
        root = ET.fromstring(data)
        text = "\n".join("".join(node.itertext()) for node in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"))
        truncated = len(text) > LIMIT
    return {"text": text[:LIMIT], "status": "ready" if text.strip() else "no_text", "truncated": truncated}

if __name__ == "__main__":
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
        answer = parse(Path(sys.argv[1]), sys.argv[2])
    except Exception:
        answer = {"text": "", "status": "unreadable", "truncated": False}
    print(json.dumps(answer))
