# school-lab

Учебная система онлайн-школы: приём и валидация сдач, расширяемые анализаторы, анализ сходства, ограниченный исполнитель заданий с отменой/таймаутом, состояние в SQLite, повторы и восстановление после сбоев, структурированные журналы, решения преподавателя, plugin API и воспроизводимый релиз `1.0.0`.

Проект является учебным прототипом, а не production-системой: см. раздел «Ограничения».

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

## Лабораторная №4. Надёжность, решения преподавателя и релиз

### Ошибки, повторы и backoff

- `PermanentAnalyzerError` и обычные ошибки адаптера не повторяются автоматически: неверная схема, недопустимый код или сломанный plugin дают `failed` с `error_type="permanent"`.
- `TransientAnalyzerError`, `DependencyUnavailableError` и `TimeoutError`, возникший внутри анализатора, считаются временными: executor создаёт **новую попытку** отдельным `AnalysisJob` с `attempt_no+1` и `retry_of_job_id`, не перезаписывая историю. Число попыток ограничено `max_attempts` задания (по умолчанию 3, хранится в `AnalysisJob`). Дедлайн executor'а переводит задание в терминальный `timed_out` и не повторяется автоматически.
- `RetryPolicy` задаёт `base_delay`, `factor`, `jitter`; генератор случайных чисел внедряется в executor, поэтому расчёт задержки детерминирован. Задержка после попытки `k`: `base_delay * factor**(k-1) + uniform(0, jitter * ...)`. Ожидание retry планируется по времени и не блокирует координатор: другие задания, отмена и дедлайны обрабатываются во время backoff.
- Исчерпание попыток оставляет задания `failed` без отчёта; диагностика помечает ручным разбором только финальную failed-попытку без следующей попытки (`manual_review_required=true`). Промежуточные failed-попытки, у которых уже есть retry, получают `manual_review_required=false`.

```powershell
poetry run school-lab analyze --db data/lab3.db --assignments data/assignments.json `
  --submission-id sub-001 --analyzer length --max-attempts 3
```

### Восстановление, диагностика и журналы

- `complete_job` идемпотентен: повторная запись того же `report_id` возвращает уже завершённое задание и не создаёт второй отчёт.
- При восстановлении `running` с уже сохранённым отчётом примиряется в `succeeded` без дубля (сбой после сохранения до подтверждения); `running` без отчёта переводится в `failed/interrupted`, а с `--retry` получает новую `queued`-попытку (сбой после вычисления до сохранения) при наличии места в `queue_limit`. `queued` остаётся ожидающим. Автоповторы также не обходят `queue_limit`: если очередь заполнена, retry не создаётся, а failed-задание остаётся для ручного разбора.
- `diagnostics` формирует JSON-сводку из SQLite-журнала: статусы, ошибки, число повторов, сумма/максимум времени обработки, `completed_job_ids` и список `failed_jobs` с булевым `manual_review_required` (true только для финальной неразрешённой failed-попытки).
- `status` и `report` работают только на чтение; восстановление незавершённых заданий выполняют изменяющие команды `analyze`, `batch` и явная `recover`.
- При `SCHOOL_LAB_LOG=1` CLI пишет JSON-строки в `stderr`. Форматтер выводит только allow-list полей: `correlation_id`, `job_id`, `attempt_no`, `status`, `duration_ms`, `error_code`, `analyzer_version`, `analyzer_id`; текст и код сдачи, токены и секреты не попадают в журнал.

```powershell
poetry run school-lab recover --db data/lab3.db --assignments data/assignments.json --retry
poetry run school-lab diagnostics --db data/lab3.db --output reports/lab4/diagnostics.json

$env:SCHOOL_LAB_LOG = "1"
poetry run school-lab analyze --db data/lab3.db --assignments data/assignments.json `
  --submission-id sub-001 --analyzer length --idempotency-key logged-1
```

### Решения преподавателя

`TeacherDecision` хранится отдельно от `AnalysisReport`: `decision_id`, `report_id`, `teacher_id`, `outcome`, `rationale`, `created_at`. Допустимые `outcome`: `no_issue`, `needs_clarification`, `policy_violation`. Для `policy_violation` требуется непустой `rationale`; анализатор не создаёт решение и не выставляет `outcome`. Несколько решений по одному отчёту сохраняются как история.

