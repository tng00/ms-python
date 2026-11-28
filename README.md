# school-lab

Учебная система онлайн-школы: приём и валидация сдач, расширяемые анализаторы, анализ сходства, ограниченный исполнитель заданий с отменой/таймаутом и состояние в SQLite.

## Требования

- Python `>=3.12`
- Poetry

## Установка

```powershell
poetry install
```

## Лабораторная №1. Приём сдач и расширяемые анализаторы

### Запуск

```powershell
poetry run school-lab import data/submissions.jsonl --assignments data/assignments.json
poetry run school-lab import data/invalid_submissions.jsonl --assignments data/assignments.json
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json --analyzer length
```

`import` печатает JSON с `accepted`, `duplicate`, `errors`; битая строка не останавливает импорт и попадает в `errors` с номером строки, кодом, полем и сообщением. `analyze` печатает JSON-массив `AnalysisReport`; дубликаты пропускаются, конфликты/ошибки выводятся в `stderr` с кодом возврата `1`.

### Контракт сдачи и приём

- `schema_version` — целое `1`, `bool` запрещён; `submission_id`, `student_id`, `assignment_id` — непустые строки после `strip()`.
- `submitted_at` — ISO 8601 с часовым поясом; `text`, `code` — строки, хотя бы одна непустая; `template_id` — непустая строка или `null`.
- `ai_declaration` — строго четыре поля `used`, `tool`, `purpose`, `verified_by_student`; при `used=true` `tool` и `purpose` непустые. Лишние поля — ошибка схемы.
- Коды ошибок: `format_error`, `schema_error`, `conflict`, `unknown_assignment`.
- Хеш сдачи — SHA-256 канонического JSON без `submission_id` и `submitted_at`: тот же id и хеш → `duplicate`, другой хеш → `conflict` без перезаписи оригинала.
- `JsonlSubmissionSource` и `InMemorySubmissionSource` работают через `with`; JSONL-файл закрывается при завершении, `break` и исключении.

### Контракт анализатора

`Analyzer` — `Protocol` с `analyze(submission, context) -> AnalysisReport`; `AnalysisContext` передаёт `Assignment`, `mode`, `config_version`, а `config_hash` считается по его каноническому JSON. `AnalysisService` выбирает анализатор из `AnalyzerRegistry`, валидирует отчёт и превращает ошибку анализатора в `processing_error` с `review_required=True`.

- `LengthAnalyzer` считает непустые строки `text` и `code` (`rubric_feedback`, `score=None`).
- `TemplateAnalyzer` ищет точные строки `allowed_template` в `code`, возвращает `similarity`, evidence с номерами строк и отдельное пояснение, что совпадения с шаблоном допустимы.
- Третий анализатор подключается через `registry.register(...)` без изменения `AnalysisService` (пример — `tests/integration/test_extension.py`).
- `Protocol` — структурный контракт без наследования; `ABC` — номинальный контракт. Порты проекта описаны через `Protocol`.

## Лабораторная №2. Анализ сходства и оценка качества

### Запуск

```powershell
poetry run school-lab similarity data/similarity/corpus.jsonl --assignments data/assignments.json --method token --top-k 10
poetry run school-lab similarity data/similarity/corpus.jsonl --assignments data/assignments.json --method ast --top-k 10 --threshold 0.5 --config-version lab2-v1
```

CLI печатает `SimilarityReport`: `method`, `config_hash`, `submissions_processed`, `candidate_pairs_evaluated`, `skipped_same_student_pairs`, `revisions`, `pairs`; в паре есть `score`, `status`, `evidence`, `template`, `explanation`, `review_required`.

### Корпус и конвейер

- `data/similarity/corpus.jsonl`: 47 синтетических сдач, 67 пар (30 tuning, 37 evaluation), 7 семейств tuning и 15 evaluation без пересечения, 10 пар `template_only`. Отношения: `exact_copy` 9, `formatting_change` 16, `identifier_rename` 24, `common_template` 10, `independent` 8.
- `derivation_relation` и `template_only` — происхождение примера, а не вердикт о плагиате. `scripts/build_similarity_corpus.py` воспроизводит JSONL; реальные работы студентов не используются.
- `iter_corpus_features`/`stream_corpus_features` читают JSONL лениво (`read → validate → features`), но индекс признаков, локации и группы по заданиям хранятся в памяти; `candidate_pairs()` перебирает все пары разных студентов одного задания, включая нулевое пересечение и пустой union. Память растёт с числом признаков и пар, а не является константной.

### Методы и решение

