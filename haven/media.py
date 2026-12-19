"""Attachment helpers shared by the server and the chat pipeline (moved out of server.py unchanged)."""
import base64
import functools
import io
import threading
from pathlib import Path
from typing import List

from fastapi import HTTPException
from PIL import Image

TEXT_EXT = {".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".java", ".c", ".cpp", ".sql", ".tex", ".log", ".xml", ".yaml", ".yml"}


def guess_mime(name: str, mime: str) -> str:
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        return "application/pdf"
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext in (".png", ".webp", ".gif", ".heic", ".heif"):
        return "image/" + ext[1:]
    if ext in TEXT_EXT:
        return "text/plain"
    return mime or "application/octet-stream"


def decode_files(files) -> List[dict]:
    out = []
    for f in files or []:
        try:
            data = base64.b64decode(f.get("data", ""))
        except Exception:
            raise HTTPException(400, f"Could not read attachment {f.get('name')}")
        out.append({"name": f.get("name", "file"), "mime": guess_mime(f.get("name", ""), f.get("mime", "")), "data": data})
    return out


def open_image(data: bytes) -> Image.Image:
    """Open and load an image, turned upright by its EXIF orientation (phone photos are stored sideways
    with a rotate flag; dropping the flag on re-save shows them rotated). Animations are returned
    as-is so no frames are lost."""
    from PIL import ImageOps

    im = Image.open(io.BytesIO(data))
    im.load()
    try:
        orient = im.getexif().get(0x0112, 1)
    except Exception:
        orient = 1
    if orient in (None, 1):
        return im
    if im.format == "MPO":  # phone JPEG with a depth/preview frame: the photo is frame 0
        im.seek(0)
    elif getattr(im, "n_frames", 1) > 1:
        return im  # transposing would keep only the first frame of an animation
    return ImageOps.exif_transpose(im)


def normalize_image(data: bytes) -> bytes:
    """Any image (incl. HEIC/WebP) -> JPEG/PNG bytes most models accept."""
    im = open_image(data)
    if max(im.size) > 2000:
        im.thumbnail((2000, 2000))
    buf = io.BytesIO()
    if im.mode in ("RGBA", "LA", "P"):
        im.convert("RGBA").save(buf, "PNG")
    else:
        im.convert("RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue()


def image_mime(data: bytes) -> str:
    return "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"


PDFIUM_LOCK = threading.Lock()


def pdfium_locked(fn):
    """PDFium is not thread-safe (pypdfium2 docs) and tools now run in worker threads: two renders at
    once crashed the whole app (SIGSEGV in a stress run). Every pdfium use holds this one lock."""
    @functools.wraps(fn)
    def run(*a, **kw):
        with PDFIUM_LOCK:
            return fn(*a, **kw)
    return run


@pdfium_locked
def render_pdf_pages(data: bytes, max_pages: int = 4, scale: float = 1.5) -> List[bytes]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    out = []
    for i in range(min(len(doc), max_pages)):
        im = doc[i].render(scale=scale).to_pil().convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        out.append(buf.getvalue())
    doc.close()
    return out
