"""Child process for untrusted PDF parsing. It receives bytes, never paths or credentials."""
import io
import json
import logging
import sys


def main():
    logging.disable(logging.CRITICAL)
    if sys.platform != "win32":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(sys.stdin.buffer.read(25 * 1024 * 1024 + 1)), strict=True)
        if reader.is_encrypted:
            print(json.dumps({"error": "PDF_ENCRYPTED"}))
            return
        output = []
        total = 0
        labels = None
        try:
            labels = reader.page_labels
        except Exception:
            pass
        for index, page in enumerate(reader.pages):
            text = (page.extract_text() or "").replace("\x00", " ")
            total += len(text.encode("utf-8"))
            if total > 40 * 1024 * 1024:
                print(json.dumps({"error": "TEXT_TOO_LARGE"}))
                return
            label = labels[index] if labels and len(labels) > index else None
            output.append({"text": text, "printed_label": label})
        print(json.dumps({"pages": output}, ensure_ascii=False))
    except Exception:
        print(json.dumps({"error": "PDF_INVALID"}))


if __name__ == "__main__":
    main()
