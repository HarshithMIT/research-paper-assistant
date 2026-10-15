"""Run only as a child process; communicate small JSON results over stdout."""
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
        content = sys.stdin.buffer.read(25 * 1024 * 1024 + 1)
        reader = PdfReader(io.BytesIO(content), strict=True)
        if reader.is_encrypted:
            print(json.dumps({"error": "PDF_ENCRYPTED"}))
        else:
            print(json.dumps({"pages": len(reader.pages)}))
    except Exception:
        print(json.dumps({"error": "PDF_INVALID"}))


if __name__ == "__main__":
    main()