- **Token** использует `tokenize`, исключает комментарии и служебные токены, строит 3-граммы `ТИП:текст` и Jaccard `|A ∩ B| / |A ∪ B|`; строки шаблона сравниваются точно без `strip()`.
- **AST** нормализует идентификаторы по первому появлению (`v1`, `v2`, …) в именах, аргументах, определениях, атрибутах, `except as`, именованных аргументах и алиасах; константы и типы узлов сохраняются. При `SyntaxError` — `status="syntax_error"`, `score=null`.
- Пустой union даёт `insufficient_data`, `score=null`, `review_required=false`; ошибки токенизации/разбора дают `score=null`, пустое evidence.
- `template_explained=true`, только если все общие непустые признаки входят в разрешённый шаблон обеих сдач; тогда `review_required=false` даже при `score=1.0`. Иначе `review_required = score >= threshold and not template_explained`. `score` — сигнал для ручной проверки.
- Self-match, пары одного студента и разных заданий исключаются; повторные версии студента выносятся в `revisions`/`skipped_same_student_pairs`.

### Оценка качества и профилирование

Порог выбирается только на tuning (сетка 0.00..1.00, шаг 0.01; максимум F1, затем ближе к 0.5, затем меньший порог), evaluation используется только для отчёта. Неопределённые исходы исключаются из confusion matrix, но их доля публикуется.

| Метод | Порог | TP | FP | TN | FN | Precision | Recall | F1 | Undefined |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| token | 0.35 | 13 | 1 | 10 | 12 | 0.929 | 0.520 | 0.667 | 1/37 |
| ast | 0.50 | 24 | 1 | 10 | 0 | 0.960 | 1.000 | 0.980 | 2/37 |

Подробный разбор 7 случаев в `REPORT.md` и `reports/lab2/evaluation.json`: 3 ошибки (1 false negative и 2 false positive), 2 контроля разрешённого шаблона и 2 неопределённых результата. Benchmark для N=100/1000/5000 (seed=2026, 3 повтора, wall-time/peak memory, baseline и optimized) воспроизводится `scripts/benchmark_lab2.py`; оптимизация — двухфазный top-k: лёгкий `score_features` для ранжирования и полный `compare_features` только для выбранных пар, семантика подтверждена `semantic_fingerprint`.

```powershell
poetry run python scripts/build_similarity_corpus.py
poetry run python scripts/run_lab2_evaluation.py
poetry run python scripts/benchmark_lab2.py --mode both --output reports/lab2/benchmark.json
```

## Лабораторная №3. Конкурентная обработка и состояние

### Задания, очередь и исполнитель

- `AnalysisJob` (`frozen=True, slots=True`) содержит `job_id`, `submission_id`, `submission_hash`, `analyzer_id`, `config_hash`, `status`, `attempt_no`, timestamps. Статусы: `queued`, `running`, `succeeded`, `failed`, `cancelled`, `timed_out`.
- `JobService.enqueue_analysis` отделяет постановку от выполнения, проверяет сдачу, задание, анализатор, хеши, идемпотентность и лимит `queue_limit`. При переполнении — `QueueFullError` без изменения сдачи.
- `AnalysisJobExecutor` выполняет задания через `ThreadPoolExecutor` или `ProcessPoolExecutor` с `concurrency_limit`; одновременно `running` не больше лимита. `cancel` фиксирует `cancelled` и будит кооперативный адаптер через `CancellationToken`; отмена не превращается в `processing_error`, отчёт не сохраняется.
- Тайм-аут проверяется координатором по `time.monotonic()`: задание получает `timed_out`, поздний результат отбрасывается. Поток Python нельзя принудительно остановить — отмена/таймаут логические; процессный режим требует picklable-адаптер и не получает токен отмены.
- `AnalysisService` распознаёт `processing_error`; executor переводит такое задание в `failed` с `error_code="adapter_error"`.
- `run_queued_async` выносит координатор в `asyncio.to_thread`, а CPU-анализ идёт в пуле; event loop остаётся живым (heartbeat-тест).

### SQLite и CLI

`SQLiteStateRepository` реализует `StateRepository`: сдачи, задания, идемпотентные ключи, отчёты. Схема версионируется `PRAGMA user_version`, включены внешние ключи, уникальность попытки `(submission_id, analyzer_id, config_hash, attempt_no)` и `report_id`. Вложенные транзакции используют savepoint'ы; `complete_job` обновляет `succeeded` и сохраняет отчёт в одной транзакции, при ошибке сохранения откатывает оба изменения.

Идемпотентность: повтор ключа с теми же `submission_hash`/`analyzer_id`/`config_hash` возвращает тот же job (`created=false`); другой payload — `IdempotencyConflictError`. После `failed` новая попытка оформляется новым ключом и `attempt_no+1`, история сохраняется. Изменяющие команды `analyze`/`batch` перед выполнением вызывают `recover_incomplete_jobs`: `running` становится `failed`/`interrupted`, `queued` остаётся ожидающим. Команды `status` и `report` только читают состояние и не меняют статусы заданий.

