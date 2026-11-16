# school-lab

Основа системы онлайн-школы: приём сдач лабораторных, валидация, защита от дубликатов и конфликтов, расширяемые анализаторы с явным реестром, а также анализ сходства кода и воспроизводимая оценка качества.

## Требования

- Python `>=3.12`
- Poetry

## Установка

```powershell
poetry install
```

## Лабораторная №1. Приём сдач и расширяемые анализаторы

### Что реализовано

- Устанавливаемый пакет `school-lab` с `src`-layout.
- Неизменяемые модели `Submission`, `Assignment`, `AIDeclaration`, `Evidence`, `Finding`, `AnalysisReport`, `AnalysisContext`.
- Runtime-валидация JSON, in-memory репозиторий, duplicate/conflict без перезаписи, SHA-256 по каноническому содержимому.
- JSONL- и in-memory источники с контекстным менеджером.
- Реестр анализаторов, `LengthAnalyzer`, `TemplateAnalyzer`, валидация отчётов.

### Запуск

```powershell
poetry run school-lab import data/submissions.jsonl --assignments data/assignments.json
poetry run school-lab import data/invalid_submissions.jsonl --assignments data/assignments.json
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json --analyzer length
```

CLI `import` печатает JSON с `accepted`, `duplicate`, `errors`; неверная строка не останавливает импорт. CLI `analyze` печатает JSON-массив `AnalysisReport`; дубликаты пропускаются, конфликты и ошибки выводятся в `stderr` с кодом возврата `1`.

### Контракт сдачи

- `schema_version` — целое `1`; `bool` не допускается.
- `submission_id`, `student_id`, `assignment_id` — непустые строки после `strip()`.
- `submitted_at` — ISO 8601 с часовым поясом.
- `text`, `code` — строки, хотя бы одна непустая после `strip()`.
- `template_id` — непустая строка или `null`.
- `ai_declaration` — объект ровно с полями `used`, `tool`, `purpose`, `verified_by_student`; при `used=true` `tool` и `purpose` непустые строки.
- Лишние поля считаются нарушением схемы; коды ошибок: `format_error`, `schema_error`, `conflict`, `unknown_assignment`.

### Дубликаты, конфликты, источники и анализаторы

- Хеш сдачи — SHA-256 канонического JSON полей сдачи без `submission_id` и `submitted_at`; при том же id и том же хеше возвращается `duplicate`, при другом содержимом — `conflict` без перезаписи.
- `JsonlSubmissionSource` и `InMemorySubmissionSource` используются через `with`; JSONL-файл закрывается при завершении, `break` и исключении, битый JSON возвращается как `format_error`.
- `Analyzer` — `Protocol` с `analyze(submission, context) -> AnalysisReport`; `AnalysisContext` передаёт `Assignment` и `config_version`, `config_hash` считается по каноническому JSON контекста.
- `LengthAnalyzer` считает непустые строки `text` и `code` и возвращает `rubric_feedback` с `score=None`.
- `TemplateAnalyzer` ищет точные строки `allowed_template` в `code`, возвращает `similarity` и отдельное пояснение, что совпадения с шаблоном допустимы; evidence содержит номера строк исходного кода.
- `AnalysisService` выбирает анализатор из `AnalyzerRegistry` и валидирует отчёт; ошибка анализатора превращается в `processing_error` с `review_required=True`. Третий анализатор подключается через `register` без изменения сервиса (пример — `tests/integration/test_extension.py`).
- `Protocol` задаёт структурный контракт без наследования; `ABC` — номинальный контракт с явным наследованием. Порты проекта описаны через `Protocol`.

### Проверка лабораторной №1

```powershell
poetry run pytest tests/unit tests/contract
poetry run pytest tests/integration/test_cli_import.py tests/integration/test_cli_analyze.py
```

## Лабораторная №2. Анализ сходства и оценка качества

### Что реализовано

- Потоковый конвейер `read → validate → extract features` без загрузки всего корпуса в список сдач.
- Синтетический учебный корпус с происхождением примеров и разметкой пар.
- Два метода сходства: token 3-граммы и нормализованный AST; Jaccard и объяснение вклада разрешённого шаблона.
- Воспроизводимая оценка качества, анализ ошибок, профилирование и оптимизация top-k.

### Запуск анализа сходства

