#!/usr/bin/env python3
"""Extract text/Markdown from a PDF for SDLC Team intake.

Prefers Microsoft MarkItDown (`pip install "markitdown[pdf]"`) for clean
structured Markdown, with automatic fallbacks to PyMuPDF (`fitz`), `pypdf`,
`pdfplumber`, `pdftotext`, and a pure-Python stdlib extractor.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


DEFAULT_MAX_CHARS = 58_000
MAX_DOCUMENT_BYTES = 64_000  # Supporting-document byte limit in the runner.


def _markitdown_convert(pdf_path: Path) -> str:
    try:
        from markitdown import MarkItDown  # type: ignore
    except ImportError:
        exe = shutil.which("markitdown")
        if not exe:
            raise ImportError("markitdown not installed")
        result = subprocess.run(
            [exe, str(pdf_path)],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=120,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or "markitdown CLI failed")
        return result.stdout.decode("utf-8", "replace").strip()
    converter = MarkItDown()
    converted = converter.convert(str(pdf_path))
    text = getattr(converted, "markdown", None) or getattr(converted, "text_content", "")
    return (text or "").strip()


def _markitdown_available() -> bool:
    try:
        import markitdown  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return bool(shutil.which("markitdown"))


def _slice_pdf_pages(pdf_path: Path, page_numbers: list[int], dest: Path) -> bool:
    try:
        from pypdf import PdfReader, PdfWriter  # type: ignore
    except ImportError:
        try:
            from PyPDF2 import PdfReader, PdfWriter  # type: ignore
        except ImportError:
            return False
    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()
    for num in page_numbers:
        writer.add_page(reader.pages[num - 1])
    with dest.open("wb") as stream:
        writer.write(stream)
    return True


def parse_page_spec(spec: str, total_pages: int) -> list[int]:
    if not spec or spec.strip().lower() == "all":
        return list(range(1, total_pages + 1))
    pages: list[int] = []
    seen: set[int] = set()
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start_s, sep, end_s = token.partition("-")
            if not sep or not start_s.isdigit() or not end_s.isdigit():
                raise ValueError(f"Invalid page range: {token!r}")
            start, end = int(start_s), int(end_s)
            if start < 1 or end < start or end > total_pages:
                raise ValueError(f"Page range {token!r} is out of bounds (1..{total_pages})")
            chunk = range(start, end + 1)
        else:
            if not token.isdigit():
                raise ValueError(f"Invalid page number: {token!r}")
            num = int(token)
            if num < 1 or num > total_pages:
                raise ValueError(f"Page {num} is out of bounds (1..{total_pages})")
            chunk = [num]
        for page in chunk:
            if page not in seen:
                seen.add(page)
                pages.append(page)
    if not pages:
        raise ValueError("Page selection matched no pages")
    return pages


def _extract_with_fitz(pdf_path: Path) -> list[str]:
    import fitz  # type: ignore

    pages: list[str] = []
    with fitz.open(str(pdf_path)) as doc:
        for page in doc:
            pages.append((page.get_text("text") or "").strip())
    return pages


def _extract_with_pypdf(pdf_path: Path) -> list[str]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        from PyPDF2 import PdfReader  # type: ignore

    reader = PdfReader(str(pdf_path))
    return [(page.extract_text() or "").strip() for page in reader.pages]


def _extract_with_pdfplumber(pdf_path: Path) -> list[str]:
    import pdfplumber  # type: ignore

    pages: list[str] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            pages.append((page.extract_text() or "").strip())
    return pages


def _extract_with_pdftotext(pdf_path: Path) -> list[str]:
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext not found")
    result = subprocess.run(
        [exe, "-enc", "UTF-8", str(pdf_path), "-"],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or "pdftotext failed")
    text = result.stdout.decode("utf-8", "replace")
    parts = text.split("\f")
    if parts and not parts[-1].strip():
        parts.pop()
    return [part.strip() for part in parts]


def _unescape_pdf_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == 0x5C and i + 1 < n:  # backslash
            nxt = raw[i + 1]
            mapping = {
                ord("n"): 0x0A,
                ord("r"): 0x0D,
                ord("t"): 0x09,
                ord("b"): 0x08,
                ord("f"): 0x0C,
                ord("("): ord("("),
                ord(")"): ord(")"),
                ord("\\"): ord("\\"),
            }
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
            elif nxt in (0x0A, 0x0D):
                i += 2
                if nxt == 0x0D and i < n and raw[i] == 0x0A:
                    i += 1
            elif 0x30 <= nxt <= 0x37:
                oct_digits = raw[i + 1 : i + 4]
                m = re.match(rb"[0-7]{1,3}", oct_digits)
                assert m is not None
                out.append(int(m.group(0), 8) & 0xFF)
                i += 1 + len(m.group(0))
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1", "replace")


def _extract_strings_from_text_block(block: bytes) -> list[str]:
    pieces: list[str] = []
    i = 0
    n = len(block)
    while i < n:
        ch = block[i]
        if ch == ord("("):
            depth = 1
            start = i + 1
            i += 1
            while i < n and depth > 0:
                if block[i] == 0x5C:
                    i += 2
                    continue
                if block[i] == ord("("):
                    depth += 1
                elif block[i] == ord(")"):
                    depth -= 1
                i += 1
            literal = block[start : i - 1]
            pieces.append(_unescape_pdf_literal(literal))
        elif ch == ord("<") and i + 1 < n and block[i + 1] != ord("<"):
            end = block.find(b">", i + 1)
            if end == -1:
                break
            hex_bytes = re.sub(rb"\s+", b"", block[i + 1 : end])
            if len(hex_bytes) % 2 == 1:
                hex_bytes += b"0"
            try:
                decoded = bytes.fromhex(hex_bytes.decode("ascii"))
                if decoded.startswith(b"\xfe\xff"):
                    pieces.append(decoded[2:].decode("utf-16-be", "replace"))
                else:
                    pieces.append(decoded.decode("latin-1", "replace"))
            except ValueError:
                pass
            i = end + 1
        else:
            i += 1
    return pieces


def _extract_text_from_stream(stream: bytes) -> str:
    lines: list[str] = []
    for match in re.finditer(rb"BT\b(.*?)\bET\b", stream, re.DOTALL):
        block = match.group(1)
        # Split loosely on line-moving operators (T*, Td, TD, ') while extracting string operands.
        for segment in re.split(rb"\b(?:T\*|Td|TD)\b", block):
            parts = _extract_strings_from_text_block(segment)
            line = "".join(parts).strip()
            if line:
                lines.append(line)
    return "\n".join(lines).strip()


def _extract_with_stdlib(pdf_path: Path) -> list[str]:
    data = pdf_path.read_bytes()
    if not data.startswith(b"%PDF"):
        raise ValueError(f"{pdf_path} does not appear to be a valid PDF file")

    # Parse indirect objects: "<num> <gen> obj ... endobj"
    objects: dict[tuple[int, int], bytes] = {}
    for match in re.finditer(rb"(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj\b", data, re.DOTALL):
        objects[int(match[1]), int(match[2])] = match[3]

    def decode_stream(obj_body: bytes) -> bytes:
        sm = re.search(rb"stream\r?\n(.*?)\r?\n?endstream", obj_body, re.DOTALL)
        if not sm:
            return b""
        raw_stream = sm.group(1)
        header = obj_body[: sm.start()]
        if b"/FlateDecode" in header:
            try:
                return zlib.decompress(raw_stream)
            except zlib.error:
                return b""
        return raw_stream

    # Page order comes from the catalog, and unsupported trees need a real PDF parser.
    catalogs = [body for body in objects.values() if re.search(rb"/Type\s*/Catalog\b", body)]
    ref = rb"(\d+)\s+(\d+)\s+R\b"
    root = re.search(rb"/Pages\s+" + ref, catalogs[0]) if len(catalogs) == 1 else None
    if root is None:
        raise ValueError("The stdlib extractor could not resolve the PDF page tree")
    pending = [(int(root[1]), int(root[2]))]
    visited = set()
    pages: list[str] = []
    while pending:
        object_id = pending.pop()
        body = objects.get(object_id)
        if body is None or object_id in visited:
            raise ValueError("The PDF page tree has a missing or repeated object")
        visited.add(object_id)
        if re.search(rb"/Type\s*/Pages\b", body):
            children = re.search(rb"/Kids\s*\[([^\]]*)\]", body)
            if children is None:
                raise ValueError("The stdlib extractor needs an inline PDF page tree")
            pending.extend(reversed([(int(num), int(gen)) for num, gen in re.findall(ref, children[1])]))
            continue
        if not re.search(rb"/Type\s*/Page\b", body):
            raise ValueError("The PDF page tree contains an unrecognized object")
        array_match = re.search(rb"/Contents\s*\[(.*?)\]", body, re.DOTALL)
        single_match = re.search(rb"/Contents\s+" + ref, body)
        if array_match:
            content_refs = [(int(num), int(gen)) for num, gen in re.findall(ref, array_match[1])]
        elif single_match:
            content_refs = [(int(single_match[1]), int(single_match[2]))]
        else:
            content_refs = []
        chunks = []
        for content_id in content_refs:
            if content_id in objects:
                extracted = _extract_text_from_stream(decode_stream(objects[content_id]))
                if extracted:
                    chunks.append(extracted)
        pages.append("\n\n".join(chunks).strip())
    return pages


def extract_pages(pdf_path: Path) -> tuple[str, list[str]]:
    backends = (
        ("pymupdf", _extract_with_fitz),
        ("pypdf", _extract_with_pypdf),
        ("pdfplumber", _extract_with_pdfplumber),
        ("pdftotext", _extract_with_pdftotext),
        ("stdlib-fallback", _extract_with_stdlib),
    )
    last_error: Exception | None = None
    for name, fn in backends:
        try:
            pages = fn(pdf_path)
            if pages:
                return name, pages
        except ImportError:
            continue
        except Exception as error:  # noqa: BLE001
            last_error = error
            continue
    raise RuntimeError(
        f"Could not extract text from {pdf_path}. "
        f"Install pypdf (`python -m pip install pypdf`) or pymupdf for full PDF support. "
        f"Last error: {last_error}"
    )


def limit_markdown(output: str, max_chars: int) -> tuple[str, bool]:
    if len(output) <= max_chars and len(output.encode("utf-8")) <= MAX_DOCUMENT_BYTES:
        return output, False
    notice = "\n\n_[Truncated to stay within the SDLC Team document budget.]_\n"
    prefix = output[:max_chars - len(notice)].encode("utf-8")[:MAX_DOCUMENT_BYTES - len(notice.encode("utf-8"))]
    return prefix.decode("utf-8", "ignore").rstrip() + notice, True


def format_markdown(pdf_path: Path, backend: str, selected: list[tuple[int, str]], max_chars: int) -> tuple[str, bool]:
    header = [
        f"# Extracted PDF: {pdf_path.name}",
        "",
        f"- Source: `{pdf_path.name}`",
        f"- Extractor: `{backend}`",
        f"- Pages included: {', '.join(str(num) for num, _ in selected)}",
        "",
    ]
    output = "\n".join(header)
    for page_num, text in selected:
        body = text.strip() or "_(No extractable text on this page — check for scanned images, charts, or embedded fonts.)_"
        output += f"## Page {page_num}\n\n{body}\n\n"
        limited, truncated = limit_markdown(output, max_chars)
        if truncated:
            return limited, True
    return limit_markdown(output.rstrip() + "\n", max_chars)


def format_whole_markdown(pdf_path: Path, backend: str, pages_label: str, body: str, max_chars: int) -> tuple[str, bool]:
    header = [
        f"# Extracted PDF: {pdf_path.name}",
        "",
        f"- Source: `{pdf_path.name}`",
        f"- Extractor: `{backend}`",
        f"- Pages included: {pages_label}",
        "",
    ]
    output = "\n".join(header) + body.strip() + "\n"
    return limit_markdown(output, max_chars)


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract UTF-8 Markdown from a PDF for SDLC Team intake")
    parser.add_argument("pdf", type=Path, help="Path to the input PDF file")
    parser.add_argument("--inspect", action="store_true", help="Print JSON summary (page count and per-page char counts)")
    parser.add_argument("--pages", default="all", help="Pages to extract, e.g. '1-3,5' or 'all'")
    parser.add_argument("--output", type=Path, help="Write extracted Markdown to this UTF-8 file (otherwise stdout)")
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS,
                        help=f"Maximum characters in output Markdown (default: {DEFAULT_MAX_CHARS})")
    args = parser.parse_args()

    pdf_path = args.pdf.resolve()
    if not pdf_path.is_file():
        print(f"PDF file not found: {pdf_path}", file=sys.stderr)
        return 2
    if args.output and args.output.exists() and args.output.samefile(pdf_path):
        print("Choose an output file separate from the source PDF.", file=sys.stderr)
        return 2
    if args.max_chars < 500 or args.max_chars > 120_000:
        print("--max-chars must be between 500 and 120000", file=sys.stderr)
        return 2

    has_markitdown = _markitdown_available()
    try:
        backend, pages = extract_pages(pdf_path)
    except RuntimeError as error:
        if has_markitdown and not args.inspect and args.pages.strip().lower() == "all":
            backend, pages = "markitdown", []
        else:
            print(str(error), file=sys.stderr)
            return 2

    total_chars = sum(len(text) for text in pages)
    empty_pages = [i + 1 for i, text in enumerate(pages) if not text.strip()]
    if args.inspect:
        summary = {
            "file": pdf_path.name,
            "size_bytes": pdf_path.stat().st_size,
            "backend": backend,
            "markitdown_available": has_markitdown,
            "page_count": len(pages),
            "total_chars": total_chars,
            "empty_pages": empty_pages,
            "pages": [{"page": i + 1, "chars": len(text)} for i, text in enumerate(pages)],
        }
        if not has_markitdown and backend == "stdlib-fallback":
            summary["note"] = (
                "Used stdlib fallback extractor. Install Microsoft MarkItDown "
                "(`python -m pip install \"markitdown[pdf]\"`) for best Markdown, tables, and complex fonts."
            )
        print(json.dumps(summary, indent=2))
        return 0

    chosen_nums = list(range(1, len(pages) + 1)) if pages else []
    if pages:
        try:
            chosen_nums = parse_page_spec(args.pages, len(pages))
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 2

    markdown = ""
    truncated = False
    used_backend = backend
    empty_selected: list[int] = []

    if has_markitdown:
        try:
            if chosen_nums == list(range(1, len(pages) + 1)):
                converted = _markitdown_convert(pdf_path)
                if converted:
                    used_backend = "markitdown"
                    label = ", ".join(str(n) for n in chosen_nums) if chosen_nums else "all"
                    markdown, truncated = format_whole_markdown(pdf_path, used_backend, label, converted, args.max_chars)
            else:
                with tempfile.TemporaryDirectory(prefix="sdlc-pdf-slice-") as tmp:
                    sliced = Path(tmp) / pdf_path.name
                    if _slice_pdf_pages(pdf_path, chosen_nums, sliced):
                        converted = _markitdown_convert(sliced)
                        if converted:
                            used_backend = "markitdown"
                            label = ", ".join(str(n) for n in chosen_nums)
                            markdown, truncated = format_whole_markdown(pdf_path, used_backend, label, converted, args.max_chars)
        except Exception:  # noqa: BLE001
            markdown = ""

    if not markdown:
        selected = [(num, pages[num - 1]) for num in chosen_nums]
        if all(not text.strip() for _, text in selected):
            print(
                f"No extractable text found in selected pages of {pdf_path.name} (backend: {backend}). "
                'Install Microsoft MarkItDown (`python -m pip install "markitdown[pdf]"`) or check if the PDF is scanned.',
                file=sys.stderr,
            )
            return 2
        markdown, truncated = format_markdown(pdf_path, used_backend, selected, args.max_chars)
        empty_selected = [num for num, text in selected if not text.strip()]

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown, encoding="utf-8", newline="\n")
        status = {
            "output": str(args.output.resolve()),
            "backend": used_backend,
            "pages": chosen_nums,
            "chars": len(markdown),
            "truncated": truncated,
            "empty_pages": empty_selected,
        }
        print(json.dumps(status, indent=2))
    else:
        sys.stdout.write(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
