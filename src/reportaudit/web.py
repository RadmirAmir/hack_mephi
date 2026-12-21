"""Однопользовательское локальное приложение. Все входные файлы временные."""
from __future__ import annotations

import os
import re
import secrets
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from threading import Lock

from flask import Flask, Response, jsonify, request

from .io.load import SUPPORTED, discover
from .report.fragments import FragmentRenderer
from .report.html_out import render_html_from_dicts, shell
from .runner import run_audit

LIMIT = 250 * 1024**2
MAX_FILES = 160
MAX_UNPACKED = 500 * 1024**2


def _target(root, name):
    path = PurePosixPath(name.replace("\\", "/"))
    if (not path.parts or path.is_absolute() or len(path.parts) > 12
            or any(part in (".", "..") or ":" in part or part.endswith((" ", "."))
                   or re.search(r"[\x00-\x1f]", part)
                   or re.fullmatch(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", part, re.I)
                   for part in path.parts)):
        raise ValueError("Недопустимый путь к файлу в комплекте")
    result = root.joinpath(*path.parts)
    if not result.resolve().is_relative_to(root.resolve()) or result.exists():
        raise ValueError("В комплекте совпали пути или имена файлов")
    result.parent.mkdir(parents=True, exist_ok=True)
    return result


def _receive(root, attachments):
    count = size = 0
    def copy(file, source):
        nonlocal count, size
        count += 1
        if count > MAX_FILES:
            raise ValueError(f"Не более {MAX_FILES} файлов за проверку")
        with file.open("xb") as output:
            while chunk := source.read(1024*1024):
                size += len(chunk)
                if size > MAX_UNPACKED:
                    raise ValueError("После распаковки комплект превышает 500 МБ")
                output.write(chunk)

    for f in attachments:
        filename = f.filename or ""
        if filename.lower().endswith(".zip"):
            with zipfile.ZipFile(f.stream) as archive:
                if len(archive.infolist()) > 1000:
                    raise ValueError("Слишком много элементов архива")
                for item in archive.infolist():
                    if item.is_dir() or item.filename.startswith("__MACOSX/"):
                        continue
                    if Path(item.filename).suffix.lower() not in SUPPORTED:
                        continue
                    if item.flag_bits & 1:
                        raise ValueError("Архив защищён паролем")
                    with archive.open(item) as reader:
                        copy(_target(root, item.filename), reader)
        elif Path(filename).suffix.lower() in SUPPORTED:
            copy(_target(root, filename), f.stream)
    if not count:
        raise ValueError("В комплекте нет поддерживаемых файлов")


def create_app(data="data/raw", examples="examples", demo_report="out/report.html", cache_dir=None):
    app = Flask(__name__, static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=LIMIT + 1024**2, MAX_FORM_PARTS=MAX_FILES+2)
    # MuPDF работает в одном потоке, HTTP-запросы о прогрессе от него не зависят.
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audit")
    jobs = {}
    lock = Lock()

    def update(key, **fields):
        with lock:
            jobs[key].update(fields)

    def run(key, root, tmp):
        try:
            def progress(msg):
                update(key, message=msg)
            # Никогда не сохраняем OCR пользовательских загрузок даже при включённом CLI-кэше.
            cache = cache_dir if tmp is None else ""
            packages, _ = discover(str(root), cache_dir=cache, progress=progress)
            if not packages:
                raise ValueError("Не удалось найти документы для аудита")
            results = []
            for i, p in enumerate(packages, 1):
                if tmp and p.root == str(root):
                    p.package_id = "Мой комплект"
                progress(f"Сверка {i} из {len(packages)} · {p.package_id}")
                if not any(d.kind != "unreadable" for d in p.documents):
                    raise ValueError("Файлы не читаются. Проверьте формат и защиту паролем.")
                results.append(run_audit(p).to_dict())
            progress("Готовим фрагменты и отчёт")
            with FragmentRenderer() as renderer:
                html = render_html_from_dicts(results, renderer)
            update(key, html=html, done=True, finished=time.monotonic())
        except Exception as exc:
            update(key, error=str(exc) if isinstance(exc, ValueError)
                   else f"Обработка прервана ({type(exc).__name__}). Проверьте входные файлы.",
                   finished=time.monotonic())
        finally:
            if tmp:
                tmp.cleanup()

    @app.before_request
    def local():
        if request.host.split(":")[0].lower() not in ("127.0.0.1", "localhost"):
            return jsonify(error="Доступ открыт только на этом компьютере"), 403
        if request.method == "POST" and (request.headers.get("X-Sverka") != "local" or
                request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none")):
            return jsonify(error="Запрос из другого приложения отклонён"), 403
        with lock:
            for k, j in list(jobs.items()):
                if "finished" in j and time.monotonic() - j["finished"] > 3600:
                    del jobs[k]

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.errorhandler(413)
    def too_large(exc):
        return jsonify(error="Превышен лимит размера или числа файлов"), 413

    @app.get("/")
    def index():
        return shell(live=True, demo=Path(demo_report).is_file())

    def live_report(html):
        return Response(html.replace('"live":false,"demo":false}', '"live":true,"demo":false}', 1),
                        content_type="text/html; charset=utf-8")

    @app.get("/demo")
    def demo():
        if Path(demo_report).is_file():
            return live_report(Path(demo_report).read_text("utf8"))
        return "Сначала выполните анализ примера.", 404

    @app.post("/api/check/<mode>")
    def start(mode):
        if mode not in ("demo", "upload", "example", "expenses", "stages"):
            return jsonify(error="Неизвестный режим"), 404
        with lock:
            if any("finished" not in job for job in jobs.values()):
                return jsonify(error="Идёт другая проверка. Дождитесь её завершения."), 409
            if len(jobs) >= 5:
                jobs.pop(next(iter(jobs)))
            key = secrets.token_hex(16)
            jobs[key] = {"message": "Подготовка документов", "done": False}
        tmp = None
        try:
            if mode == "upload":
                tmp = tempfile.TemporaryDirectory(prefix="sverka-")
                root = Path(tmp.name)
                _receive(root, request.files.getlist("file"))
            else:
                root = Path(data if mode == "demo" else examples)
                if mode == "stages":
                    root = root / "Этапы"
                elif mode == "expenses":
                    root = root / "Расходы"
                elif mode == "example" and (root / "Сверка задач").is_dir():
                    root = root / "Сверка задач"
                if not root.is_dir():
                    raise ValueError("Примеры не установлены. Загрузите собственный комплект.")
            worker.submit(run, key, root, tmp)
        except Exception as exc:
            if tmp:
                tmp.cleanup()
            with lock:
                jobs.pop(key, None)
            return jsonify(error=str(exc) if isinstance(exc, ValueError) else "Не удалось прочесть файлы или ZIP"), 400
        return jsonify(id=key), 202

    @app.get("/api/jobs/<key>")
    def status(key):
        with lock:
            if key not in jobs:
                return jsonify(error="Проверка не найдена. Запустите её повторно."), 404
            return jsonify({k: v for k, v in jobs[key].items() if k not in ("html", "finished")})

    @app.get("/reports/<key>")
    def report(key):
        with lock:
            html = jobs.get(key, {}).get("html")
        if not html:
            return "Отчёт пока не готов или срок хранения истёк.", 404
        return live_report(html)

    return app


def serve(args):
    host = "0.0.0.0" if os.environ.get("REPORTAUDIT_CONTAINER") == "1" else "127.0.0.1"
    app = create_app(args.data, args.examples, args.demo_report, cache_dir=args.cache)
    print(f"Откройте http://127.0.0.1:{args.port} в браузере. Для остановки нажмите Ctrl+C.")
    app.run(host=host, port=args.port, debug=False, use_reloader=False, threaded=True)
    return 0