```powershell
# Прочитать отчёт и evidence
poetry run school-lab report --db data/lab3.db --assignments data/assignments.json --job-id <job-id>

# Сохранить решение преподавателя и посмотреть историю
poetry run school-lab decision --db data/lab3.db --assignments data/assignments.json `
  --report-id <report-id> --teacher-id teacher-1 --outcome policy_violation `
  --rationale "Код совпадает с работой другого студента"
poetry run school-lab decision --db data/lab3.db --assignments data/assignments.json --report-id <report-id> --list

# Получить решение по идентификатору
poetry run school-lab decision --db data/lab3.db --assignments data/assignments.json --decision-id <decision-id>
```

Демосценарий Core: `submit` → `analyze --db` → `report` (преподаватель читает findings/evidence) → `decision` (сохраняет решение) → `report` или `decision --list` (студент/преподаватель получают отчёт и обратную связь). Локальный CLI не реализует аутентификацию и разграничение ролей; команды воспроизводимы в `tests/integration/test_lab4_cli.py`.

### Plugin API

Plugin — Python-файл с функцией `register(registry)`, регистрирующей анализатор в `AnalyzerRegistry`. Анализатор соблюдает общий контракт `Analyzer` и возвращает валидный `AnalysisReport`; для сборки отчёта используется `school_lab.analysis.build_report`.

```python
def register(registry):
    registry.register("word-count", WordCountAnalyzer)
```

Конфигурация — JSON-массив путей к plugin-файлам относительно файла конфигурации:

```json
["../examples/plugins/word_count.py"]
```

Примеры: `examples/plugins/word_count.py`, `examples/plugins/failing.py`; конфигурации `config/plugins.json` и `config/plugins-with-failure.json`. Флаг `--plugins` доступен для `analyze` (legacy и persistent) и `batch`:

```powershell
poetry run school-lab batch data/submissions.jsonl --assignments data/assignments.json `
  --db data/lab3.db --plugins config/plugins-with-failure.json `
  --analyzer length --analyzer word-count --analyzer failing-plugin
```

Падение `failing-plugin` изолировано: остальные задания и их отчёты не повреждаются. Если `register(registry)` падает после частичной регистрации, уже добавленные им анализаторы удаляются из реестра.

### Backup, restore и схема данных

```powershell
poetry run school-lab backup --db data/lab3.db --output data/lab3-backup.db
poetry run school-lab restore --db data/lab3-restored.db --input data/lab3-backup.db
```

Копирование использует SQLite online backup API и `PRAGMA integrity_check`; пути источника и назначения должны различаться.

SQLite (`PRAGMA user_version = 2`) содержит таблицы `submissions`, `jobs`, `job_idempotency`, `reports`, `teacher_decisions`. Миграция с версии 1 добавляет колонки `max_attempts`, `correlation_id`, `error_type`, `retry_of_job_id` и таблицу решений.

| Таблица | Ключевые поля и ограничения |
| --- | --- |
| `submissions` | `submission_id` PK, `schema_version`, `student_id`, `assignment_id`, `submitted_at`, `text`, `code`, `template_id`, `ai_declaration_json` |
| `jobs` | `job_id` PK, `submission_id` FK, `submission_hash`, `analyzer_id`, `config_hash`, `status`, `attempt_no`, timestamps, `error_code`, `error_message`, `max_attempts`, `correlation_id`, `error_type`, `retry_of_job_id` FK, `mode`, `config_version`; уникальность `(submission_id, analyzer_id, config_hash, attempt_no)` |
| `job_idempotency` | `idempotency_key` PK, `job_id` UNIQUE FK, `request_hash` |
| `reports` | `job_id` PK FK, `report_id` UNIQUE, `submission_id`, `submission_hash`, `analyzer_id`, `analyzer_version`, `config_hash`, `findings_json`, `created_at`, `review_required` |
| `teacher_decisions` | `decision_id` PK, `report_id` FK, `teacher_id`, `outcome`, `rationale`, `created_at`; несколько строк на один `report_id` образуют историю |

Переходы задания: `queued → running → succeeded | failed | cancelled | timed_out`; `failed` с `error_type="transient"` может породить новую `queued`-попытку (`attempt_no+1`) с отдельным `job_id` и `retry_of_job_id`, если не исчерпан `max_attempts` и не заполнен `queue_limit`. `running` после перезапуска либо примиряется в `succeeded` при наличии отчёта, либо переводится в `failed/interrupted` с возможной новой попыткой. `timed_out` — терминальный статус. Для одного `job_id` хранится не более одного канонического отчёта.

### Релиз и установка wheel

Версия пакета — `1.0.0`, тег релиза — `release-1.0`.

```powershell
poetry build
python -m venv C:\temp\school-lab-release
C:\temp\school-lab-release\Scripts\Activate.ps1
python -m pip install dist\school_lab-1.0.0-py3-none-any.whl
school-lab --help
```

