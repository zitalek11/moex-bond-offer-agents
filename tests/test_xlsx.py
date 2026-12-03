"""Excel-oriented xlsx markup."""

from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bond_offer_notices.xlsx_export import write_xlsx  # noqa: E402


class XlsxTests(unittest.TestCase):
    def test_sheet_is_split_into_lines_and_styles_include_gray125(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.xlsx"
            write_xlsx(
                path,
                [("Лист", [["name", "note"], ["Фордевинд", ""], ["", "Z0"]])],
            )
            with zipfile.ZipFile(path) as archive:
                sheet = archive.read("xl/worksheets/sheet1.xml").decode()
                styles = archive.read("xl/styles.xml").decode()
            self.assertGreater(sheet.count("\n"), 5)
            self.assertIn('r="A2"', sheet)
            self.assertIn("Фордевинд", sheet)
            self.assertIn('r="B3"', sheet)
            self.assertNotIn(">Z0</t>", sheet.split('r="B3"')[0])
            self.assertIn('patternType="gray125"', styles)
            root = ET.fromstring(sheet)
            ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            texts = [node.text for node in root.findall(".//m:t", ns)]
            self.assertEqual(texts, ["name", "note", "Фордевинд", "Z0"])


if __name__ == "__main__":
    unittest.main()