```powershell
# Сохранить сдачи в SQLite
poetry run school-lab submit data/submissions.jsonl --assignments data/assignments.json --db data/lab3.db

# Поставить и выполнить задание (повтор с тем же ключом идемпотентен)
poetry run school-lab analyze --db data/lab3.db --assignments data/assignments.json --submission-id sub-001 --analyzer length --idempotency-key demo-1

# Выполнить существующее / все queued-задания
poetry run school-lab analyze --db data/lab3.db --assignments data/assignments.json --job-id <job-id>
poetry run school-lab analyze --db data/lab3.db --assignments data/assignments.json --all-queued

# История и отчёт
poetry run school-lab status --db data/lab3.db --assignments data/assignments.json
poetry run school-lab report --db data/lab3.db --assignments data/assignments.json --job-id <job-id>
```

Старые `import`, `analyze PATH --assignments ...` и `similarity` сохранены; `batch` без `--db` использует in-memory хранилище, `batch --db` сохраняет историю. Файлы `*.db`, `*.db-wal`, `*.db-shm` не коммитятся.

### Измерения и проверки

`scripts/benchmark_lab3.py` воспроизводит нагрузку на одинаковом наборе (3 повтора, медианы, окружение, статусы, ошибки). На задержках 12×0.03 с потоки дают ×3.73; на CPU 8×1 млн итераций потоки ×1.02, процессы ×1.45; смешанный набор 8 задач — ×1.80 (0.3237 → 0.1796 с) при равном числе ошибок. Подробные таблицы — в `REPORT.md`.

Проверки: 20 заданий при лимите 3, переполнение очереди, отмена до старта и во время выполнения, тайм-аут с отбрасыванием позднего результата, ошибка адаптера, идемпотентность и конфликт payload, повтор после `failed`, атомарный rollback при ошибке сохранения, перезапуск процессов, event loop heartbeat. Команды проверки:

```powershell
poetry run school-lab batch data/submissions.jsonl --assignments data/assignments.json --analyzer length --concurrency-limit 2 --queue-limit 10
poetry run python scripts/benchmark_lab3.py --output reports/lab3/benchmark.json
poetry run pytest
poetry run ruff check .
poetry run ruff format --check .
```

## Структура проекта

```text
src/school_lab/
  models.py        модели сдачи, отчёта, AnalysisJob, JobStatus
  errors.py        коды и типы ошибок, очередь и идемпотентность
  parser.py        runtime-валидация JSON
  hashing.py       канонический JSON и SHA-256
  ports.py         Protocol-порты репозиториев, каталога, источника, анализатора
  repositories.py  in-memory репозиторий состояния и каталог заданий
  sqlite_state.py  SQLite-репозиторий с транзакциями и версией схемы
  sources.py       JSONL-источник и in-memory источник
  acceptance.py    сервис приёма
  analysis.py      реестр анализаторов и валидация отчётов
  analyzers/       LengthAnalyzer, TemplateAnalyzer
  jobs/            JobService, bounded executor, отмена, controllable adapter,
                   benchmark
  similarity/      token/AST признаки, corpus, pipeline, compare, service,
                   evaluation, benchmark
  cli.py           CLI import, analyze, similarity, batch, submit, status, report
data/similarity/   corpus.jsonl и pairs.jsonl
scripts/           builder корпуса, evaluation и benchmark лабораторных №2–3
reports/lab2/      evaluation.json и benchmark.json
reports/lab3/      benchmark.json
tests/             unit, contract, integration, включая subprocess-перезапуск SQLite
```

## Проверка качества

```powershell
poetry run pytest
poetry run pytest --cov=school_lab --cov-report=term-missing
poetry run ruff check .
poetry run ruff format --check .
```

## Ограничения

- In-memory режим сохранён для старых команд и тестов; SQLite-состояние доступно при явном `--db`.
- Поток Python нельзя принудительно прервать: отмена/таймаут логические; для строгого прерывания нужен процессный worker.
- `ProcessPoolExecutor` требует picklable-адаптер и не получает токен отмены; при закрытии ждёт процессов.
- `LengthAnalyzer` и `TemplateAnalyzer` простые, принятый код не запускается.
- Нет аутентификации, HTTP-API и распределённой блокировки нескольких CLI-процессов; восстановление `running` предполагает однопроцессный CLI.
- `analyze` в legacy-режиме не анализирует дубликаты и сообщает о конфликтах в `stderr`.
- Учебный корпус синтетический и малый; пороги и метрики не являются универсальной калибровкой.
- Token/AST не понимают семантику программ; AST-нормализация не является полным edit distance.
- `similarity` строит полный индекс в памяти; потоковое чтение не делает память константной.
- SQLite ограничивает очередь по числу заданий, а не по памяти; большой отчёт занимает место в БД.
- Benchmark измеряет синтетическую нагрузку на одной машине; абсолютные секунды зависят от окружения.
- ИИ-модель не подключена; условная проверка ИИ-валидации не применима.
