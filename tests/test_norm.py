"""Тесты разбора русских реквизитов: суммы, даты, номера, числительные."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from reportaudit.norm.dates import find_periods, parse_date, parse_period
from reportaudit.norm.ids import comparable, skeleton
from reportaudit.norm.money import parse_money, parse_qty, vat_from_gross
from reportaudit.norm.numwords import parse_numwords, words_match_amount
from reportaudit.norm.ru import normalize, normalize_with_map


class MoneyTests(unittest.TestCase):
    def test_thousands_with_space(self):
        self.assertEqual(parse_money("250 000,00"), Decimal("250000.00"))

    def test_nbsp_and_thin_space(self):
        self.assertEqual(parse_money("8\u00a0076\u202f500,00"), Decimal("8076500.00"))

    def test_no_separators(self):
        self.assertEqual(parse_money("250000,00"), Decimal("250000.00"))

    def test_dash_decimals(self):
        self.assertEqual(parse_money("123 428-57"), Decimal("123428.57"))
        self.assertEqual(parse_money("123428-57"), Decimal("123428.57"))

    def test_dot_decimals(self):
        self.assertEqual(parse_money("40 660.95"), Decimal("40660.95"))

    def test_dash_is_none(self):
        self.assertIsNone(parse_money("-"))
        self.assertIsNone(parse_money(""))

    def test_qty(self):
        self.assertEqual(parse_qty("10"), Decimal("10"))
        self.assertEqual(parse_qty("1,5"), Decimal("1.5"))
        self.assertIsNone(parse_qty("-"))

    def test_vat(self):
        self.assertEqual(vat_from_gross(Decimal("567000"), Decimal("0.20")), Decimal("94500.00"))


class DateTests(unittest.TestCase):
    def test_numeric(self):
        self.assertEqual(parse_date("12.03.2026"), date(2026, 3, 12))
        self.assertEqual(parse_date("12.03.26"), date(2026, 3, 12))

    def test_words(self):
        self.assertEqual(parse_date("«01» ноября 2025 г."), date(2025, 11, 1))

    def test_range(self):
        period = parse_period("с 01.11.2025 по 30.11.2025")
        self.assertIsNotNone(period)
        self.assertEqual(period.start, date(2025, 11, 1))
        self.assertEqual(period.end, date(2025, 11, 30))

    def test_month_year(self):
        period = parse_period("за ноябрь 2025")
        self.assertIsNotNone(period)
        self.assertEqual((period.start.year, period.start.month), (2025, 11))

    def test_find_periods(self):
        periods = find_periods("Отчетный период с 01.10.2025 по 31.10.2025")
        self.assertTrue(any(p.start == date(2025, 10, 1) for p in periods))


class IdTests(unittest.TestCase):
    def test_skeleton(self):
        self.assertEqual(skeleton("№ К25-174"), "К25174")

    def test_comparable(self):
        self.assertTrue(comparable("К25-174", "К 25-174"))
        self.assertTrue(comparable("К25-174", "25-174"))
        self.assertFalse(comparable("К25-174", "К25-175"))


class NumWordsTests(unittest.TestCase):
    def test_millions(self):
        value = parse_numwords("семь миллионов шестьсот семьдесят одна тысяча пятьсот")
        self.assertEqual(value, Decimal(7_671_500))

    def test_with_kopecks(self):
        value = parse_numwords("шестьсот двенадцать тысяч восемьсот шестнадцать рублей 94 копейки")
        self.assertEqual(value, Decimal("612816.94"))

    def test_match_amount(self):
        self.assertTrue(
            words_match_amount(
                "сто двадцать три тысячи четыреста двадцать восемь рублей 57 копеек",
                Decimal("123428.57"),
            )
        )


class TextTests(unittest.TestCase):
    def test_yo_and_quotes(self):
        self.assertEqual(normalize("«Ёлка»"), '"елка"')

    def test_map_length(self):
        text, mapping = normalize_with_map("Привет   мир")
        self.assertEqual(len(text), len(mapping))
        self.assertEqual(text, "привет мир")


if __name__ == "__main__":
    unittest.main()
