"""Регрессии на полных комплектах, включая верные и неоднозначные строки."""
import time
from pathlib import Path

import pytest

from reportaudit.io.load import discover
from reportaudit.norm import semantics
from reportaudit.runner import run_audit
from reportaudit.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def check(folder):
    package, = discover(str(folder), allow_ocr=False)[0]
    report = run_audit(package)
    assert not any("Ошибка выполнения" in c.skipped_reason for c in report.checks)
    return report


def stages(folder, second="Б", name="Анализ", hours="3", rate="100", day="10", cost="300"):
    (folder / "Калькуляция.csv").write_text(
        "Код;Работа;Часы;Ставка;Сумма;Срок\n1;Анализ;5;100;500;до 10.02.2026", "utf8")
    (folder / "Отчёт.csv").write_text(
        "Код;Работа;Этап;Часы;Ставка;Сумма;Дата выполнения\n"
        "1;Анализ;А;2;100;200;09.02.2026\n"
        f"1;{name};{second};{hours};{rate};{cost};{day}.02.2026", "utf8")
    return check(folder)


def test_interleaved_groups():
    report = check(ROOT/"examples/Этапы")
    assert len(report.findings) == 2
    assert {f.category: f.values["actual"] for f in report.findings} == {
        "hours_mismatch": "9", "amount_mismatch": "18000"}
    for finding in report.findings:
        assert [e.location for e in finding.evidence] == ["Строка 3", "Строка 3", "Строка 5"]
        assert len({e.doc_id for e in finding.evidence}) == 2
        assert all(e.quote.startswith("А-18") for e in finding.evidence)
    assert len(report.context.tasks.rows) == 6
    assert report.context.tasks.links[0]["totals"] == {"hours": "12", "amount": "24000"}


def test_clean_stages(tmp_path):
    result = stages(tmp_path)
    assert not result.findings
    link, = result.context.tasks.links
    assert len(link["stages"]) == 2
    assert link["deadline"] == "10.02.2026"


@pytest.mark.parametrize("case", [{"second": "А"}, {"second": ""}, {"name": "Настройка"}, {"second": "—"}])
def test_ambiguous_stages_remain_duplicates(tmp_path, case):
    report = stages(tmp_path, **case)
    assert any(f.category == "duplicate" for f in report.findings)
    assert "stages" not in report.context.tasks.links[0]


def test_partial_values_are_not_zero(tmp_path):
    report = stages(tmp_path, hours="", cost="")
    assert not report.findings
    assert len(report.context.tasks.warnings) == 2
    assert report.context.tasks.links[0]["totals"] == {"hours": None, "amount": None}


def test_late_and_inconsistent_stages(tmp_path):
    report = stages(tmp_path, day="11", rate="120")
    assert {f.category for f in report.findings} == {"deadline", "arithmetic", "rate_mismatch"}
    assert any("Ставку" in w for w in report.context.tasks.warnings)


@pytest.mark.parametrize("text", ["номер и дата без телефона", "номер, дата, телефон отсутствует",
                                  "номер, дата. Нет поля «телефон»"])
def test_omitted_field_is_mentioned(tmp_path, text):
    (tmp_path/"ТЗ.txt").write_text("T-1. Выгрузка\nТребование: Поля: номер, дата и телефон", "utf8")
    (tmp_path/"Отчёт.csv").write_text("ID;Работа;Результат\nT-1;Выгрузка;" + text, "utf8")
    f, = check(tmp_path).findings
    assert f.values["expected"] == "телефон"
    assert f.evidence[1].location == "Строка 2"


def test_amount_scale_and_rate(tmp_path):
    (tmp_path/"Калькуляция.csv").write_text(
        "ID;Работа;Часы;Ставка;Сумма, млн руб.\n1;Анализ;125;2 тыс. руб./ч;0,25", "utf8")
    report = check(tmp_path)
    row, = report.context.tasks.rows
    assert row.rate == 2000 and row.amount == 250000
    assert not report.findings


def test_missing_encoder_keeps_rules(tmp_path, monkeypatch):
    def broken():
        raise RuntimeError("ONNX")
    monkeypatch.setattr(semantics, "_runtime", broken)
    report = stages(tmp_path, cost="301")
    assert {f.category for f in report.findings} == {"arithmetic", "amount_mismatch"}
    assert any("RuBERT" in w for w in report.context.tasks.warnings)


def test_feature_trace():
    report = check(ROOT/"examples/Сверка задач")
    link, = (r for r in report.context.tasks.links if r["method"] == "Смысл")
    f = link["features"]
    assert link["similarity"] >= link["threshold"]
    assert not f["conflict"]
    assert abs(link["similarity"] - max(f["lexical"], .8*f["cosine"] + .2*f["lexical"])) <= .0011


def test_web_stages():
    with create_app(examples=ROOT/"examples").test_client() as client:
        start = client.post("/api/check/stages", headers={"X-Sverka": "local"})
        assert start.status_code == 202
        job = start.json["id"]
        for _ in range(200):
            state = client.get("/api/jobs/" + job).json
            assert "error" not in state
            if state["done"]:
                break
            time.sleep(.05)
        html = client.get("/reports/" + job)
        assert html.status_code == 200
        assert "Задачи по этапам" in html.text and '"stages":[' in html.text
        assert "Расходятся часы" in html.text
