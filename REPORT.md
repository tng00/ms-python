# Отчёт по лабораторной работе №1

## Траектория

Python Core — основной уровень. Углубление не выбиралось.

## Git

- Ветка: `lab-1`.
- Коммит этапа А: `feat: lab 1 stage A`, тег `lab-1-stage-a`.
- Финальный коммит: `feat: implement lab 1`, тег `lab-1`.

## Выполненные требования

- Устанавливаемый пакет `school-lab` с `pyproject.toml`, `poetry.lock` и `README.md`; исходники в `src/school_lab/`.
- Модели `AIDeclaration`, `Submission`, `Assignment`, `Evidence`, `Finding`, `AnalysisReport`, `AnalysisContext` — `frozen=True, slots=True`.
- Parser с runtime-валидацией обязательных полей, временной зоны, AI-декларации и строгого набора ключей.
- Ошибки с `code`, `field`, `message`; различаются `format_error`, `schema_error`, `conflict`, `unknown_assignment`.
- Входной JSON не изменяется; тесты проверяют неизменность при успешном и ошибочном разборе.
- In-memory репозиторий и сервис приёма с исходами `accepted`, `duplicate`, `conflict`; при конфликте исходная сдача сохраняется.
- SHA-256 по каноническому JSON содержимого; `submission_id` и `submitted_at` в хеш не входят.
- CLI `import` с JSON-выводом `accepted`, `duplicate`, `errors`; неверная строка не останавливает импорт.
- Два источника: `JsonlSubmissionSource` с контекстным менеджером и `InMemorySubmissionSource`; общие контрактные тесты.
- Закрытие файла проверено при завершении, раннем выходе и исключении.
- `LengthAnalyzer` и `TemplateAnalyzer`, подключаемые через явный реестр фабрик.
- `TemplateAnalyzer`: поиск только в `code`, точное сравнение строк, `similarity`, evidence с номерами строк исходного кода, отдельное пояснение о допустимости совпадений.
- `AnalysisService` не содержит ветвления по классам анализаторов; третий анализатор подключается через `register`.
- Отказ анализатора и некорректный отчёт превращаются в `processing_error` с `review_required=True`; сервис не пробрасывает исключение.
- Проверяются `analyzer_version`, `config_hash`, `submission_hash`, диапазоны evidence и граничные значения similarity (0.0, 0.5, 1.0).
- Unit-, контрактные и интеграционные тесты.
- `AI_USAGE.md` заполнен; синтетические данные не содержат реальных работ студентов.
- `.gitignore` исключает кеши, окружения, логи и служебные файлы инструментов.

## Команды проверки

```powershell
poetry install
poetry run pytest
poetry run pytest --cov=school_lab --cov-report=term-missing
poetry run ruff check .
poetry run ruff format --check .
poetry run school-lab import data/submissions.jsonl --assignments data/assignments.json
poetry run school-lab import data/invalid_submissions.jsonl --assignments data/assignments.json
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json
```

Результаты на финальном коммите:

- `pytest`: 201 passed.
- Покрытие `school_lab`: 99% (590 statements, 8 missed).
- `ruff check .`: All checks passed.
- `ruff format --check .`: 33 files already formatted.
- `import data/submissions.jsonl`: 2 accepted, 1 duplicate, 0 errors.
- `import data/invalid_submissions.jsonl`: 1 accepted, 0 duplicate, 9 errors (conflict, format, schema, unknown assignment).
- `analyze data/submissions.jsonl`: 4 отчёта (2 уникальные сдачи × 2 анализатора), дубликат пропущен.

## Демонстрация защиты

Третий анализатор `AIUsageAnalyzer` находится в `tests/integration/test_extension.py`. Он регистрируется в реестре и проверяет, что при `used=true` поля `tool` и `purpose` непустые. `AnalysisService` при этом не изменяется. Поскольку валидатор уже не пропускает неполную декларацию из JSON, тест дополнительно проверяет анализатор на модели, собранной напрямую через `dataclasses.replace` — это демонстрирует защиту на границе домена.

## Известные ограничения

- Репозиторий in-memory, данные не сохраняются между запусками.
- Анализаторы синхронные; конкурентный адаптер не входит в эту лабораторную.
- `LengthAnalyzer` и `TemplateAnalyzer` простые, принятый код не запускается.
- Нет аутентификации, постоянного хранилища и HTTP-API.
- `analyze` не запускает анализаторы для дубликатов и сообщает о конфликтах в `stderr`.
