"""Тесты сегментации первичных документов финансового отчёта.

Проверяют, что типы страниц определяются по шапке, а не по случайным
упоминаниям в тексте, и что реквизиты (номер, дата, сумма, период)
извлекаются из реальных документов комплекта.
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from reportaudit.extract.primary import (
    ACCOUNTING_NOTE,
    ACT,
    EXPLANATORY,
    INVOICE,
    INVOICE_OFFER,
    PAYMENT_ORDER,
    TIMESHEET,
    classify_page,
    extract_primary,
)
from reportaudit.io.pdf import load_pdf

DATA = ROOT / "data" / "raw"
FIN_ACCEPTED = DATA / "Договор 1" / "Принятый" / "Финансовый отчет CRM ноябрь принятый.pdf"
FIN_ERRORS = DATA / "Договор 1" / "С ошибками" / "Финансовый отчет_CRM за ноябрь.pdf"


class ClassifyTests(unittest.TestCase):
    def test_timesheet_by_form_header(self):
        text = "Унифицированная форма № Т-13 Утверждена Постановлением Госкомстата ... ТАБЕЛЬ учета рабочего времени"
        self.assertEqual(classify_page(text), TIMESHEET)

    def test_payment_order_by_form_code(self):
        text = "0401060 Поступ. в банк плат. ПЛАТЕЖНОЕ ПОРУЧЕНИЕ №336"
        self.assertEqual(classify_page(text), PAYMENT_ORDER)

    def test_accounting_note_wins_over_mentioned_timesheet(self):
        # Справка ссылается на табель, но сама табелем не является.
        text = "Бухгалтерская справка по Заявке №5. Табель рабочего времени от 30.11.25"
        self.assertEqual(classify_page(text), ACCOUNTING_NOTE)

    def test_invoice_wins_over_offer_reference(self):
        text = "Внимание! Оплата данного счета означает согласие. Основание: Счет-оферта № БПСС-004377"
        self.assertEqual(classify_page(text), INVOICE)

    def test_offer_when_no_invoice_marks(self):
        text = "Счет-оферта № БПСС-004377 от 03 июля 2025 г. на оказание услуг Подписки"
        self.assertEqual(classify_page(text), INVOICE_OFFER)


class ExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not FIN_ACCEPTED.exists():
            raise unittest.SkipTest("демонстрационный комплект отсутствует")
        cls.docs = extract_primary(load_pdf(str(FIN_ACCEPTED)))

    def _by_kind(self, kind):
        return [d for d in self.docs if d.kind == kind]

    def test_timesheet_period(self):
        sheets = self._by_kind(TIMESHEET)
        self.assertTrue(sheets)
        period = sheets[0].period
        self.assertIsNotNone(period)
        self.assertEqual((period.start.year, period.start.month), (2025, 11))

    def test_payment_order_number(self):
        orders = self._by_kind(PAYMENT_ORDER)
        numbers = {d.number for d in orders}
        self.assertIn("336", numbers)
        self.assertIn("2309", numbers)

    def test_payment_order_amount(self):
        orders = {d.number: d for d in self._by_kind(PAYMENT_ORDER)}
        self.assertEqual(orders["336"].amount, Decimal("2034699.40"))

    def test_payment_order_service_period(self):
        orders = {d.number: d for d in self._by_kind(PAYMENT_ORDER)}
        self.assertEqual(orders["2309"].period.start.month, 10)

    def test_act_number_date_amount(self):
        acts = self._by_kind(ACT)
        self.assertTrue(acts)
        act = acts[0]
        self.assertEqual(act.number, "10937")
        self.assertEqual(act.doc_date, date(2025, 11, 30))
        self.assertEqual(act.amount, Decimal("180000.00"))

    def test_accounting_note_date(self):
        notes = [d for d in self._by_kind(ACCOUNTING_NOTE) if d.doc_date]
        self.assertTrue(notes)
        self.assertEqual(notes[0].doc_date, date(2025, 12, 29))

    def test_explanatory_letter_exists(self):
        self.assertTrue(self._by_kind(EXPLANATORY))


class ErrorsPackageTests(unittest.TestCase):
    def test_timesheet_for_wrong_month(self):
        if not FIN_ERRORS.exists():
            self.skipTest("комплект с ошибками отсутствует")
        docs = extract_primary(load_pdf(str(FIN_ERRORS)))
        sheets = [d for d in docs if d.kind == TIMESHEET and d.period]
        self.assertTrue(sheets)
        self.assertEqual(sheets[0].period.start.month, 10)

    def test_explanatory_amount(self):
        if not FIN_ERRORS.exists():
            self.skipTest("комплект с ошибками отсутствует")
        docs = extract_primary(load_pdf(str(FIN_ERRORS)))
        letters = [d for d in docs if d.kind == EXPLANATORY and d.amount]
        self.assertTrue(letters)
        self.assertEqual(letters[0].amount, Decimal("176716.94"))


if __name__ == "__main__":
    unittest.main()