В чистом окружении `poetry` не нужны: wheel устанавливает пакет и консольную команду `school-lab`. Проверка выполняется вне исходного каталога.

## Структура проекта

```text
src/school_lab/
  models.py        модели домена, AnalysisJob, TeacherDecision, JobStatus
  errors.py        коды ошибок, очередь, идемпотентность, классы отказов
  parser.py        runtime-валидация JSON
  hashing.py       канонический JSON и SHA-256
  ports.py         Protocol-порты репозиториев, каталога, источника, анализатора
  repositories.py  in-memory репозиторий состояния, решений и каталог заданий
  sqlite_state.py  SQLite-репозиторий, транзакции, миграция схемы v1 → v2
  backup.py        backup/restore SQLite через online backup API
  sources.py       JSONL-источник и in-memory источник
  acceptance.py    сервис приёма
  analysis.py      реестр анализаторов и валидация отчётов
  analyzers/       LengthAnalyzer, TemplateAnalyzer
  jobs/            JobService, bounded executor, retry policy, cancellation,
                   controllable adapter, diagnostics, benchmark
  plugins.py       загрузка plugin-файлов и JSON-конфигурации
  observability.py JSON-журналы с безопасным allow-list полей
  similarity/      token/AST признаки, corpus, pipeline, compare, service,
                   evaluation, benchmark
  cli.py           CLI import, analyze, similarity, batch, submit, status,
                   report, decision, backup, restore, diagnostics, recover
examples/plugins/  word_count.py и failing.py — примеры plugin API
config/            plugins.json и plugins-with-failure.json
data/similarity/   corpus.jsonl и pairs.jsonl
scripts/           builder корпуса, evaluation и benchmark лабораторных №2–3
reports/lab2/      evaluation.json и benchmark.json
reports/lab3/      benchmark.json
tests/             unit, contract, integration, plugin- и CLI-сценарии
```

## Проверка качества

```powershell
poetry run pytest
poetry run pytest --cov=school_lab --cov-report=term-missing
poetry run ruff check .
poetry run ruff format --check .
poetry run pytest tests/unit/test_lab4_reliability.py tests/unit/test_lab4_decisions.py tests/integration/test_lab4_cli.py tests/contract/test_plugin_contract.py
```

## Ограничения

- In-memory режим сохранён для старых команд и тестов; SQLite-состояние доступно при явном `--db`.
- Дедлайн executor'а переводит задание в терминальный `timed_out` и не повторяется автоматически; повторный запуск после тайм-аута оформляется новой попыткой вручную. `TimeoutError`, выброшенный анализатором, наоборот, считается временной ошибкой и повторяется.
- Поток Python нельзя принудительно прервать: отмена и таймаут логические; некооперативный адаптер может доработать в фоне, хотя его результат отброшен.
- `ProcessPoolExecutor` требует picklable-адаптер и не получает токен отмены; при закрытии ждёт процессов.
- `LengthAnalyzer` и `TemplateAnalyzer` простые, принятый код не запускается.
- Нет аутентификации, HTTP-API и распределённой блокировки нескольких CLI-процессов; восстановление `running` предполагает однопроцессный CLI.
- `analyze` в legacy-режиме не анализирует дубликаты и сообщает о конфликтах в `stderr`.
- Учебный корпус синтетический и малый; пороги и метрики не являются универсальной калибровкой для реального потока.
- Token/AST не понимают семантику программ; AST-нормализация не является полным edit distance.
- `similarity` строит полный индекс в памяти; потоковое чтение не делает память константной.
- SQLite ограничивает очередь по числу заданий, а не по памяти; большой отчёт занимает место в БД.
- Benchmark измеряет синтетическую нагрузку на одной машине; абсолютные секунды зависят от окружения.
- Модель доступа: локальный доверенный CLI без аутентификации, ролей и HTTP-API; `report`/`decision` не проверяют права пользователя.
- Принятый код не исполняется; безопасное исполнение недоверенного кода и sandbox отсутствуют. Текст сдачи не меняет рубрики и права: итоговое решение принимает только преподаватель.
- После исчерпания повторов или permanent-ошибки нужен ручной разбор; внешняя LLM не подключена, её недоступность смоделирована исключением.
- Масштаб проверен на синтетическом корпусе и локальной SQLite; большие БД, многопроцессный CLI и отдельный мониторинг не тестировались.
- Проверка wheel выполнена локально в чистом `venv`; независимый второй студент/преподаватель для приёмки релиза не привлекался.
- ИИ-модель не подключена; условная проверка ИИ-валидации не применима.
