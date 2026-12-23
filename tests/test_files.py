import base64
import unittest
from pathlib import Path
from unittest import mock

from anonymizer import files

PDFS = Path(__file__).parent.parent / "bench" / "pdf"


def text_of(data: bytes) -> str:
    return files.to_text({"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                         "data": base64.b64encode(data).decode()}})


class FileTests(unittest.TestCase):
    def test_text_pdf(self):
        self.assertIn("Marco Zanotti", text_of((PDFS / "text.pdf").read_bytes()))

    def test_scan(self):
        self.assertIn("Zanotti", text_of((PDFS / "scan.pdf").read_bytes()))

    def test_bad_files_give_a_notice(self):
        self.assertIn("password-protected", text_of((PDFS / "locked.pdf").read_bytes()))
        self.assertIn("cannot open", text_of(b"%PDF-1.4 broken"))

    def test_one_bad_page_does_not_lose_the_rest(self):
        with mock.patch.object(files, "ocr", side_effect=files.Unreadable("timeout")):
            with self.assertRaises(files.Unreadable):
                files.pdf_text((PDFS / "mixed.pdf").read_bytes(), require_complete=True)
            out = text_of((PDFS / "mixed.pdf").read_bytes() + b"\n% other hash")
        self.assertIn("could not be read", out)
        self.assertIn("Protocollo", out)  # the text layer of the same page


if __name__ == "__main__":
    unittest.main()
