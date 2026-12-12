"""Запуск аудита комплекта и сборка отчёта."""

from __future__ import annotations

import platform
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import __version__
from .audit import AuditContext, build_context
from .checks.attachments import ALL_ATTACHMENT_CHECKS
from .checks.core import ALL_CHECKS
from .checks.documents import ALL_DOCUMENT_CHECKS
from .checks.primary import ALL_PRIMARY_CHECKS
from .checks.vision import ALL_VISION_CHECKS

ALL_CHECKS = (
    ALL_CHECKS
    + ALL_ATTACHMENT_CHECKS
    + ALL_DOCUMENT_CHECKS
    + ALL_PRIMARY_CHECKS
    + ALL_VISION_CHECKS
)
from .findings import SEVERITY_LABEL, CheckResult, Finding
from .model import Package


@dataclass
class AuditReport:
    """Результат аудита одного комплекта."""

    package_id: str
    context: AuditContext
    findings: list[Finding] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    generated_at: str = ""

    @property
    def ok_count(self) -> int:
        return sum(1 for c in self.checks if c.ok)

    @property
    def skipped_count(self) -> int:
        return sum(1 for c in self.checks if c.skipped_reason)

    def by_severity(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for finding in self.findings:
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
        return counts

    def to_dict(self) -> dict:
        ctx = self.context
        return {
            "package_id": self.package_id,
            "generated_at": self.generated_at,
            "tool": {"name": "reportaudit", "version": __version__},
            "environment": {
                "python": sys.version.split()[0],
                "platform": platform.platform(),
            },
            "documents": [
                {
                    "doc_id": d.doc_id,
                    "name": d.name,
                    "path": d.path,
                    "role": d.grouped_as,
                    "pages": d.page_count,
                    "has_text_layer": all(p.has_text_layer or p.ocr_used for p in d.pages),
                    "ocr_pages": sum(1 for p in d.pages if p.ocr_used),
                }
                for d in ctx.package.documents
            ],
            "extracted": {
                "contract_number": ctx.contract_number,
                "contract_price": str(ctx.contract_price) if ctx.contract_price else None,
                "period": ctx.period.to_dict() if ctx.period else None,
                "calculation_items": len(ctx.calc.items) if ctx.calc else 0,
                "act_items": len(ctx.act.items) if ctx.act else 0,
                "fin_rows": len(ctx.fin.rows) if ctx.fin else 0,
                "invoice_amount": str(ctx.inv.amount) if ctx.inv and ctx.inv.amount else None,
            },
            "summary": {
                "findings": len(self.findings),
                "by_severity": self.by_severity(),
                "checks_passed": self.ok_count,
                "checks_skipped": self.skipped_count,
                "checks_total": len(self.checks),
                "warnings": ctx.warnings,
            },
            "findings": [f.to_dict() for f in self.findings],
            "checks": [
                {
                    "check_id": c.check_id,
                    "subject": c.subject,
                    "status": "skipped" if c.skipped_reason else ("ok" if c.ok else "issues"),
                    "findings": len(c.findings),
                    "note": c.note,
                    "skipped_reason": c.skipped_reason,
                }
                for c in self.checks
            ],
        }

    def severity_summary(self) -> str:
        counts = self.by_severity()
        parts = [
            f"{SEVERITY_LABEL[s]}: {counts[s]}"
            for s in ("critical", "high", "medium", "low", "info")
            if counts.get(s)
        ]
        return ", ".join(parts) if parts else "нарушений не найдено"


def run_audit(package: Package, vision: object | None = None) -> AuditReport:
    """Выполнить все проверки по комплекту.

    `vision` — необязательная сессия локальной VLM: если она передана,
    включаются проверки изображений, иначе они помечаются как невозможные.
    """
    context = build_context(package, vision=vision)
    report = AuditReport(
        package_id=package.package_id,
        context=context,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    for check in ALL_CHECKS:
        try:
            report.checks.append(check(context))
        except Exception as exc:  # проверка не должна ронять весь аудит
            report.checks.append(
                CheckResult(
                    check_id=getattr(check, "__name__", "unknown"),
                    subject="",
                    skipped_reason=f"Ошибка выполнения проверки: {exc}",
                )
            )

    findings: list[Finding] = []
    for check in report.checks:
        findings.extend(check.findings)
    findings.sort(key=lambda f: f.sort_key())
    for index, finding in enumerate(findings, start=1):
        finding.finding_id = f"F-{index:03d}"
    report.findings = findings
    return report
