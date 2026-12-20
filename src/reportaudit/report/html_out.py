"""Единый самодостаточный интерфейс отчёта для браузера и локального сервера."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .fragments import FragmentRenderer

ASSETS = Path(__file__).with_name("assets")


def _embedded(value) -> str:
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def render_html_from_dicts(results: list[dict], renderer: FragmentRenderer | None = None) -> str:
    payload = copy.deepcopy(results)
    images = {}
    for pack in payload:
        docs = {d["doc_id"]: d for d in pack["documents"]}
        for finding in pack["findings"]:
            for source in finding["evidence"]:
                doc = docs.get(source["doc_id"], {})
                if (not renderer or not source["page"] or not doc.get("path")
                        or doc.get("kind", "pdf") not in ("pdf", "image")):
                    continue
                fragment = renderer.render(doc["path"], source["page"], source.get("bbox"))
                if fragment:
                    import hashlib
                    ident = hashlib.sha256(fragment.data_uri.encode("ascii")).hexdigest()[:16]
                    images[ident] = fragment.data_uri
                    source["preview"] = ident
        # Не выдаём локальные пути или имена временных каталогов сервера.
        for doc in docs.values():
            doc.pop("path", None)
    return shell(payload, images)


def render_html(report, renderer: FragmentRenderer | None = None) -> str:
    return render_html_from_dicts([report.to_dict()], renderer)


def shell(results=None, images=None, *, live=False, demo=False) -> str:
    template = (ASSETS / "index.html").read_text("utf8")
    data = {"reports": results or [], "images": images or {}, "live": live, "demo": demo}
    return (template.replace("/*STYLE*/", (ASSETS / "app.css").read_text("utf8"))
            .replace("/*SCRIPT*/", (ASSETS / "app.js").read_text("utf8"))
            .replace("/*DATA*/", _embedded(data)))
