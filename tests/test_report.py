"""Тесты рендера фрагментов отчёта.

Проверяют, что подсветка исходного фрагмента встраивается в HTML как
изображение, а при отсутствии файла отчёт не падает.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reportaudit.report.fragments import FragmentRenderer
from reportaudit.report.html_out import render_html_from_dicts

DATA = ROOT / "data" / "raw"
SAMPLE = DATA / "Договор 1" / "Принятый" / "Акт_сдачи_приемки_2025_ноябрь.pdf"


class FragmentRendererTests(unittest.TestCase):
    def test_renders_fragment_with_highlight(self):
        if not SAMPLE.exists():
            self.skipTest("демонстрационный комплект отсутствует")
        with FragmentRenderer() as renderer:
            fragment = renderer.render(str(SAMPLE), 2, (45.0, 55.0, 780.0, 75.0))
        self.assertIsNotNone(fragment)
        assert fragment is not None
        self.assertTrue(fragment.data_uri.startswith("data:image/"))
        self.assertGreater(fragment.width, 100)

    def test_missing_file_is_reported_not_raised(self):
        with FragmentRenderer() as renderer:
            fragment = renderer.render("нет-такого-файла.pdf", 1, None)
        self.assertIsNone(fragment)
        self.assertTrue(renderer.failures)


class HtmlReportTests(unittest.TestCase):
    def test_report_contains_evidence_image(self):
        if not SAMPLE.exists():
            self.skipTest("демонстрационный комплект отсутствует")
        payload = {
            "package_id": "Тест",
            "summary": {"findings": 1, "by_severity": {"high": 1}, "checks_passed": 0},
            "documents": [
                {"doc_id": "act", "name": SAMPLE.name, "path": str(SAMPLE), "role": "act", "pages": 3}
            ],
            "findings": [
                {
                    "id": "F-001",
                    "check_id": "C05_ACT_TOTAL",
                    "category": "arithmetic",
                    "category_label": "Проверка расчётов",
                    "title": "Тестовое замечание",
                    "severity": "high",
                    "severity_label": "Высокая",
                    "confidence": 0.9,
                    "explanation": "Проверка встраивания фрагмента",
                    "values": {},
                    "evidence": [
                        {
                            "doc_id": "act",
                            "doc_name": SAMPLE.name,
                            "role": "act",
                            "page": 2,
                            "quote": "ВСЕГО",
                            "bbox": [45.0, 55.0, 780.0, 75.0],
                            "label": "итог",
                        }
                    ],
                }
            ],
            "checks": [],
        }
        with FragmentRenderer() as renderer:
            html = render_html_from_dicts([payload], renderer)
        self.assertIn("<figure class=\"frag\">", html)
        self.assertIn("data:image/", html)
        self.assertIn("Тестовое замечание", html)


if __name__ == "__main__":
    unittest.main()
