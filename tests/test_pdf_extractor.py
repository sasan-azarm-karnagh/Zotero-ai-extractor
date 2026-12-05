from pathlib import Path
import tempfile
import unittest

import pymupdf

from core.pdf_extractor import extract_pdf_to_text, _extract_page_text_reading_order


class PDFExtractorTests(unittest.TestCase):
    def test_extracts_page_labels_and_text(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            pdf_path = root / "sample.pdf"
            doc = pymupdf.open()
            page1 = doc.new_page()
            page1.insert_text((72, 72), "Exposure duration was 21 days.")
            page2 = doc.new_page()
            page2.insert_text((72, 72), "Polystyrene nanoparticles were used.")
            doc.save(pdf_path)
            doc.close()

            result = extract_pdf_to_text(
                pdf_path=pdf_path,
                output_dir=root / "out",
                attachment_key="TESTKEY1",
                article_title="Sample article",
            )
            content = result.output_path.read_text(encoding="utf-8")
            self.assertEqual(result.page_count, 2)
            self.assertIn("PAGE 1", content)
            self.assertIn("PAGE 2", content)
            self.assertIn("21 days", content)
            self.assertIn("Polystyrene nanoparticles", content)

    def test_two_column_page_reads_left_column_before_right_column(self):
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        left_text = (
            "LEFT COLUMN START\n"
            "For the short-term exposure experiment, adult zebrafish were used.\n"
            "The fish were exposed for 72 hours. LEFT COLUMN END."
        )
        right_text = (
            "RIGHT COLUMN START\n"
            "Fluorescence intensities were calculated from a standard curve.\n"
            "RIGHT COLUMN END."
        )
        page.insert_textbox((55, 80, 285, 760), left_text, fontsize=10)
        page.insert_textbox((310, 80, 550, 760), right_text, fontsize=10)

        extracted = _extract_page_text_reading_order(page)
        doc.close()

        self.assertLess(extracted.index("LEFT COLUMN START"), extracted.index("RIGHT COLUMN START"))
        self.assertLess(extracted.index("COLUMN END."), extracted.index("RIGHT COLUMN START"))
        self.assertIn("72 hours", extracted)


if __name__ == "__main__":
    unittest.main()