```powershell
poetry run school-lab similarity data/similarity/corpus.jsonl --assignments data/assignments.json --method token --top-k 10
poetry run school-lab similarity data/similarity/corpus.jsonl --assignments data/assignments.json --method ast --top-k 10 --threshold 0.5 --config-version lab2-v1
```

CLI `similarity` печатает JSON `SimilarityReport`: `method`, `config_hash`, `submissions_processed`, `candidate_pairs_evaluated`, `skipped_same_student_pairs`, `revisions`, `pairs`. В паре есть `score`, `status`, `evidence` (номера строк исходного `code`), `template`, `explanation`, `review_required`.

### Корпус и разметка

`data/similarity/corpus.jsonl` и `data/similarity/pairs.jsonl` — детерминированно сгенерированный синтетический корпус: 47 сдач, 67 пар (30 tuning, 37 evaluation), 7 семейств tuning и 15 семейств evaluation без пересечения семейств, 10 пар `template_only`. Отношения: `exact_copy` — 9, `formatting_change` — 16, `identifier_rename` — 24, `common_template` — 10, `independent` — 8. У записей есть `submission_id`, `student_id`, `assignment_id`, `family_id`, `split`, `variant`, `derived_from`, `provenance`; у пар — `derivation_relation`, `template_only`, `left_family_id`, `right_family_id`, `family_id`, `provenance`.

`derivation_relation` и `template_only` описывают происхождение примера, а не вердикт о плагиате. Положительные учебные отношения: `exact_copy`, `formatting_change`, `identifier_rename`; отрицательные: `common_template`, `independent`. Скрипт `scripts/build_similarity_corpus.py` воспроизводит оба JSONL; тесты сверяют результат и отсутствие утечки семейств. Реальные работы студентов не использовались.

### Потоковый конвейер и память

`JsonlSubmissionSource` читает JSONL построчно; `iter_corpus_submissions`/`iter_corpus_features`/`stream_corpus_features` выполняют ленивую цепочку `read → validate → extract features`. Однако `SimilarityIndex` хранит in-memory признаки, локации и группы по заданиям, а `candidate_pairs()` строит полное множество допустимых пар: все пары разных студентов одного задания, включая пары с нулевым пересечением признаков и пустым union. Поэтому память растёт с размером корпуса и числом пар, а не является константной. После оптимизации полные evidence/explanation строятся только для выбранных top-k пар, но сам индекс остаётся in-memory.

### Методы сходства

- **Token-метод** использует `tokenize`, исключает комментарии и служебные токены (`ENCODING`, `ENDMARKER`, `NEWLINE`, `NL`, `INDENT`, `DEDENT`, `COMMENT`, пробельные `ERRORTOKEN`), ключ токена — `ТИП:текст`, n-граммы по умолчанию 3, Jaccard `|A ∩ B| / |A ∪ B|`. Строки шаблона ищутся точным сравнением строк кода без `strip()`.
- **AST-метод** разбирает код через `ast.parse`, обходит узлы и последовательно нормализует идентификаторы по первому появлению (`v1`, `v2`, …) в именах, аргументах, определениях, атрибутах, `except ... as ...`, именованных аргументах и `as`-алиасах. Константы и типы узлов сохраняются; при `SyntaxError` возвращается `status="syntax_error"` и `score=null`. Нормализация зависит от порядка обхода и не является полным сравнением деревьев.
- **Пустые/ошибочные данные.** Пустой union даёт `status="insufficient_data"`, `score=null`, `review_required=false`; ошибки токенизации/разбора дают `score=null` и пустое evidence.
- **Шаблон и решение.** `template_explained=true`, только когда общие признаки непусты и все входят в разрешённый шаблон обеих сдач; тогда `review_required` подавляется даже при `score=1.0`. Иначе `review_required = score >= threshold and not template_explained`. `score` — сигнал для ручной проверки, а не доказательство нарушения.
- **Evidence.** Берутся до `max_evidence` общих n-грамм, сортировка по диапазонам строк и n-грамме; для каждой стороны сохраняются уникальные `Evidence(submission_id, field="code", start_line, end_line)` в границах исходного кода.
- **Индекс.** Пары одного студента, self-match и разные задания исключаются; повторные версии одного студента попадают в `revisions` и `skipped_same_student_pairs`, а не сравниваются как плагиат.

### Оценка качества

`run_evaluation` сравнивает token и AST на фиксированном evaluation-наборе (37 пар), выбирая порог `review_required` только на tuning (30 пар) по сетке `0.00..1.00` с шагом `0.01`: максимум F1, затем ближайший к `0.5`, затем меньший порог. Утечка семейств проверяется `validate_corpus`. Неопределённые исходы исключаются из confusion matrix, но их доля публикуется.

