"""Формирование HTML-отчёта: самодостаточный файл без внешних ресурсов."""

from __future__ import annotations

import html
import json
from typing import Any

from .fragments import FragmentRenderer

SEVERITY_CLASS = {
    "critical": "sev-critical",
    "high": "sev-high",
    "medium": "sev-medium",
    "low": "sev-low",
    "info": "sev-info",
}

SEVERITY_ORDER = ("critical", "high", "medium", "low", "info")

STYLE = """
:root {
  --bg: #f6f7f9; --card: #ffffff; --ink: #1c2430; --muted: #62707f;
  --line: #e2e6ec; --accent: #1f5eff;
  --critical: #b3261e; --high: #d9480f; --medium: #b8860b; --low: #2f6f4e; --info: #4a5568;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink);
  font: 15px/1.55 -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
.wrap { max-width: 1080px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 26px; margin: 0 0 4px; letter-spacing: -0.01em; }
h2 { font-size: 18px; margin: 36px 0 12px; }
.sub { color: var(--muted); margin: 0 0 24px; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }
.card .num { font-size: 24px; font-weight: 650; }
.card .lbl { color: var(--muted); font-size: 13px; }
.finding { background: var(--card); border: 1px solid var(--line); border-left: 4px solid var(--muted);
  border-radius: 10px; padding: 16px 18px; margin-bottom: 14px; }
.finding.sev-critical { border-left-color: var(--critical); }
.finding.sev-high { border-left-color: var(--high); }
.finding.sev-medium { border-left-color: var(--medium); }
.finding.sev-low { border-left-color: var(--low); }
.finding.sev-info { border-left-color: var(--info); }
.fhead { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; margin-bottom: 6px; }
.fid { font: 600 12px/1 ui-monospace, Consolas, monospace; color: var(--muted); }
.ftitle { font-weight: 600; font-size: 16px; }
.badge { font-size: 12px; padding: 2px 8px; border-radius: 999px; background: #eef1f5; color: var(--muted); }
.badge.sev-critical { background: #fdecea; color: var(--critical); }
.badge.sev-high { background: #fdf0e6; color: var(--high); }
.badge.sev-medium { background: #fdf8e3; color: var(--medium); }
.badge.sev-low { background: #e9f5ee; color: var(--low); }
.explain { margin: 6px 0 12px; }
.ev { border-top: 1px dashed var(--line); padding: 10px 0 0; margin-top: 10px; }
.ev .meta { font-size: 12px; color: var(--muted); margin-bottom: 4px; }
.ev blockquote { margin: 0; padding: 8px 12px; background: #f9fafc; border-radius: 6px;
  font: 13px/1.5 ui-monospace, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
table { width: 100%; border-collapse: collapse; background: var(--card); border-radius: 10px; overflow: hidden; }
th, td { text-align: left; padding: 9px 12px; border-bottom: 1px solid var(--line); font-size: 14px; vertical-align: top; }
th { background: #f0f2f6; font-weight: 600; font-size: 13px; color: var(--muted); }
tr:last-child td { border-bottom: none; }
.status-ok { color: var(--low); }
.status-issues { color: var(--high); }
.status-skipped { color: var(--muted); }
.note { color: var(--muted); font-size: 13px; }
.foot { margin-top: 40px; color: var(--muted); font-size: 12px; border-top: 1px solid var(--line); padding-top: 12px; }
.collapsed { cursor: pointer; }
details summary { cursor: pointer; color: var(--accent); font-size: 14px; margin: 8px 0; }
figure.frag { margin: 8px 0 4px; }
figure.frag img { max-width: 100%; border: 1px solid var(--line); border-radius: 6px; display: block; }
"""


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def _badge(severity: str, label: str) -> str:
    return f'<span class="badge {SEVERITY_CLASS.get(severity, "")}">{_e(label)}</span>'


def _finding_html(finding: dict, renderer: FragmentRenderer | None = None, paths: dict[str, str] | None = None) -> str:
    severity = finding.get("severity", "info")
    parts = [
        f'<article class="finding {SEVERITY_CLASS.get(severity, "")}" id="{_e(finding.get("id"))}">',
        '<div class="fhead">',
        f'<span class="fid">{_e(finding.get("id"))}</span>',
        f'<span class="ftitle">{_e(finding.get("title"))}</span>',
        _badge(severity, finding.get("severity_label", severity)),
        f'<span class="badge">{_e(finding.get("category_label"))}</span>',
        f'<span class="badge">уверенность {float(finding.get("confidence", 0)):.0%}</span>',
        "</div>",
        f'<p class="explain">{_e(finding.get("explanation"))}</p>',
    ]
    evidence = finding.get("evidence") or []
    if evidence:
        parts.append('<div class="ev">')
        for item in evidence:
            page = f" · стр. {item['page']}" if item.get("page") else ""
            label = f" · {item['label']}" if item.get("label") else ""
            parts.append(
                f'<div class="meta">{_e(item.get("doc_name"))}{page}{_e(label)}</div>'
                f'<blockquote>{_e(item.get("quote"))}</blockquote>'
            )
            fragment = _fragment_image(item, renderer, paths)
            if fragment:
                parts.append(fragment)
        parts.append("</div>")
    values = finding.get("values") or {}
    if values:
        pretty = ", ".join(f"{_e(k)}: {_e(v)}" for k, v in values.items())
        parts.append(f'<p class="note">Сравниваемые значения — {pretty}</p>')
    parts.append("</article>")
    return "".join(parts)


