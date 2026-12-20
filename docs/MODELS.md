# Локальные модели

- Семантические признаки даёт [cointegrated/rubert-tiny2](https://huggingface.co/cointegrated/rubert-tiny2/tree/e8ed3b0c8bbf4fb6984c3de043bf7d2f4e5969ae), MIT. [Сценарий конвертации](../tools/build_encoder.py) сверяет контрольные суммы весов и токенизатора, переводит словарь в int8 с отдельным масштабом для каждого токена и экспортирует ONNX opset 17. При запуске используются CPU и ONNX Runtime. Для повторного экспорта из исходного снимка нужны torch, transformers, safetensors и onnx.
- Модели [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast) для русского и английского распознавания распространяются по [Apache 2.0](../src/reportaudit/tessdata/LICENSE). Данные входят в пакет. Веса больших визуальных моделей в Git не сохраняются.

| Файл | SHA-256 |
|---|---|
| rubert.onnx | `d030e9de60b6f73e607c2b4f469ac65b903d676e3c82beddccf94f8227eea39e` |
| tokenizer.json | `45cc9f974145661db6bc020795839d1dc371adc19a9c78b910393209b4fe5efc` |
| rus.traineddata | `e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225` |
| eng.traineddata | `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2` |

На Windows можно сверить файлы командой `Get-FileHash -Algorithm SHA256 src/reportaudit/encoder/*,src/reportaudit/tessdata/*.traineddata`. Перенос строк для весов, данных OCR и токенизатора отключён в `.gitattributes`.
