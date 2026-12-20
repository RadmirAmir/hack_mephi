# Сверка

Локальный ИИ-аудитор отчётности подрядчиков. Загрузите договор и отчёты или комплект из заявки, калькуляции, ТЗ и результатов. Приложение покажет расхождения, исходные фрагменты и вопросы, которые стоит задать исполнителю. Решение о приёмке остаётся за специалистом.

**[Результаты работы](docs/RESULTS.md) · [Как устроен аудитор и почему выбраны эти решения](docs/ARCHITECTURE.md) · [Замечания JSON](out/findings.json) · [Оценка по пунктам](out/evaluation.json)**

**Материалы к защите:** [итоговый отчёт](docs/defense/Сверка_итоговый_отчет.pdf) ([DOCX](docs/defense/Сверка_итоговый_отчет.docx)) · [презентация](docs/defense/Сверка_презентация.pdf) ([PPTX](docs/defense/Сверка_презентация.pptx)) · [доп. презентация по архитектуре](docs/defense/Сверка_архитектура.pdf) ([PPTX](docs/defense/Сверка_архитектура.pptx)) · [демонстрация](docs/defense/Сверка_демо.mp4) · [список и статус материалов](docs/SUBMISSION.md)

## Посмотреть без установки

Скачайте репозиторий, распакуйте его и откройте [out/report.html](out/report.html) в браузере. На GitHub файл отображается как исходный код. В локальной копии интерфейс работает без сервера и интернета. Введите «объём в акте», откройте фрагмент, оставьте комментарий и сохраните HTML через «Экспорт». Для проверки задач и чеков есть [другой готовый отчёт](out/examples/report.html).

## Проверить свои документы

Проверено на Windows и Python 3.12. В корне проекта выполните в PowerShell один раз с доступом к PyPI.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt
```

Затем запустите локальный сервер. Языковые данные OCR и модель RuBERT входят в репозиторий.

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m reportaudit serve
```

Откройте [127.0.0.1:8765](http://127.0.0.1:8765). Загрузите файлы, папку или ZIP и нажмите «Запустить проверку». Кнопки «Часы и ставки» и «Расходы и чеки» запускают учебные примеры. Для остановки нажмите Ctrl+C. В Linux и macOS используйте `.venv/bin/python` и `export PYTHONPATH=src`.

Для установки на компьютере без интернета заранее подготовьте каталог пакетов на машине с такой же ОС, архитектурой и Python 3.12. Скопируйте каталог вместе с репозиторием.

```powershell
python -m pip download --only-binary=:all: -r requirements.txt -c constraints.txt -d wheelhouse
.\.venv\Scripts\python.exe -m pip install --no-index --find-links wheelhouse -r requirements.txt -c constraints.txt
```

## Входные данные

- Один период на папку. Для расчёта с общим договором передайте каталог над вариантами. Подкаталоги «Чеки» и «Приложения» подходят для подтверждений.
- Файлы PDF, DOCX, XLSX, CSV, TSV, TXT, MD, PNG, JPEG и TIFF. Дайте файлам понятные роли, например «Заявка», «ТЗ», «Калькуляция», «Отчёт» или «Реестр расходов». Для ZIP используйте веб-интерфейс.
- [Образец задач](examples/Сверка%20задач) содержит названия колонок и ставки в тысячах рублей. [Реестр расходов](examples/Расходы) содержит имена чеков. Для PDF проверяйте распознанные роли, качество сканов и причины пропуска правил.
- Веб-загрузка до 250 МБ, 160 файлов и 500 МБ после распаковки. Сохраните решения через экспорт до перезагрузки страницы. Отчёт содержит внутренние сведения и цитаты.

## Воспроизведение

В новом терминале снова задайте `PYTHONPATH`. Команда `analyze` создаёт HTML и JSON, `evaluate` дополнительно сопоставляет замечания с комментариями экспертов. Свои результаты пишите в отдельную папку.

```powershell
$env:PYTHONPATH = "src"
$py = ".\.venv\Scripts\python.exe"
& $py -m reportaudit analyze examples --out work/examples
& $py -m reportaudit analyze data/raw --out work/audit
& $py -m reportaudit evaluate data/raw "data/raw/Комментарии по договорам.docx" --out work/score
& $py -m reportaudit find "examples/Сверка задач" --json
& $py -m pip install -r requirements-dev.txt -c constraints.txt
& $py -m pytest -q
```

Для повторных прогонов можно перед запуском задать `$env:REPORTAUDIT_OCR_CACHE = "work/ocr_cache"`. Кэш содержит распознанный текст. По умолчанию он отключён. Прошлые эксперименты в `out/no_vlm` и `out/vision_cache.json` не используются для текущего отчёта.

## Docker

```sh
docker compose build web
docker compose up web
docker compose --profile cli run --rm audit
docker compose --profile eval run --rm evaluate
```

Для первой сборки нужен доступ к реестру образов и PyPI. Веб-интерфейс публикуется только на 127.0.0.1:8765. CLI-сервисы используют `network_mode: none` и пишут в `out`. Документы подключаются отдельным томом для чтения. Остановить сервер можно командой `docker compose down`.

Дополнительная VLM не нужна для воспроизведения результатов. Для экспериментов с ней установите `requirements-vlm.txt` отдельно и укажите `--vlm --vlm-model ПУТЬ_К_ЛОКАЛЬНЫМ_ВЕСАМ` при запуске `analyze`. Веса Qwen2.5-VL не входят в репозиторий.

[Происхождение локальных моделей](docs/MODELS.md) · [Проверки и ограничения](docs/ARCHITECTURE.md#5-что-именно-проверяют-правила)
