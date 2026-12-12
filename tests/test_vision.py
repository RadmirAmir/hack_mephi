"""Тесты разбора ответов VLM и отбора страниц для распознавания.

Модель в тестах не запускается: проверяется логика вокруг неё — разбор
ответа, отбор страниц и фильтры правдоподобия. Это позволяет тестировать
конвейер без загрузки нескольких гигабайт весов.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reportaudit.checks.vision import PageReading, VisionSession, _parse_dates, _parse_months, candidate_pages
from reportaudit.io.pdf import load_pdf
from reportaudit.llm.vlm import LocalVLM, _extract_json

DATA = ROOT / "data" / "raw"
SCANNED = DATA / "Договор 1" / "С ошибками" / "Содержательный отчет ноябрь.pdf"


class AnswerParsingTests(unittest.TestCase):
    def test_json_in_markdown_fence(self):
        answer = '```json\n{"dates": ["01.10.2025"], "months": ["октябрь 2025"], "amounts": []}\n```'
        data = _extract_json(answer)
        self.assertIsNotNone(data)
        assert data is not None
        self.assertEqual(data["dates"], ["01.10.2025"])

    def test_json_with_surrounding_text(self):
        answer = 'Вот результат: {"dates": ["31.10.2025"], "months": [], "amounts": []} — готово.'
        data = _extract_json(answer)
        self.assertEqual(data["dates"], ["31.10.2025"])

    def test_broken_json_returns_none(self):
        self.assertIsNone(_extract_json("даты не найдены"))


class FactsParsingTests(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(
            _parse_dates(["01.10.2025", "31.10.2025", "мусор"]),
            [date(2025, 10, 1), date(2025, 10, 31)],
        )

    def test_months(self):
        self.assertEqual(_parse_months(["октябрь 2025"]), [(2025, 10)])
        self.assertEqual(_parse_months(["ноябрь 2023"]), [(2023, 11)])

    def test_facts_from_answer(self):
        vlm = LocalVLM(model_dir=str(ROOT / "нет-такой-папки"))
        facts = vlm._facts_from_answer('{"dates": ["01.11.2025"], "months": ["ноябрь 2025"], "amounts": []}')
        self.assertTrue(facts.ok)
        self.assertEqual(facts.dates, ["01.11.2025"])

    def test_model_unavailable_without_weights(self):
        vlm = LocalVLM(model_dir=str(ROOT / "нет-такой-папки"))
        self.assertFalse(vlm.available)
        self.assertFalse(vlm.load())


class CandidatePagesTests(unittest.TestCase):
    def test_scanned_report_has_candidates(self):
        if not SCANNED.exists():
            self.skipTest("демонстрационный комплект отсутствует")
        doc = load_pdf(str(SCANNED))
        pages = candidate_pages(doc, limit=20)
        self.assertGreater(len(pages), 5)
        self.assertNotIn(1, pages)

    def test_text_page_with_dates_is_not_candidate(self):
        path = DATA / "Договор 1" / "Принятый" / "Финансовый отчет CRM ноябрь принятый.pdf"
        if not path.exists():
            self.skipTest("демонстрационный комплект отсутствует")
        doc = load_pdf(str(path))
        pages = candidate_pages(doc, limit=50)
        # Страница с финансовой таблицей содержит даты в тексте — читать её зрением не нужно.
        self.assertNotIn(2, pages)


class SessionCacheTests(unittest.TestCase):
    def test_cache_roundtrip(self):
        import tempfile

        class FakeVLM:
            model_dir = "fake"
            available = True

            def load(self):
                return True

            def read_image(self, _bytes):
                from reportaudit.llm.vlm import VisionFacts

                return VisionFacts(dates=["01.10.2025"], months=["октябрь 2025"], ok=True)

        if not SCANNED.exists():
            self.skipTest("демонстрационный комплект отсутствует")
        doc = load_pdf(str(SCANNED))
        with tempfile.TemporaryDirectory() as tmp:
            cache = str(Path(tmp) / "cache.json")
            session = VisionSession(FakeVLM(), cache_path=cache, max_pages=3)
            first = session.read(doc, 3)
            self.assertIsNotNone(first)
            self.assertEqual(session.processed, 1)
            session.save()

            second_session = VisionSession(FakeVLM(), cache_path=cache, max_pages=3)
            again = second_session.read(doc, 3)
            self.assertIsNotNone(again)
            self.assertEqual(second_session.processed, 0)  # взято из кэша

    def test_page_reading_roundtrip(self):
        reading = PageReading(page=3, dates=["01.10.2025"], months=["октябрь 2025"], amounts=[])
        self.assertEqual(PageReading.from_dict(reading.to_dict()).page, 3)


if __name__ == "__main__":
    unittest.main()
