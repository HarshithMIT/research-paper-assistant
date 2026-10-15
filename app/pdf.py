import asyncio
import json
import subprocess
import sys

from .errors import Problem


def probe(content: bytes, timeout: int) -> dict:
    try:
        result = subprocess.run([sys.executable, "-m", "app.pdf_probe"], input=content,
                                capture_output=True, timeout=timeout, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired as exc:
        raise Problem(422, "PDF_TIMEOUT", "PDF validation exceeded its time limit.") from exc
    except (subprocess.CalledProcessError, ValueError) as exc:
        raise Problem(422, "PDF_INVALID", "This PDF could not be read.") from exc


async def validate_pdf(content: bytes, filename: str, media_type: str, settings):
    if not filename.lower().endswith(".pdf") or media_type != "application/pdf":
        raise Problem(415, "FILE_TYPE", "Choose a PDF file.")
    if not content.startswith(b"%PDF-"):
        raise Problem(415, "FILE_TYPE", "The file does not have a PDF signature.")
    result = await asyncio.to_thread(probe, content, settings.parser_timeout)
    if result.get("error"):
        raise Problem(422, result["error"], "Encrypted or malformed PDFs cannot be processed.")
    if result["pages"] < 1:
        raise Problem(422, "PDF_INVALID", "The PDF contains no pages.")
    if result["pages"] > settings.max_pages:
        raise Problem(422, "PAGE_LIMIT", f"PDFs may contain at most {settings.max_pages} pages.")
    return result["pages"]
