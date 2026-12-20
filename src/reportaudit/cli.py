"""Командный интерфейс аудитора отчётности.

Примеры:
    python -m reportaudit analyze data/raw --out out
    python -m reportaudit analyze data/raw --package "Договор 1 / Принятый"
    python -m reportaudit find "data/raw/Договор 1/Принятый" --out out
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .io.load import discover
from .model import Package
from .report.fragments import FragmentRenderer
from .report.html_out import render_html
from .runner import AuditReport, run_audit


def _pick_packages(root: str, name_filter: str | None) -> list[Package]:
    packages, _reference = discover(root, name_filter=name_filter)
    return packages


def _single_package(path: str) -> Package:
    packages = discover(path)[0]
    if len(packages) != 1:
        raise ValueError("Команда find ожидает один комплект. Для нескольких используйте analyze.")
    return packages[0]


def _print_report(report: AuditReport) -> None:
    ctx = report.context
    print("=" * 78)
    print(f"КОМПЛЕКТ: {report.package_id}")
    print(
        f"  документов: {len(ctx.package.documents)}, "
        f"период: {ctx.period.label if ctx.period else '—'}, "
        f"договор: {ctx.contract_number or '—'}"
    )
    if ctx.calc:
        print(
            f"  калькуляция: {len(ctx.calc.items)} позиций, "
            f"итог {ctx.calc.declared_total}, цена договора {ctx.calc.contract_price}"
        )
    if ctx.act:
        print(
            f"  акт: {len(ctx.act.items)} позиций, план {ctx.act.total_plan}, "
            f"факт {ctx.act.total_fact}, НДС {ctx.act.vat}"
        )
    if ctx.fin:
        print(f"  фин. таблица: {len(ctx.fin.rows)} строк, итоги {ctx.fin.total_calc} / {ctx.fin.total_fact}")
    if ctx.inv:
        print(f"  счёт: №{ctx.inv.number} от {ctx.inv.date}, сумма {ctx.inv.amount}")

    print("-" * 78)
    if not report.findings:
        print("Нарушений не найдено.")
    for finding in report.findings:
        print(f"[{finding.finding_id}] {finding.severity.upper():8} ({finding.confidence:.2f}) {finding.title}")
        print(f"    {finding.explanation}")
        for evidence in finding.evidence:
            page = evidence.location or (f"стр. {evidence.page}" if evidence.page else "")
            print(f"    → {evidence.doc_name} {page}: {evidence.quote[:150]}")

    print("-" * 78)
    passed = [c for c in report.checks if c.ok]
    skipped = [c for c in report.checks if c.skipped_reason]
    print(f"Проверок выполнено: {len(report.checks)-len(skipped)}, без замечаний: {len(passed)}, пропущено: {len(skipped)}")
    for check in skipped:
        print(f"    пропуск: {check.check_id} — {check.skipped_reason}")
    print(f"ИТОГО: {len(report.findings)} замечаний ({report.severity_summary()})")


def _vision_session(args: argparse.Namespace):
    """Сессия локальной VLM, если она запрошена и доступна."""
    if not getattr(args, "vlm", False):
        return None
    from .checks.vision import VisionSession
    from .llm.vlm import LocalVLM

    model = getattr(args, "vlm_model", None)
    vlm = LocalVLM(model_dir=model) if model else LocalVLM()
    if not vlm.available:
        print(f"VLM недоступна: веса не найдены ({vlm.model_dir}); проверки изображений будут пропущены")
        return None
    session = VisionSession(vlm, max_pages=getattr(args, "vlm_pages", 40))
    print(f"VLM: {vlm.model_dir}, страниц за прогон: {session.max_pages}")
    return session


def cmd_analyze(args: argparse.Namespace) -> int:
    packages = _pick_packages(args.path, args.package)
    if not packages:
        print("Комплекты не найдены", file=sys.stderr)
        return 2
    os.makedirs(args.out, exist_ok=True)
    all_results = []
    renderer = FragmentRenderer()
    vision = _vision_session(args)
    for package in packages:
        report = run_audit(package, vision=vision)
        _print_report(report)
        payload = report.to_dict()
        all_results.append(payload)
        slug = _slug(package.package_id)
        with open(os.path.join(args.out, f"findings_{slug}.json"), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        if args.html:
            html = render_html(report, renderer)
            with open(os.path.join(args.out, f"report_{slug}.html"), "w", encoding="utf-8") as fh:
                fh.write(html)
    with open(os.path.join(args.out, "findings.json"), "w", encoding="utf-8") as fh:
        json.dump(all_results, fh, ensure_ascii=False, indent=2)
    if args.html:
        with open(os.path.join(args.out, "report.html"), "w", encoding="utf-8") as fh:
            fh.write(render_combined(all_results, renderer))
        if renderer.failures:
            print(f"Не удалось отрисовать фрагментов: {len(renderer.failures)}")
        print(f"\nОтчёт: {os.path.join(args.out, 'report.html')}")
    renderer.close()
    print(f"JSON:  {os.path.join(args.out, 'findings.json')}")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    package = _single_package(args.path)
    vision = _vision_session(args)
    report = run_audit(package, vision=vision)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_report(report)
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    from .eval.runner import print_metrics, run_evaluation

    vision = _vision_session(args)
    metrics = run_evaluation(args.path, args.gold, args.out, vision=vision)
    if vision is not None:
        vision.save()
        print(f"VLM обработала страниц: {vision.processed}")
        if vision.skipped_budget:
            print("Лимит страниц исчерпан: часть проверок изображений пропущена")
    print_metrics(metrics)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    packages, reference = discover(args.path, allow_ocr=False)
    print(f"Комплектов: {len(packages)}")
    for package in packages:
        roles = ", ".join(sorted({d.grouped_as for d in package.documents}))
        print(f"  {package.package_id}: {len(package.documents)} док. ({roles})")
    if reference:
        print(f"Справочные документы: {len(reference)}")
        for doc in reference:
            print(f"  {doc.name} ({doc.page_count} стр.)")
    return 0


def _slug(value: str) -> str:
    import re

    translit = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
        "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
        "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c",
        "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
        "я": "ya",
    }
    lowered = value.lower().replace(" ", "_").replace("/", "_")
    result = "".join(translit.get(ch, ch) for ch in lowered)
    return re.sub(r"[^a-z0-9_\-]+", "", result).strip("_") or "package"


def render_combined(results: list[dict], renderer=None) -> str:
    from .report.html_out import render_html_from_dicts

    return render_html_from_dicts(results, renderer)


def _add_vision_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--vlm",
        action="store_true",
        help="читать скриншоты и сканы локальной VLM (проверка дат на изображениях)",
    )
    parser.add_argument("--vlm-model", default=None, help="каталог с весами VLM")
    parser.add_argument("--vlm-pages", type=int, default=40, help="сколько страниц обработать за прогон")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reportaudit",
        description="AI-аудитор отчётной документации: проверка комплектов документов",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    server = subparsers.add_parser("serve", help="открыть локальный интерфейс проверки")
    server.add_argument("--port", type=int, default=8765)
    server.add_argument("--data", default="data/raw")
    server.add_argument("--examples", default="examples")
    server.add_argument("--demo-report", default="out/report.html")
    server.add_argument("--cache", default=None, help="кэш OCR только для встроенных примеров")
    server.set_defaults(func=cmd_serve)

    analyze = subparsers.add_parser("analyze", help="проверить все комплекты в каталоге")
    analyze.add_argument("path", help="корень с комплектами документов")
    analyze.add_argument("--out", default="out", help="каталог для результатов")
    analyze.add_argument("--package", default=None, help="фильтр по имени комплекта")
    analyze.add_argument("--no-html", dest="html", action="store_false", help="не формировать HTML")
    _add_vision_args(analyze)
    analyze.set_defaults(func=cmd_analyze)

    find = subparsers.add_parser("find", help="проверить один комплект или файл")
    find.add_argument("path")
    find.add_argument("--json", action="store_true", help="напечатать JSON")
    _add_vision_args(find)
    find.set_defaults(func=cmd_find)

    evaluate = subparsers.add_parser("evaluate", help="оценить качество на эталонной разметке")
    evaluate.add_argument("path", help="корень с комплектами")
    evaluate.add_argument("gold", help="docx с эталонной разметкой")
    evaluate.add_argument("--out", default="out", help="каталог для результатов")
    _add_vision_args(evaluate)
    evaluate.set_defaults(func=cmd_evaluate)

    listing = subparsers.add_parser("list", help="показать найденные комплекты")
    listing.add_argument("path")
    listing.set_defaults(func=cmd_list)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError) as exc:
        print(f"Проверка не запущена · {exc}", file=sys.stderr)
        return 2


def cmd_serve(args: argparse.Namespace) -> int:
    from .web import serve
    return serve(args)


if __name__ == "__main__":
    raise SystemExit(main())
