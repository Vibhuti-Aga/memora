import unittest

import fitz

from knowledge_assistant.services.ingestion import parse_uploaded_file, safe_filename


class FileParsingTests(unittest.TestCase):
    def test_text_file_is_loaded_and_cleaned(self) -> None:
        documents = parse_uploaded_file(b"First line\r\nSecond line  \r\n", "note.txt")
        self.assertEqual(len(documents), 1)
        self.assertEqual(documents[0].page_content, "First line\nSecond line")

    def test_markdown_file_is_loaded(self) -> None:
        documents = parse_uploaded_file(b"# Heading\n\nBody text", "note.md")
        self.assertEqual(documents[0].page_content, "# Heading\n\nBody text")

    def test_pdf_page_is_loaded(self) -> None:
        pdf = fitz.open()
        page = pdf.new_page()
        page.insert_text((72, 72), "PDF page content")
        content = pdf.tobytes()
        pdf.close()
        documents = parse_uploaded_file(content, "note.pdf")
        self.assertEqual(len(documents), 1)
        self.assertIn("PDF page content", documents[0].page_content)
        self.assertEqual(documents[0].metadata["page"], 0)

    def test_unsupported_extension_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "supported types"):
            parse_uploaded_file(b"data", "note.docx")

    def test_filename_path_is_removed(self) -> None:
        self.assertEqual(safe_filename("../../private/note.txt"), "note.txt")


if __name__ == "__main__":
    unittest.main()
