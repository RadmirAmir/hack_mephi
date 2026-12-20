"""Положительные и отрицательные примеры вне выданной разметки."""
import json
from pathlib import Path
from decimal import Decimal

import pytest
from docx import Document as WordFile
from openpyxl import Workbook

from reportaudit.io.load import discover
from reportaudit.runner import run_audit
from reportaudit.norm.semantics import Similarity
from reportaudit.norm.dates import parse_date, parse_period

ROOT = Path(__file__).resolve().parents[1]


def audit(root):
    packs = discover(str(root), allow_ocr=False)[0]
    assert len(packs) == 1
    report = run_audit(packs[0])
    assert not any("Ошибка выполнения" in c.skipped_reason for c in report.checks)
    json.dumps(report.to_dict(), ensure_ascii=False)
    for f in report.findings:
        assert f.evidence and all(e.quote and (e.location or e.page) for e in f.evidence)
    return report


def write(folder, name, data):
    (folder/name).write_text(data, "utf8")


def test_example_recalculation_and_scope():
    report = audit(ROOT / "examples/Сверка задач")
    rows = [f for f in report.findings if f.check_id == "T01_PRODUCTS"]
    assert [Decimal(f.values["expected"]) for f in rows] == [24000, 10000]
    total = next(f for f in report.findings if f.check_id == "T02_TOTAL")
    assert Decimal(total.values["row_sum"]) == 247000
    assert Decimal(total.values["expected"]) == 236000
    assert Decimal(total.values["claimed"]) == 240000
    assert {f.category for f in report.findings} == {"arithmetic", "id_mismatch", "deadline", "missing_item",
            "extra_item", "hours_mismatch", "category_mismatch", "content"}
    assert [f.values["expected"] for f in report.findings if f.values.get("field") == "requirements"] == ["телефон"]
    assert sum(f.values.get("field") == "status" for f in report.findings) == 1
    assert len(report.context.tasks.links) == 2
    assert "RuBERT" in report.context.tasks.mode


def test_clean_mixed_documents_with_formula(tmp_path):
    # These files are transient fixtures for the input parser.
    book = Workbook()
    sheet = book.active
    sheet.title = "Калькуляция"
    sheet.append(["Код", "Наименование работы", "Часы", "Стоимость часа", "Стоимость"])
    sheet.append(["WEB-42", "Выгрузка заказов в CSV", 1.5, 1800, "=C2*D2"])
    sheet.append(["WEB-43", "Настройка поиска", 3, 1800, "=C3*D3"])
    sheet.append(["Итого", None, None, None, "=SUM(E2:E3)"])
    book.save(tmp_path/"plan.xlsx")
    doc = WordFile()
    doc.add_paragraph("Техническое задание")
    doc.add_paragraph("Заявка № А-123")
    doc.add_paragraph("WEB-42. Экспорт заказов в CSV")
    doc.add_paragraph("Требование: Обязательные поля: номер, дата, сумма и телефон")
    doc.save(tmp_path/"ТЗ.docx")
    doc = WordFile()
    doc.add_paragraph("Заявка № А-123")
    t = doc.add_table(rows=0, cols=4)
    for data in (["ID", "Задача", "Часы", "Результат"],
                 ["WEB-43", "Настройка поиска", "3", "Поиск работает"],
                 ["WEB-42", "Экспорт заказов в CSV", "1,5", "Выгрузка содержит номер, дату, сумму и телефон"]):
        for c, val in zip(t.add_row().cells, data):
            c.text = val
    doc.save(tmp_path/"Отчет.docx")
    report = audit(tmp_path)
    assert not report.findings
    rows = report.context.tasks.rows
    assert len(rows) == 5
    assert next(r for r in rows if r.role == "calculation").amount == 2700
    assert report.context.tasks.totals[0][1] == 8100
    assert {"Калькуляция!A2:E2", "Таблица 1, строка 3", "Абзац 3"} <= {r.source.location for r in rows}


def test_duplicates_and_anomalies(tmp_path):
    write(tmp_path, "Калькуляция.csv", "№;Работа;Часы;Ставка;Сумма\n1;Анализ;-3;1000;3000\n1;Анализ;3;1000;3000")
    r = audit(tmp_path)
    assert {f.category for f in r.findings} == {"duplicate", "anomaly", "arithmetic"}


def test_false_same_id_and_changed_records(tmp_path):
    write(tmp_path, "Заявка.txt", "Договор № К-135\nЗаявка № 17\nT-1. Выгрузка отчётов в PDF")
    write(tmp_path, "Отчет.txt", "Договор № К-136\nЗаявка № 18\nT-1. Импорт отчётов из PDF")
    r = audit(tmp_path)
    assert sum(f.category == "id_mismatch" for f in r.findings) == 2
    assert any(f.category == "name_mismatch" for f in r.findings)


def test_unreliable_formula_is_not_a_pass(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.append(["Код", "Работа", "Часы", "Ставка", "Стоимость"])
    sheet.append(["M-1", "Обучение", 2, 50, "=VLOOKUP(A1,B1:B2,2)"])
    book.save(tmp_path/"Калькуляция.xlsx")
    r = audit(tmp_path)
    assert any("E2" in w for w in r.to_dict()["summary"]["warnings"])
    assert next(c for c in r.checks if c.check_id == "T01_PRODUCTS").skipped_reason


def test_early_delivery_is_allowed_when_deadline_has_before(tmp_path):
    write(tmp_path, "Заявка.csv", "ID;Наименование;Срок\n1;Анализ;до 10.05.2026")
    write(tmp_path, "Отчёт.csv", "ID;Работа;Дата выполнения\n1;Анализ;08.05.2026")
    assert not audit(tmp_path).findings


@pytest.mark.parametrize("a,b,expected",[
    ("Выгрузка заказов", "Экспорт заказов", True),
    ("Создание формы обратной связи", "Реализована форма для обращений", True),
    ("Восстановление доступа", "Сброс забытого пароля", True),
    ("Отправка уведомлений на электронную почту", "Оповещение по e-mail", True),
    ("Выгрузка заказов в CSV", "Импорт заказов из CSV", False),
    ("Тестирование интерфейса", "Разработка интерфейса", False),
    ("Фильтр по дате", "Фильтр по статусу", False),
    ("Поиск по номеру клиента", "Поиск по фамилии клиента", False),
    ("Экспорт отчёта в PDF", "Экспорт отчёта в CSV", False),
    ("Включить автоплатёж", "Отключить автоплатёж", False),
    ("Настройка резервного копирования", "Восстановление из резервной копии", False),
    ("Поддержка мобильного приложения", "Поддержка веб-сайта", False),
])
def test_distinguishes_near_meanings(a,b,expected):
    assert (Similarity([a,b]).score(a,b) >= .63) == expected


def test_date_ranges():
    assert parse_date("18 мая 2026").isoformat() == "2026-05-18"
    assert parse_period("01.03.2025 – 31.03.2025").end.day == 31