def _package_html(data: dict, anchor_prefix: str = "", renderer: FragmentRenderer | None = None) -> str:
    summary = data.get("summary", {})
    counts = summary.get("by_severity", {})
    context = data.get("extracted", {})
    findings = data.get("findings", [])
    checks = data.get("checks", [])

    parts = [
        f'<h2 id="{anchor_prefix}overview">{_e(data.get("package_id"))}</h2>',
        '<div class="cards">',
        f'<div class="card"><div class="num">{summary.get("findings", 0)}</div>'
        f'<div class="lbl">замечаний</div></div>',
    ]
    for severity in SEVERITY_ORDER:
        if counts.get(severity):
            parts.append(
                f'<div class="card"><div class="num">{counts[severity]}</div>'
                f'<div class="lbl">{_e(SEV_LABELS.get(severity, severity))}</div></div>'
            )
    parts.append(
        f'<div class="card"><div class="num">{summary.get("checks_passed", 0)}</div>'
        f'<div class="lbl">проверок без нарушений</div></div>'
        f'<div class="card"><div class="num">{summary.get("checks_skipped", 0)}</div>'
        f'<div class="lbl">проверок невозможно выполнить</div></div>'
        "</div>"
    )

    period = context.get("period") or {}
    parts.append(
        '<p class="note">'
        f'Договор: {_e(context.get("contract_number") or "—")} · '
        f'период: {_e(period.get("label") or "—")} · '
        f'позиций калькуляции: {_e(context.get("calculation_items"))} · '
        f'строк акта: {_e(context.get("act_items"))} · '
        f'строк финансовой таблицы: {_e(context.get("fin_rows"))}'
        "</p>"
    )

    if not findings:
        parts.append('<p class="status-ok">Нарушений не найдено.</p>')
    else:
        parts.append('<h3>Замечания</h3>')
        paths = {d.get("doc_id", ""): d.get("path", "") for d in data.get("documents", [])}
        parts.extend(_finding_html(f, renderer, paths) for f in findings)

    parts.append("<h3>Что проверялось</h3><table><thead><tr>"
                 "<th>Проверка</th><th>Предмет</th><th>Статус</th><th>Комментарий</th>"
                 "</tr></thead><tbody>")
    for check in checks:
        status = check.get("status")
        label = {"ok": "нарушений нет", "issues": "есть замечания", "skipped": "невозможно проверить"}.get(
            status, status
        )
        comment = check.get("skipped_reason") or check.get("note") or ""
        parts.append(
            f'<tr><td>{_e(check.get("check_id"))}</td><td>{_e(check.get("subject"))}</td>'
            f'<td class="status-{_e(status)}">{_e(label)}</td><td>{_e(comment)}</td></tr>'
        )
    parts.append("</tbody></table>")

    documents = data.get("documents", [])
    if documents:
        parts.append("<h3>Документы комплекта</h3><table><thead><tr>"
                     "<th>Документ</th><th>Роль</th><th>Страниц</th><th>OCR</th>"
                     "</tr></thead><tbody>")
        for doc in documents:
            parts.append(
                f'<tr><td>{_e(doc.get("name"))}</td><td>{_e(ROLE_LABELS.get(doc.get("role"), doc.get("role")))}</td>'
                f'<td>{_e(doc.get("pages"))}</td>'
                f'<td>{_e(str(doc.get("ocr_pages")) + " стр." if doc.get("ocr_pages") else "—")}</td></tr>'
            )
        parts.append("</tbody></table>")
    return "".join(parts)


def _fragment_image(
    item: dict, renderer: FragmentRenderer | None, paths: dict[str, str] | None
) -> str:
    """Изображение участка страницы с подсветкой цитируемого фрагмента."""
    if renderer is None or not paths:
        return ""
    path = paths.get(item.get("doc_id", ""))
    if not path:
        return ""
    bbox = item.get("bbox")
    fragment = renderer.render(path, int(item.get("page") or 1), tuple(bbox) if bbox else None)
    if fragment is None:
        return ""
    return (
        f'<figure class="frag"><img src="{fragment.data_uri}" '
        f'alt="Фрагмент документа"></figure>'
    )


SEV_LABELS = {
    "critical": "критичных",
    "high": "высоких",
    "medium": "средних",
    "low": "низких",
    "info": "информационных",
}

ROLE_LABELS = {
    "contract": "Договор с ТЗ и калькуляцией",
    "content_report": "Содержательный отчёт",
    "financial_report": "Финансовый отчёт",
    "act": "Акт сдачи-приёмки",
    "upd": "УПД",
    "invoice": "Счёт на оплату",
}


def render_html_from_dicts(results: list[dict], renderer: FragmentRenderer | None = None) -> str:
    total_findings = sum(len(r.get("findings", [])) for r in results)
    body = []
    for index, data in enumerate(results):
        body.append(
            f'<section id="pack{index}">{_package_html(data, f"pack{index}-", renderer)}</section>'
        )
    return _shell(
        title="Аудит отчётной документации",
        subtitle=f"Комплектов: {len(results)} · замечаний: {total_findings}",
        body="".join(body),
    )


def render_html(report, renderer: FragmentRenderer | None = None) -> str:  # noqa: ANN001
    return render_html_from_dicts([report.to_dict()], renderer)


def _shell(title: str, subtitle: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(title)}</title>
<style>{STYLE}</style>
</head>
<body>
<div class="wrap">
<h1>{_e(title)}</h1>
<p class="sub">{_e(subtitle)}</p>
{body}
<p class="foot">
Отчёт сформирован автоматически локальным инструментом <b>reportaudit</b>.
Система не принимает решения о корректности отчётности: каждое замечание —
сигнал для проверки человеком. Основание каждого замечания указано цитатой и
номером страницы исходного документа.
</p>
</div>
</body>
</html>
"""