| Метод | Порог (tuning) | TP | FP | TN | FN | Precision | Recall | F1 | Undefined |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| token | 0.35 | 13 | 1 | 10 | 12 | 0.929 | 0.520 | 0.667 | 1/37 (0.027) |
| ast | 0.50 | 24 | 1 | 10 | 0 | 0.960 | 1.000 | 0.980 | 2/37 (0.054) |

На tuning оба метода дали TP=24, TN=6, FP=0, FN=0. Подробный разбор 7 случаев и полный артефакт — в `REPORT.md` и `reports/lab2/evaluation.json`: 3 ошибки (1 false negative и 2 false positive), 2 контроля разрешённого шаблона (`pair-058`) и 2 неопределённых результата.

### Профилирование и оптимизация

`scripts/benchmark_lab2.py` воспроизводит нагрузочный эксперимент для N=100, 1000, 5000 (seed=2026, 3 повтора, без параллелизма), измеряет wall-time (`time.perf_counter`), peak memory (`tracemalloc`) и сохраняет окружение, параметры, cProfile/tracemalloc-срезы, baseline и optimized. Оптимизация — двухфазный top-k: для кандидатов считается лёгкий `score_features`, `heapq.nsmallest` выбирает top-k, и только для выбранных пар вызывается полный `compare_features`. Семантика подтверждается `semantic_fingerprint` и равенством результатов; подробные таблицы — в `REPORT.md`.

### Воспроизведение отчётов

```powershell
poetry run python scripts/build_similarity_corpus.py
poetry run python scripts/run_lab2_evaluation.py
poetry run python scripts/benchmark_lab2.py --mode both --output reports/lab2/benchmark.json
```

`evaluation.json` детерминирован и проверяется тестом; в `benchmark.json` детерминированы параметры, счётчики и fingerprint'ы, абсолютные тайминги зависят от машины.

### Проверка лабораторной №2

```powershell
poetry run pytest tests/unit/test_similarity_*.py tests/integration/test_cli_similarity.py tests/integration/test_lab2_*.py tests/integration/test_similarity_corpus.py
poetry run ruff check .
poetry run ruff format --check .
```

## Структура проекта

```text
src/school_lab/
  models.py        модели сдачи, отчёта, анализа
  errors.py        коды и типы ошибок
  parser.py        runtime-валидация JSON
  hashing.py       канонический JSON и SHA-256
  ports.py         Protocol-порты
  repositories.py  in-memory репозиторий и каталог заданий
  sources.py       JSONL-источник и in-memory источник
  acceptance.py    сервис приёма
  analysis.py      реестр анализаторов и валидация отчётов
  analyzers/       LengthAnalyzer, TemplateAnalyzer
  similarity/      token/AST признаки, corpus, pipeline, compare,
                   service (индекс и top-k), evaluation, benchmark
  cli.py           CLI import, analyze, similarity
data/similarity/   corpus.jsonl и pairs.jsonl
scripts/           builder корпуса, evaluation и benchmark
reports/lab2/      evaluation.json и benchmark.json
tests/             unit, contract, integration
```

## Проверка качества

```powershell
poetry run pytest
poetry run pytest --cov=school_lab --cov-report=term-missing
poetry run ruff check .
poetry run ruff format --check .
```

## Ограничения

- Репозиторий in-memory: данные живут в пределах одного запуска.
- Анализаторы синхронные; конкурентный адаптер появится в следующих лабораторных.
- `LengthAnalyzer` и `TemplateAnalyzer` простые и не запускают принятый код.
- Нет аутентификации, постоянного хранилища и сетевого API.
- Учебный корпус мал (47 сдач, 67 пар) и синтетичен; метрики evaluation не доказывают качество на реальном потоке, а пороги требуют пересмотра при изменении шаблонов и распределения работ.
- Token- и AST-признаки не понимают семантику программы; AST-нормализация зависит от порядка обхода и не является полным деревом edit distance.
- `similarity` CLI строит полный индекс в памяти; оптимизация ускоряет и снижает память анализа top-k, но не превращает индексацию в потоковую с константной памятью.
- ИИ-модель в решение не подключена; условная ИИ-валидация не применяется. Использование ИИ при разработке описано в `AI_USAGE.md`.
