import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "sdlc-pdf-intake" / "scripts" / "extract_pdf.py"


def load_extract_module():
    spec = importlib.util.spec_from_file_location("extract_pdf", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_minimal_pdf(pages: list[str], *, compressed: bool = True, page_order: list[int] | None = None) -> bytes:
    """Build a valid multi-page PDF with Helvetica text streams for testing."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder 1
    pages_id = add_obj(b"")  # placeholder 2
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: list[int] = []

    for text in pages:
        lines = text.splitlines() or [""]
        commands = [b"BT /F1 12 Tf 72 720 Td"]
        for idx, line in enumerate(lines):
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1")
            if idx > 0:
                commands.append(b"0 -16 Td")
            commands.append(b"(" + escaped + b") Tj")
        commands.append(b"ET")
        stream_data = b"\n".join(commands)
        if compressed:
            encoded = zlib.compress(stream_data)
            content_body = (
                f"<< /Length {len(encoded)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
                + encoded
                + b"\nendstream"
            )
        else:
            content_body = (
                f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
                + stream_data
                + b"\nendstream"
            )
        content_id = add_obj(content_body)
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    ordered_ids = [page_ids[index] for index in page_order] if page_order is not None else page_ids
    kids = " ".join(f"{pid} 0 R" for pid in ordered_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, body in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


class PdfIntakeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_inspect_and_extract_selected_pages_to_markdown(self):
        pdf = self.root / "spec.pdf"
        pdf.write_bytes(build_minimal_pdf([
            "Title: System Specification\nOverview of requirements.",
            "Page two: Acceptance criteria\n- Must validate inputs (non-null).",
            "Page three: Appendix notes.",
        ]))

        inspect = subprocess.run(
            [sys.executable, str(SCRIPT), "--inspect", str(pdf)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(inspect.returncode, 0, inspect.stderr)
        summary = json.loads(inspect.stdout)
        self.assertEqual(summary["page_count"], 3)
        self.assertEqual(summary["empty_pages"], [])

        out_md = self.root / "intake" / "spec.md"
        extract = subprocess.run(
            [sys.executable, str(SCRIPT), str(pdf), "--pages", "1-2", "--output", str(out_md)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(extract.returncode, 0, extract.stderr)
        meta = json.loads(extract.stdout)
        self.assertEqual(meta["pages"], [1, 2])
        self.assertFalse(meta["truncated"])

        content = out_md.read_text(encoding="utf-8")
        self.assertIn("System Specification", content)
        self.assertIn("Must validate inputs (non-null).", content)
        self.assertNotIn("Appendix notes", content)
        if meta["backend"] != "markitdown":
            self.assertIn("## Page 1", content)
            self.assertIn("## Page 2", content)

    def test_truncates_when_exceeding_max_chars(self):
        pdf = self.root / "long.pdf"
        pdf.write_bytes(build_minimal_pdf(["Line " + ("A" * 80) + "\n" + ("B" * 600)], compressed=False))
        out_md = self.root / "short.md"
        extract = subprocess.run(
            [sys.executable, str(SCRIPT), str(pdf), "--max-chars", "550", "--output", str(out_md)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(extract.returncode, 0, extract.stderr)
        meta = json.loads(extract.stdout)
        self.assertTrue(meta["truncated"])
        self.assertIn("Truncated to stay within the SDLC Team document budget", out_md.read_text(encoding="utf-8"))

    def test_prefers_markitdown_when_available(self):
        module = load_extract_module()
        pdf = self.root / "spec.pdf"
        pdf.write_bytes(build_minimal_pdf(["Fallback line"]))
        out_md = self.root / "markitdown.md"
        with (patch.object(module, "_markitdown_available", return_value=True),
              patch.object(module, "_markitdown_convert", return_value="# Rich Spec\n\n| Col | Val |\n| --- | --- |\n| A | 1 |"),
              patch.object(sys, "argv", ["extract_pdf.py", str(pdf), "--output", str(out_md)])):
            code = module.main()
        self.assertEqual(code, 0)
        text = out_md.read_text(encoding="utf-8")
        self.assertIn("- Extractor: `markitdown`", text)
        self.assertIn("| Col | Val |", text)

    def test_stdlib_page_numbers_follow_the_page_tree(self):
        module = load_extract_module()
        pdf = self.root / "reordered.pdf"
        pdf.write_bytes(build_minimal_pdf(["Second physical page", "First physical page"], page_order=[1, 0]))
        self.assertEqual(module._extract_with_stdlib(pdf), ["First physical page", "Second physical page"])

    def test_markitdown_slices_when_all_pages_are_requested_in_a_different_order(self):
        module = load_extract_module()
        pdf = self.root / "spec.pdf"
        pdf.write_bytes(build_minimal_pdf(["First", "Second"]))
        output = self.root / "reordered.md"
        with (patch.object(module, "_markitdown_available", return_value=True),
              patch.object(module, "_slice_pdf_pages", return_value=True) as slice_pages,
              patch.object(module, "_markitdown_convert", return_value="Second\n\nFirst") as converter,
              patch.object(sys, "argv", ["extract_pdf.py", str(pdf), "--pages", "2,1", "--output", str(output)])):
            self.assertEqual(module.main(), 0)
        source, selected, sliced_pdf = slice_pages.call_args.args
        self.assertEqual(source, pdf.resolve())
        self.assertEqual(selected, [2, 1])
        converter.assert_called_once_with(sliced_pdf)

    def test_output_fits_the_runner_utf8_byte_budget(self):
        module = load_extract_module()
        pdf = self.root / "spec.pdf"
        text = "漢字🚀" * 12_000
        results = [module.format_markdown(pdf, "pypdf", [(1, text)], 58_000),
                   module.format_whole_markdown(pdf, "markitdown", "1", text, 58_000)]
        for markdown, truncated in results:
            self.assertTrue(truncated)
            self.assertIn("Truncated to stay within", markdown)
            self.assertNotIn("\ufffd", markdown)
            self.assertLessEqual(len(markdown.encode("utf-8")), 64_000)

    def test_output_cannot_overwrite_the_source_pdf(self):
        pdf = self.root / "spec.pdf"
        original = build_minimal_pdf(["Preserve the original file"])
        pdf.write_bytes(original)
        result = subprocess.run([sys.executable, str(SCRIPT), str(pdf), "--output", str(pdf)],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("separate from the source", result.stderr)
        self.assertEqual(pdf.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
