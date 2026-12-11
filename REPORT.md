# Отчёт по лабораторным работам №1–№4

## Траектория

Python Core — основной уровень. Углубление не выбиралось. ИИ-модель и HTTP-API в решение не подключены: все анализаторы, similarity-конвейер, evaluation, benchmark, управляемые задания, повторы и восстановление детерминированны и используют только стандартную библиотеку Python. Поэтому условные проверки ИИ-валидации и HTTP-доступа не применимы; границы модели доступа и анализаторов указаны в ограничениях. Использование ИИ как вспомогательного инструмента разработки описано в `AI_USAGE.md`.

## Git

- Ветка: `lab-4`, создана от финального `lab-3`; все изменения ЛР1–3 унаследованы.
- Коммит этапа А лабораторной №4: `feat: lab 4 stage A`, тег `lab-4-stage-a`.
- Финальный коммит: `feat: lab 4`, теги `lab-4` и `release-1.0`.
- Лабораторная №3 сохранена в ветке/теге `lab-3`; лабораторная №2 — `lab-2`; лабораторная №1 — `lab-1`.
- Промежуточные теги: `lab-1-stage-a`, `lab-2-stage-a`, `lab-3-stage-a`, `lab-4-stage-a`.
- Промпты в `tasks/` не отслеживаются и исключены через `.gitignore`.

## Выполненные требования лабораторной №1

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

## Выполненные требования лабораторной №2

### Этап А: потоковый baseline, корпус и AST

- Пакет `src/school_lab/similarity/`: `models.py`, `feature_base.py`, `token_features.py`, `ast_features.py`, `features.py`, `corpus.py`, `pipeline.py`, `compare.py`, `service.py`, `evaluation.py`, `benchmark.py`.
- `JsonlSubmissionSource` + `iter_corpus_submissions`/`iter_corpus_features`/`stream_corpus_features` читают JSONL построчно и выполняют ленивую цепочку `read → validate → extract features`, не загружая весь корпус как список сдач.
- Сравнение вынесено в отдельный модуль `compare.py`: проверяются разные `submission_id`, метод, задание и студент; self-match, пары одного студента и пары разных заданий отклоняются.
- Token-метод: стандартный `tokenize`, исключение комментариев и служебных токенов (`ENCODING`, `ENDMARKER`, `NEWLINE`, `NL`, `INDENT`, `DEDENT`, `COMMENT`, пробельные `ERRORTOKEN`), ключ токена `ТИП:текст`, 3-граммы, Jaccard по пересечению/объединению. Комментарии и форматирование не меняют признаки; переименование меняет.
- Шаблонные строки ищутся точным сравнением строк с `allowed_template` без `strip()`; n-грамм считается шаблонным, только если все его токены находятся на строках шаблона. Общие признаки учитываются отдельно: `shared_ngram_count`, `shared_template_ngram_count`, `template_explained`.
- Пустой union даёт `status="insufficient_data"`, `score=null`, `review_required=false`; ошибки дают `score=null` и явный статус.
- Evidence содержит исходные диапазоны строк `code`, ограничен `max_evidence`, дедуплицируется и всегда лежит в границах строк сдачи.
- `SimilarityIndex` хранит признаки, локации и группы индексов по `assignment_id`; `candidate_pairs()` перебирает все пары разных студентов одного задания, включая пары с нулевым пересечением n-грамм и пустым union. `analyze_index` исключает self-match и пары одного студента, а повторные версии одного студента в одном задании выносит в `revisions` и `skipped_same_student_pairs` (отдельные пары не сравниваются).
- AST-метод: `ast.parse`, последовательная нормализация идентификаторов по первому появлению (`v1`, `v2`, …) в именах, аргументах, определениях функций/классов, атрибутах, `except as`, именованных аргументах и `as`-алиасах; константы и типы узлов сохраняются. При `SyntaxError` возвращается явный `status="syntax_error"` и `score=null` (без молчаливой подмены). Документированы ограничения нормализации: зависимость от порядка обхода, сохранение констант/типов, рекурсивный обход AST.
- `config_hash` включает параметры и отсортированные шаблоны заданий; изменение шаблона или `config_version` меняет хеш.
- Общий шаблон не является основанием для обвинения: `template_explained=true` подавляет `review_required`, даже при `score=1.0`.

### Синтетический учебный корпус

- `data/similarity/corpus.jsonl`: 47 сдач, 7 семейств в tuning и 15 семейств в evaluation (всего 22 `family_id`) без пересечения семейств между split'ами. У каждой записи есть `submission_id`, `student_id`, `assignment_id`, `family_id`, `split`, `variant`, `derived_from`, `provenance`, `code`.
- `data/similarity/pairs.jsonl`: 67 пар (30 tuning, 37 evaluation), 10 пар `template_only`. Отношения: `exact_copy` — 9, `formatting_change` — 16, `identifier_rename` — 24, `common_template` — 10, `independent` — 8. Все пары ссылаются на разные сдачи разных студентов одного задания и одного split'а.
- `derivation_relation` и `template_only` описывают происхождение и учебную разметку, а не автоматический вердикт о плагиате. Положительные учебные отношения для evaluation: `exact_copy`, `formatting_change`, `identifier_rename`; отрицательные: `common_template`, `independent`.
- `scripts/build_similarity_corpus.py` детерминированно строит оба файла; интеграционный тест сверяет результат builder'а с закоммиченными JSONL. Реальные работы студентов, токены и пароли не использовались.

### Этап B: evaluation

- `run_evaluation` сравнивает token и AST на одном фиксированном evaluation-наборе (37 пар), а порог `review_required` выбирается только на tuning (30 пар) по фиксированной сетке `0.00..1.00` с шагом `0.01`. Правило выбора: максимум F1, затем ближайший к `0.5`, затем меньший порог. Утечка семейств запрещена и проверяется `validate_corpus`.
- `reports/lab2/evaluation.json` детерминирован; тест пересчитывает его и сравнивает с сохранённым. В отчёте есть матрица ошибок, precision/recall/F1, доля и статусы неопределённых исходов, пороги, параметры, список пар evaluation и 7 автоматически разобранных случаев: 3 ошибки (1 false negative и 2 false positive), 2 контроля разрешённого шаблона и 2 неопределённых результата.

| Метод | Порог (tuning) | TP | FP | TN | FN | Precision | Recall | F1 | Undefined |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| token | 0.35 | 13 | 1 | 10 | 12 | 0.929 | 0.520 | 0.667 | 1/37 (0.027) |
| ast | 0.50 | 24 | 1 | 10 | 0 | 0.960 | 1.000 | 0.980 | 2/37 (0.054) |

- На tuning оба метода: TP=24, TN=6, FP=0, FN=0. Неопределённые исходы исключены из confusion matrix, но их доля опубликована: у token 1 `insufficient_data` (`pair-067`), у AST 1 `insufficient_data` (`pair-067`) и 1 `syntax_error` (`pair-066`).
- Разобранные ошибки и контроли:
  - token false negative `pair-027` (`identifier_rename`): score 0.05 ниже порога 0.35 — токенный метод чувствителен к переименованию переменных, это ошибка полноты.
  - token false positive `pair-065` (`independent`): score 1.0, `template_explained=false`, 10 общих признаков, из них 5 шаблонных — общая обвязка вне разрешённого шаблона даёт повод для ручной проверки, а не вывод о нарушении.
  - AST false positive `pair-065`: score 1.0, `template_explained=false`, 7 общих признаков, из них 2 шаблонных — та же граница метода.
  - `pair-058` (`common_template`): score 1.0, все общие признаки шаблонные, `template_explained=true`, `review_required=false` у обоих методов — контроль допустимого шаблона.
  - token undefined `pair-067` (`independent`, пустой код): `insufficient_data`, score=null.
  - AST undefined `pair-066` (`exact_copy` с намеренной синтаксической ошибкой): `syntax_error`, score=null.

### Этап B: профилирование и оптимизация

- `scripts/benchmark_lab2.py` и `school_lab/similarity/benchmark.py` воспроизводят нагрузочный эксперимент: синтетические записи для N=100, 1000 и 5000 (seed=2026, по 5 сдач на семейство, отдельный `assignment_id` на семейство, чтобы исключить квадратичные межсемейные кандидаты), 3 повтора, без параллелизма. Wall-time измеряется `time.perf_counter` без `tracemalloc`, peak memory — в отдельных свежих запусках через `tracemalloc.start()`/`get_traced_memory()`; для N=1000 сохраняются `cProfile`-топы и `tracemalloc`-снимок. В артефакте сохранены окружение, seed, параметры (top-k=10, n-граммы=3, порог=0.5, `config_version=lab2-bench-v1`), медианы и все повторы.
- Окружение из `reports/lab2/benchmark.json`: Windows 10 (10.0.19045), AMD64, 12 CPU, CPython 3.14.10. `cProfile` на N=1000 в baseline показал в топе по `tottime`: `build_feature_parts` 0.1968 с, `extract_token_features` 0.1210 с, `_build_evidence` 0.1037 с, `_generate_tokens_from_c_tokenizer` 0.0580 с, `min` 0.0574 с, `compare_features` 0.0563 с. `tracemalloc`-снимок baseline фиксировал крупные аллокации на формировании evidence/полного списка пар; после оптимизации `_build_evidence` исчез из топа, а снимок содержит преимущественно признаки и индекс.
- Оптимизация: двухфазный top-k. В `compare.py` выделен лёгкий `score_features` (только Jaccard/статус, без evidence/explanation/template-деталей). В `service.analyze_index` для каждого кандидата считается ключ ранжирования, `heapq.nsmallest(top_k, ...)` выбирает top-k по тому же ключу сортировки, что и раньше, а полный `compare_features` (с evidence, template info и объяснением) вызывается только для выбранных пар. Это одна обоснованная оптимизация: она устраняет построение и сортировку полных деталей для пар, которые всё равно отбрасываются top-k.
- Семантика не изменена: `semantic_fingerprint` (SHA-256 по детерминированной части отчёта без `report_id`/`created_at`) совпадает у baseline и optimized на всех размерах, а тесты сравнивают полные `pairs`, `revisions`, counts и `config_hash` на всём корпусе для token и AST. `reports/lab2/evaluation.json` после оптимизации имеет тот же SHA-256 (`44E6D179406CF293C9870DF83B82DEB68589FA310AC55EBC6F0D22A3ADA5E0CA`).

| N | Метрика | Baseline | Optimized | Изменение |
| ---: | --- | ---: | ---: | ---: |
| 100 | wall median, с | 0.053168 | 0.032765 | −38.37% |
| 100 | load median, с | 0.029682 | 0.028760 | — |
| 100 | analyze median, с | 0.022174 | 0.003966 | −82.11% (×5.59) |
| 100 | peak memory median, Б | 1 780 045 | 1 596 949 | −10.29% |
| 1000 | wall median, с | 0.541294 | 0.353602 | −34.67% |
| 1000 | load median, с | 0.302240 | 0.308574 | — |
| 1000 | analyze median, с | 0.240509 | 0.044947 | −81.31% (×5.35) |
| 1000 | peak memory median, Б | 17 792 685 | 15 881 533 | −10.74% |
| 5000 | wall median, с | 2.830919 | 1.812628 | −35.97% |
| 5000 | load median, с | 1.590478 | 1.586536 | — |
| 5000 | analyze median, с | 1.239513 | 0.225726 | −81.79% (×5.49) |
| 5000 | peak memory median, Б | 88 145 316 | 79 189 340 | −10.16% |

- Пиковое потребление памяти снижается скромнее времени, потому что значительную часть peak memory занимают извлечённые признаки и локации, которые остаются in-memory; оптимизация убирает лишь полные детали отброшенных пар. Это согласуется с требованием документировать стоимость индекса и то, что потоковое чтение не даёт константной памяти.

## Выполненные требования лабораторной №3

### Этап А: управляемые задания, очередь и исполнитель

- `AnalysisJob` (`frozen=True, slots=True`) содержит `job_id`, `submission_id`, `submission_hash`, `analyzer_id`, `config_hash`, `status`, `attempt_no`, `created_at`, `started_at`, `finished_at`, `error_code`, `error_message`, `mode`, `config_version`. `JobStatus` — `queued`, `running`, `succeeded`, `failed`, `cancelled`, `timed_out`; терминальные статусы вынесены в `TERMINAL_JOB_STATUSES`.
- Постановка и выполнение разделены: `JobService.enqueue_analysis` только валидирует запрос, проверяет идемпотентность/лимит и сохраняет `queued`-задание; `AnalysisJobExecutor.run_queued` забирает задания и управляет переходами. `run_queued_async` выносит блокирующий координатор в `asyncio.to_thread`.
- `concurrency_limit` ограничивает число одновременно `running` заданий. Исполнитель использует `ThreadPoolExecutor` или `ProcessPoolExecutor`; `queue_limit` ограничивает число `queued` заданий. При переполнении `QueueFullError` не создаёт задание и не меняет сдачу; проверка выполняется в транзакции.
- `ControlledAnalyzer` с режимами `delay`, `error`, `hang` и событиями `started`/`release` даёт детерминированные сценарии для тестов: 20 заданий при лимите 3, переполнение очереди, отмена до/во время выполнения, таймаут, ошибка адаптера. Тесты синхронизируются через `threading.Event`/`Condition`, а не через случайные паузы.
- Отмена: `executor.cancel` фиксирует терминальный `cancelled`, затем устанавливает `CancellationToken`; кооперативный адаптер просыпается и выбрасывает `CancelledError`. `AnalysisService` отдельно пробрасывает `asyncio.CancelledError`/`concurrent.futures.CancelledError`, не превращая их в `processing_error`; executor не проглатывает отмену.
- Таймаут: дедлайн считается по `time.monotonic()`; по истечении задание получает `timed_out`, токен отменяется, поздний результат отбрасывается, потому что `complete_job` принимает только `running`. Тест `test_late_result_after_timeout_is_discarded` проверяет отсутствие отчёта.
- Ошибка адаптера: `AnalysisService` Lab 1 возвращает `processing_error`-отчёт; executor распознаёт его и переводит задание в `failed` с `adapter_error`, не сохраняя отчёт как успешный.
- Синхронный Lab 1 `analyze` адаптирован через `_execute_analyzer`, который собирает локальный реестр и прогоняет `AnalysisService`, сохраняя прежнюю валидацию отчёта и обработку ошибок.
- CPU-анализ не блокирует event loop: `run_queued_async` использует `asyncio.to_thread`, а сами анализаторы работают в пуле; тест с heartbeat подтверждает, что событийный цикл продолжает выполняться, пока CPU-bound анализатор занят в worker-потоке.
- CLI `batch` выполняет пакет заданий с `--concurrency-limit`, `--queue-limit`, `--timeout`, `--executor` и печатает финальные статусы; `batch --db` дополнительно сохраняет историю в SQLite.

### Этап B: SQLite, идемпотентность и восстановление

- `SQLiteStateRepository` реализует `StateRepository`: сдачи, задания, отчёты и привязка `idempotency_key → job_id/request_hash`. Схема версионируется через `PRAGMA user_version`, включены `PRAGMA foreign_keys=ON`, уникальность попытки `(submission_id, analyzer_id, config_hash, attempt_no)`, уникальность `report_id` и идемпотентного ключа.
- Транзакции: `BEGIN IMMEDIATE` для внешней транзакции и savepoint'ы для вложенных. Глубина транзакции увеличивается только после успешного `BEGIN`/`SAVEPOINT`, поэтому ошибка захвата блокировки не оставляет фиктивное вложенное состояние. `JobService.complete_job` обновляет статус на `succeeded` и сохраняет отчёт в одной транзакции; при исключении в `save_report` откатываются оба изменения. In-memory репозиторий использует snapshot и ведёт себя так же. Это исключает состояние «succeeded без отчёта».
- Сдача после приёма не изменяется: `add` отклоняет повтор `submission_id`; конфликт содержимого обнаруживается сервисом приёма, исходная версия остаётся прежней. `SQLiteStateRepository.get` возвращает сохранённую неизменяемую модель.
- Идемпотентность: повтор с тем же ключом и теми же `submission_hash`/`analyzer_id`/`config_hash` возвращает существующее задание (`created=false`); тот же ключ с другим payload/версией конфигурации даёт `IdempotencyConflictError`. Повтор после `failed` с новым ключом создаёт `attempt_no=2`, сохраняя старое задание и его историю.
- Восстановление после перезапуска: `recover_incomplete_jobs` переводит только `running` в `failed` с `error_code="interrupted"`; `queued` остаётся ожидающим и может быть выполнено через `analyze --all-queued`. Это различает «процесс исчез во время работы» и «задание ещё не начиналось». Восстановление запускают изменяющие команды `analyze`/`batch`; `status` и `report` остаются read-only и показывают сохранённый `running` без побочных изменений.
- CLI: `submit` сохраняет сдачи; `analyze --db` ставит/выполняет задание по `--submission-id`, `--job-id` или `--all-queued`; `status` показывает историю с фильтрами; `report` возвращает отчёт только при наличии. Каждая команда открывает своё соединение, поэтому новый процесс видит ранее сохранённые результаты. Старые `import`, `analyze PATH` и `similarity` не изменены.
- Контрактные тесты `tests/unit/test_state_repository.py` параметризованы на in-memory и SQLite: round-trip сдачи, история заданий, фильтры, уникальность попытки, неизменяемые поля, отчёт с evidence, откат транзакции, откат при ошибке сохранения отчёта, повторное открытие SQLite. Отдельные integration-тесты запускают CLI в новых процессах через `python -m school_lab`.

### Измерения

`reports/lab3/benchmark.json` создаётся `scripts/benchmark_lab3.py`; 3 повтора, медианы, одинаковый набор сдач для последовательного и конкурентного режимов, фиксированные задержка/CPU-цикл. Окружение: Windows 10, AMD64, 12 CPU, CPython 3.14.10.

| Нагрузка | Режим | Wall median, с | Throughput, job/s | Ошибок |
| --- | --- | ---: | ---: | ---: |
| 12 задержек по 0.03 с, лимит 4 | последовательно | 0.369856 | 32.45 | 0 |
| 12 задержек по 0.03 с, лимит 4 | потоки | 0.099055 | 121.14 | 0 |
| 8 CPU-задач по 1 млн итераций, лимит 4 | последовательно | 1.161987 | 6.88 | 0 |
| 8 CPU-задач по 1 млн итераций, лимит 4 | потоки | 1.138413 | 7.03 | 0 |
| 8 CPU-задач по 1 млн итераций, лимит 4 | процессы | 0.803615 | 9.96 | 0 |
| 8 смешанных задач, лимит 4 | последовательно | 0.323670 | 24.72 | 1 |
| 8 смешанных задач, лимит 4 | потоки | 0.179605 | 44.54 | 1 |

- Задержки: потоки дают ×3.73, потому что `time.sleep` освобождает GIL и ожидание перекрывается.
- CPU: потоки дают ×1.02 — GIL сериализует байткод; процессы дают ×1.45 с учётом запуска/передачи. Отсутствие линейного ускорения обосновано стоимостью процессов и моделью нагрузки.
- Смешанный набор: последовательно 0.323670 с / 24.72 job/s / 1 ошибка; потоки 0.179605 с / 44.54 job/s / 1 ошибка; `error_count_equal=true`, статусы 7 `succeeded` + 1 `failed` в обоих режимах.
- Абсолютные секунды зависят от машины; в артефакте сохранены окружение, параметры, все повторы, статусы и счётчики ошибок.

### Обязательные проверки лабораторной №3

- **20 заданий, лимит 3.** `test_twenty_jobs_respect_concurrency_limit_of_three`: одновременно `running` не больше 3, все 20 завершаются, у каждого есть отчёт, `attempt_no` 1..20. Ожидание построено на событиях, не на случайных паузах.
- **Переполнение очереди.** `test_queue_limit_rejects_without_changing_submission` и CLI-тест `batch`: лишняя постановка даёт `QueueFullError`, исходная сдача и уже созданные задания не меняются.
- **Отмена до старта.** `test_cancel_queued_job_prevents_it_from_starting`: второй job отменяется, пока первый держит единственный worker; адаптер второго не вызывается.
- **Отмена во время выполнения.** `test_cancel_running_job_wakes_cooperative_adapter`: токен будит `hang`-адаптер, задание остаётся `cancelled`, отчёта нет; `CancelledError` не превращается в `processing_error`.
- **Таймаут.** `test_timeout_marks_job_timed_out_and_discards_late_result` и `test_late_result_after_timeout_is_discarded`: `timed_out`, отчёта нет, поздний успешный результат отбрасывается. `test_completed_future_before_deadline_is_not_marked_timed_out` проверяет, что результат, завершившийся до дедлайна, не теряется из-за гонки с обработкой уведомления.
- **Ошибка адаптера.** `test_adapter_error_becomes_failed_job_without_report`: `failed`/`adapter_error`, отчёта нет.
- **Идемпотентность.** `test_enqueue_is_idempotent_and_persists_hashes`, `test_idempotency_conflict_keeps_original_job`, CLI-тест с повтором и конфликтом: тот же ключ возвращает то же задание, другой payload даёт `idempotency_conflict`, исходное задание сохраняется.
- **Повтор после failed.** `test_repeat_after_failed_uses_new_key_and_new_attempt`: старый ключ возвращает failed-задание, новый ключ создаёт `attempt_no=2`, история из двух заданий сохраняется.
- **Атомарность.** `test_service_completion_rolls_back_when_report_save_fails` (in-memory и SQLite): после ошибки сохранения отчёта задание остаётся `running`, отчёта нет.
- **Перезапуск.** `test_cli_status_is_read_only_and_analyze_recovers_interrupted_job_after_restart`: новый процесс сначала видит `running` через read-only `status`, затем изменяющая команда `analyze --all-queued` переводит его в `failed`/`interrupted`; `test_cli_runs_all_queued_jobs_left_by_previous_process`: `queued` переживает перезапуск и выполняется через `--all-queued`; `test_persistent_cli_survives_process_restart`: `submit → analyze → status → report` в разных процессах.
- **Ошибка захвата SQLite.** `test_sqlite_failed_begin_does_not_leak_transaction_depth`: после `OperationalError` на `BEGIN IMMEDIATE` глубина транзакции остаётся нулевой, последующая транзакция корректно откатывается.
- **Event loop.** `test_async_entrypoint_keeps_event_loop_responsive_under_cpu_work`: heartbeat тикает, пока CPU-bound анализатор занят.

## Выполненные требования лабораторной №4

### Этап A: отказы, повторы, восстановление и журналы

- Классификация ошибок вынесена в явные классы `PermanentAnalyzerError`, `TransientAnalyzerError`, `DependencyUnavailableError`; `AnalysisService` не превращает их в `processing_error`, а пробрасывает в executor. `TimeoutError`, возникший внутри анализатора, преобразуется в `TransientAnalyzerError` и повторяется; Permanent-ошибки и обычные ошибки адаптера не повторяются. Дедлайн executor'а переводит задание в терминальный `timed_out` и автоматически не повторяется.
- `RetryPolicy` задаёт только `base_delay`, `factor`, `jitter`; лимит `max_attempts` хранится в `AnalysisJob` и `JobService`, а генератор случайных чисел внедряется в executor. Новая попытка оформляется отдельным `AnalysisJob` (`attempt_no+1`, `retry_of_job_id`), исходное задание остаётся в истории со статусом `failed`; для одного `job_id` хранится не более одного канонического отчёта. Backoff планируется по времени в очереди ожидания и не блокирует координатор: другие задания, отмена и дедлайны обрабатываются во время задержки.
- `create_retry_job` проверяет `max_attempts` и `queue_limit`; автоповторы и `recover --retry` не могут превысить лимит очереди. Если очередь заполнена, retry не создаётся, а failed-задание остаётся в диагностике для ручного разбора.
- `JobService.complete_job` идемпотентен: повтор с тем же отчётом возвращает уже завершённое задание и не создаёт дубль; поздний результат после тайм-аута отбрасывается. Ошибка сохранения отчёта по-прежнему откатывает статус `succeeded` в рамках транзакции.
- Восстановление после перезапуска: `running` с сохранённым отчётом примиряется в `succeeded` (сбой после сохранения до подтверждения), `running` без отчёта переводится в `failed/interrupted` с `error_type="transient"` и при `recover --retry` получает новую `queued`-попытку (сбой после вычисления до сохранения) при наличии места в очереди; `queued` остаётся ожидающим. `status` и `report` только читают состояние и не запускают восстановление.
- SQLite-схема версии 2: добавлены `max_attempts`, `correlation_id`, `error_type`, `retry_of_job_id` и таблица `teacher_decisions`; реализована миграция существующей БД версии 1 через `ALTER TABLE` без потери данных.
- Структурированные JSON-журналы: `observability.JsonFormatter` выводит allow-list полей (`correlation_id`, `job_id`, `attempt_no`, `status`, `duration_ms`, `error_code`, `analyzer_version`, `analyzer_id`), не включает код/текст сдачи и сообщения исключений; включаются переменной `SCHOOL_LAB_LOG=1`.
- `diagnostics` строит сводку по журналу: статусы, ошибки, число повторов, суммарное/максимальное время, `completed_job_ids`, список `failed_jobs` с `manual_review_required=true` только у финальной failed-попытки без следующего retry (промежуточные попытки получают `false`).

| Сценарий отказа / эксперимента | Наблюдаемый результат | Проверка |
|---|---|---|
| Временный сбой 2 раза, затем успех (`max_attempts=3`) | 3 задания: `failed`, `failed`, `succeeded`; 2 повтора; отчёт только у последнего; расчёт задержки вызван для попыток 1 и 2, backoff не блокирует другие задания | `test_transient_failure_retries_with_limit_and_preserves_history`, `test_backoff_does_not_block_other_queued_jobs` |
| Исчерпание повторов (`DependencyUnavailableError`, `max_attempts=2`) | 2 `failed` задания, 1 повтор, отчётов нет; в диагностике `manual_review_required=true` только у финальной попытки | `test_exhausted_transient_retries_end_with_failed_job` |
| `TimeoutError` из анализатора | ошибка классифицируется как transient, создаётся retry, вторая попытка succeeds | `test_analyzer_timeout_error_is_retried_as_transient` |
| Переполненная очередь при retry/recovery | retry не создаётся, число `queued` не превышает `queue_limit`, исходный failed сохраняется | `test_retry_respects_queue_limit_when_other_jobs_wait`, `test_recovery_retry_respects_queue_limit` |
| Отмена queued-retry во время backoff | задание становится `cancelled`, ожидание прерывается, адаптер повторно не вызывается | `test_queued_retry_can_be_cancelled_during_backoff` |
| Ошибка регистрации plugin | частично зарегистрированные анализаторы откатываются, реестр не меняется | `test_plugin_registration_failure_rolls_back_partial_analyzers` |
| Permanent-ошибка | 1 задание `failed/permanent_error`, повторов и отчёта нет | `test_permanent_error_is_not_retried` |
| Сбой после вычисления до сохранения | восстановление даёт `failed/interrupted`, новую `queued`-попытку с `attempt_no=2`; успешна только новая попытка | `test_recovery_after_compute_before_save_requeues_new_attempt` |
| Сбой после сохранения до подтверждения | восстановление примиряет `running` в `succeeded`, дубля отчёта и новых заданий нет | `test_recovery_after_save_before_confirmation_reconciles_without_duplicate` |
| Повторная запись результата | повторный `complete_job` возвращает то же задание, в БД один отчёт | `test_repeated_result_write_is_idempotent` |
| Секреты/код в журналах | JSON-запись `job.completed` содержит все обязательные поля; `TOP-SECRET-TOKEN` и код сдачи отсутствуют | `test_structured_logs_include_required_fields_and_no_submission_code` |
| Миграция БД | БД с `user_version=1` открывается, получает колонки v2 и таблицу решений; старая строка читается с `max_attempts=3` | `test_sqlite_v1_database_is_migrated_to_current_schema` |

### Этап B: TeacherDecision, plugin API и релиз

- `TeacherDecision` — отдельная неизменяемая модель (`decision_id`, `report_id`, `teacher_id`, `outcome`, `rationale`, `created_at`), с runtime-проверкой `outcome`, непустых идентификаторов, ISO-времени с зоной и обязательного непустого `rationale` при `policy_violation`. Хранится в in-memory и SQLite репозиториях одинаково; анализатор не имеет доступа к её созданию.
- CLI `decision` создаёт решение, получает по `decision_id` и выводит историю по `report_id`; несколько решений разных преподавателей по одному отчёту сохраняются, `AnalysisReport` не изменяется.
- Plugin API: plugin-файл определяет `register(registry)`; конфиг — JSON-массив путей относительно файла конфигурации. Добавлены примеры `examples/plugins/word_count.py` и `examples/plugins/failing.py`, конфигурации `config/plugins.json` и `config/plugins-with-failure.json`, флаг `--plugins` для `analyze`/`batch`. В интеграционном сценарии падающий plugin даёт 2 `failed/adapter_error` задания без отчётов, а `length` и `word-count` для тех же сдач завершаются `succeeded` с отчётами.
- Backup/restore реализованы через SQLite online backup API с `PRAGMA integrity_check`; команды `backup` и `restore`, round-trip проверен тестом.
- Сборка wheel: `poetry build` создаёт `dist/school_lab-1.0.0-py3-none-any.whl` и sdist; версия пакета `1.0.0`; релизный тег `release-1.0`.
- Проверка в чистом окружении выполнена локально в отдельном `venv` вне исходного каталога: wheel установлен, скопированы только `data/`, `config/`, `examples/`; установленная команда `school-lab` выполнила `import`, `submit`, `analyze --db`, `batch --plugins config/plugins-with-failure.json` (6 заданий: 4 `succeeded`, 2 `failed`, код возврата 1), `backup`, `restore` и `diagnostics` (1 задание `succeeded` в восстановленной БД). Независимый второй проверяющий не привлекался — это ограничение учебного выполнения.

### Обязательные проверки лабораторной №4

- **Две crash-точки:** тесты `test_recovery_after_compute_before_save_requeues_new_attempt` и `test_recovery_after_save_before_confirmation_reconciles_without_duplicate`.
- **Исчерпание повторов:** `test_exhausted_transient_retries_end_with_failed_job`.
- **Permanent-ошибка:** `test_permanent_error_is_not_retried`.
- **Недоступная зависимость:** `DependencyUnavailableError` в тесте исчерпания; результат — явный `failed` и `manual_review_required=true` у финальной попытки без retry.
- **Повторная запись результата:** `test_repeated_result_write_is_idempotent`.
- **Секреты в логах:** `test_structured_logs_include_required_fields_and_no_submission_code` и CLI-тест JSON-журналов.
- **Анализатор не создаёт TeacherDecision:** `test_analyzer_does_not_create_teacher_decision`.
- **История решений и rationale:** `test_teacher_decisions_are_separate_history`, `test_policy_violation_requires_non_blank_rationale`, CLI-сценарий с двумя преподавателями.
- **Plugin-изоляция:** `test_cli_failing_plugin_does_not_break_other_jobs`, unit-тесты загрузки plugin.
- **Восстановление, диагностика, backup/restore:** `test_cli_recovery_diagnostics_backup_and_restore`, `test_sqlite_backup_and_restore_round_trip`.
- **HTTP-проверки:** не применимы, HTTP-API не выбирался (Core CLI).
- **LLM-проверки:** не применимы, внешняя модель не подключена; недоступность зависимости смоделирована исключением и ручным разбором.
- **Чистое окружение:** локальная проверка wheel в отдельном `venv` выполнена; требование о независимом втором студенте/преподавателе формально не выполнено и зафиксировано в ограничениях.

### Демонстрация защиты лабораторной №4

1. Показать постоянную ошибку (неверный вход/plugin) — одного запуска достаточно, повторов нет.
2. Показать временный сбой с `max_attempts=3`: в истории три задания, отчёт только у успешного, в логах есть `correlation_id`, `attempt_no`, `duration_ms`, `error_code`.
3. Смоделировать `running` без отчёта, выполнить `recover --retry`, затем `analyze --all-queued`: появляется новая попытка, старая остаётся `failed/interrupted`.
4. Смоделировать `running` с отчётом, выполнить `recover`: задание становится `succeeded` без второго отчёта.
5. Выполнить демо-цепочку `submit → analyze --db → report → decision` двумя преподавателями, показать историю решений и неизменность отчёта; объяснить, что `policy_violation` без rationale отклоняется.
6. Запустить `batch` с `config/plugins-with-failure.json`: падающий plugin не портит остальные задания.
7. Показать `diagnostics`, `backup`/`restore`, установку wheel в чистом `venv` и тег `release-1.0`.

## Обязательные проверки лабораторных №1–2

- **Идентичный код:** `exact_copy` даёт score 1.0 у token и AST; evidence ограничен и лежит в диапазонах строк; тесты `test_exact_copy_has_maximum_similarity_and_bounded_evidence`, `test_exact_copy_ast_has_maximum_similarity`, `test_corpus_pairs_have_expected_similarity_acceptance`.
- **Переименование переменных:** token score < 1.0, AST score = 1.0; тесты нормализации AST и корпуса (`identifier_rename`).
- **Независимые решения:** в основном низкий score и `review_required=false`; намеренная пара `pair-065` с общей обвязкой вне шаблона даёт ложное срабатывание, разобранное в error analysis.
- **Разрешённый шаблон:** `pair-058` и unit-тесты дают `score=1.0`, `template_explained=true`, `review_required=false`; добавление шаблонной строки меняет решение и `config_hash`.
- **Пустой ввод:** `status="insufficient_data"`, `score=null`, `review_required=false`, отдельный учёт undefined share (`pair-067`, unit-тесты token/AST).
- **`SyntaxError`:** AST возвращает `status="syntax_error"`, `score=null`, пустое evidence и явное пояснение (`pair-066`, unit-тесты); token-метод обрабатывает ошибки токенизации отдельным статусом.
- **Self-match:** `compare_features`/`score_features` отклоняют сравнение с самим собой, а индекс не создаёт self-пар; `test_compare_rejects_invalid_pairs_and_parameters`, `test_index_candidates_exclude_self_same_student_and_other_assignments`.
- **Повторные версии студента:** `revisions`, `skipped_same_student_pairs`, отсутствие пары версий одного студента в top-k; `test_repeated_student_versions_are_reported_as_revisions`, CLI-тест.
- **Отсутствие утечки семейств:** `validate_corpus` отклоняет `family_id`, встречающийся в tuning и evaluation одновременно; тесты корпуса и evaluation проверяют `families_disjoint=True` и пересечение семейств пусто.
- **Согласованность и воспроизводимость:** корпус совпадает с builder'ом, evaluation.json совпадает при пересчёте, benchmark сохраняет baseline/optimized с равными fingerprint'ами; тесты покрывают CLI, парсер корпуса, pipeline, признаки, сравнение, сервис, evaluation и benchmark.

## Команды проверки

```powershell
poetry install
poetry run pytest
poetry run pytest --cov=school_lab --cov-report=term-missing
poetry run ruff check .
poetry run ruff format --check .
poetry run python scripts/build_similarity_corpus.py
poetry run python scripts/run_lab2_evaluation.py
poetry run python scripts/benchmark_lab2.py --mode both --output reports/lab2/benchmark.json
poetry run python scripts/benchmark_lab3.py --output reports/lab3/benchmark.json
poetry run school-lab import data/submissions.jsonl --assignments data/assignments.json
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json
poetry run school-lab similarity data/similarity/corpus.jsonl --assignments data/assignments.json --method token --top-k 10
poetry run school-lab similarity data/similarity/corpus.jsonl --assignments data/assignments.json --method ast --top-k 10 --threshold 0.5
poetry run school-lab submit data/submissions.jsonl --assignments data/assignments.json --db data/lab3.db
poetry run school-lab analyze --db data/lab3.db --assignments data/assignments.json --submission-id sub-001 --analyzer length --idempotency-key demo-1
poetry run school-lab status --db data/lab3.db --assignments data/assignments.json
poetry run school-lab report --db data/lab3.db --assignments data/assignments.json --job-id <job-id>
poetry run school-lab batch data/submissions.jsonl --assignments data/assignments.json --analyzer length --concurrency-limit 2 --queue-limit 10
# Лабораторная №4
$env:SCHOOL_LAB_LOG = "1"
poetry run school-lab analyze --db data/lab3.db --assignments data/assignments.json --submission-id sub-001 --analyzer length --max-attempts 3
poetry run school-lab recover --db data/lab3.db --assignments data/assignments.json --retry
poetry run school-lab diagnostics --db data/lab3.db --output reports/lab4/diagnostics.json
poetry run school-lab decision --db data/lab3.db --assignments data/assignments.json --report-id <report-id> --teacher-id teacher-1 --outcome policy_violation --rationale "Обоснование"
poetry run school-lab decision --db data/lab3.db --assignments data/assignments.json --report-id <report-id> --list
poetry run school-lab batch data/submissions.jsonl --assignments data/assignments.json --db data/lab3.db --plugins config/plugins-with-failure.json --analyzer length --analyzer word-count --analyzer failing-plugin
poetry run school-lab backup --db data/lab3.db --output data/lab3-backup.db
poetry run school-lab restore --db data/lab3-restored.db --input data/lab3-backup.db
poetry build
```

Результаты на финальном коммите:

- `pytest`: 435 passed.
- Покрытие `school_lab`: 93% (3413 statements, 242 missed); снижение относительно 99% в ЛР2 объясняется большим объёмом subprocess-сценариев CLI, plugin-загрузки и релизных веток, которые проверяются в отдельных процессах и не попадают в покрытие родительского pytest автоматически.
- `ruff check .`: All checks passed.
- `ruff format --check .`: 86 files already formatted.
- `evaluation.json`: token threshold 0.35, F1 0.667, undefined 1/37; AST threshold 0.50, F1 0.980, undefined 2/37; 7 разобранных случаев: 3 ошибки, 2 контроля шаблона и 2 неопределённых результата.
- `benchmark.json` лабораторной №2: 3 повтора, N=100/1000/5000, baseline и optimized, `semantic_equivalence.all_equal=true`, analyze-время на N=5000 снижено на 81.79%, peak memory — на 10.16%.
- `reports/lab3/benchmark.json`: 3 повтора, задержки ×3.73, CPU-потоки ×1.02, CPU-процессы ×1.45, смешанный набор ×1.80 при равном числе ошибок.
- ЛР4: 33 тестовых случая (с учётом параметризации in-memory/SQLite), в том числе 2 crash-точки, исчерпание повторов, `TimeoutError`/permanent-ошибки, соблюдение `queue_limit` при retry/recovery, неблокирующий и отменяемый backoff, plugin-контракт/изоляция/откат регистрации, миграция v1→v2, backup/restore и CLI-сценарий с двумя решениями преподавателя.
- Plugin-batch: 6 заданий, 4 `succeeded`, 2 `failed/adapter_error` без отчётов; код возврата 1.
- `poetry build`: собраны `school_lab-1.0.0-py3-none-any.whl` и sdist; установка wheel в чистый `venv` вне исходного каталога и команды `import`/`submit`/`analyze`/`batch --plugins`/`backup`/`restore`/`diagnostics` выполнены успешно.

## Демонстрация защиты

- **Почему высокий score по шаблону не обвинение.** `template_explained=true` требует, чтобы все общие n-граммы входили в разрешённый шаблон обеих сдач; `review_required` тогда принудительно `false`. Это видно на `pair-058` (score 1.0) и в тесте `test_common_template_is_explained_and_not_an_accusation`.
- **Почему score — сигнал, а не доказательство.** `pair-065` — независимые сдачи с одинаковой обвязкой вне шаблона: score 1.0 и `review_required=true` у обоих методов, но это лишь повод для ручной проверки; метрики и error analysis показывают ложное срабатывание, а не вердикт.
- **Влияние шаблона и версии конфигурации.** `config_hash` — SHA-256 канонического JSON, включающего `config_version`, параметры и отсортированные `allowed_template`; тест `test_template_and_config_version_change_report_hash` и `test_template_addition_changes_explained_decision` подтверждают изменение хеша и решения.
- **Отсутствие утечки.** Семьи целиком отнесены к tuning или evaluation; `validate_corpus` падает при пересечении, тесты проверяют `families_disjoint=True`. Порог выбирается только на tuning, evaluation используется только для отчёта.
- **Почему оптимизация не изменила семантику.** `score_features` считает тот же Jaccard и статус, ключ сортировки и правило `_score_sort_value` сохранены, top-k выбирается тем же порядком, полный `compare_features` строится для выбранных пар; fingerprint и тесты равенства baseline/optimized на корпусе и N=100/1000/5000 подтверждают совпадение.
- **Память и потоковость.** `JsonlSubmissionSource` и `iter_corpus_features` ленивы по чтению, но индекс хранит множества n-грамм, локации, шаблонные признаки и группы по заданиям, а `candidate_pairs()` — полное множество допустимых пар; память растёт с размером корпуса и не является константной. Это видно по peak memory в benchmark (≈79.2 МБ на N=5000 после оптимизации).
- **Ограничения малого корпуса.** 47 сдач и 67 пар — синтетическая учебная выборка; метрики на ней не гарантируют качество на реальных работах, а пороги и шаблоны нужно пересматривать при изменении распределения.
- **Переполнение очереди без побочных эффектов.** `enqueue_analysis` проверяет лимит и создаёт задание в одной транзакции; при `QueueFullError` нет ни новой строки задания, ни изменения сдачи. Тест сравнивает объект сдачи до и после отказа.
- **Отмена — это не ошибка анализатора.** `AnalysisService` пробрасывает `CancelledError`, executor фиксирует `cancelled` и не сохраняет отчёт; иначе отменённое задание выглядело бы как `processing_error`. Для некооперативного потока отмена логическая: статус терминален, но работа может доработать; это явно документировано.
- **Атомарность `succeeded` и отчёта.** Статус и отчёт пишутся в одной транзакции SQLite (или snapshot in-memory); тест с заведомо неверным `submission_hash` показывает откат к `running` без отчёта.
- **Идемпотентность — обещание, а не кэш.** Ключ привязан к заданию и хешу запроса; повтор возвращает то же задание, другой payload — конфликт. После `failed` новый ключ создаёт новую попытку, а старые данные не перезаписываются.
- **Перезапуск различает неизвестность и ожидание.** `running` после исчезновения процесса становится `failed`/`interrupted`, потому что результат неизвестен; `queued` не начинался и безопасно выполняется позже через `--all-queued`.
- **Почему потоки не ускоряют CPU.** На задержках потоки перекрывают ожидание (×3.73), на CPU GIL даёт лишь ×1.02; процессы дают ×1.45 с накладными расходами. Это не противоречие требованию, а измеренный и обоснованный результат.
- **Event loop.** `run_queued_async` выносит координатор в `asyncio.to_thread`, а CPU-работа идёт в пуле; heartbeat-тест фиксирует, что цикл не блокируется.

## Известные ограничения

- In-memory режим сохранён для старых команд и тестов; SQLite-состояние доступно при явном `--db`. Данные не синхронизируются между процессами автоматически.
- Дедлайн executor'а переводит задание в терминальный `timed_out` и не повторяется автоматически; повтор после тайм-аута оформляется вручную. `TimeoutError` из анализатора, напротив, является временной ошибкой и повторяется.
- Поток Python нельзя принудительно прервать: отмена и таймаут в потоковом режиме логические. Некооперативный адаптер может доработать в фоне, хотя его результат уже отброшен; для строгого прерывания нужен процессный worker.
- `ProcessPoolExecutor` требует picklable-адаптер и не получает токен отмены; при закрытии он дожидается процессов.
- `LengthAnalyzer` и `TemplateAnalyzer` простые, принятый код не запускается.
- Нет аутентификации, HTTP-API и распределённой блокировки нескольких CLI-процессов; автоматическое восстановление `running` предполагает однопроцессный CLI.
- `analyze` в legacy-режиме не запускает анализаторы для дубликатов и сообщает о конфликтах в `stderr`.
- Учебный корпус синтетический и малый; результаты evaluation и пороги не являются универсальной калибровкой для реального потока.
- Token- и AST-признаки не понимают семантику программ; AST-нормализация не является полным сравнением деревьев с edit distance и ограничена рекурсивным обходом.
- `similarity` CLI строит полный индекс в памяти; потоковость чтения не делает память константной.
- SQLite ограничивает очередь по числу заданий, а не по памяти; большой отчёт занимает место в БД.
- Benchmark измеряет синтетическую нагрузку на одной машине; абсолютные секунды зависят от окружения, а выводы об ускорении ограничены моделью нагрузки.
- Модель доступа: локальный доверенный CLI, без аутентификации, ролей и HTTP-API; `report`/`decision` не проверяют права пользователя.
- Принятый код не исполняется; безопасное исполнение недоверенного кода и sandbox отсутствуют.
- После исчерпания повторов или permanent-ошибки нужен ручной разбор; внешняя LLM не подключена, её недоступность смоделирована исключением.
- Масштаб проверен на синтетическом корпусе и локальной SQLite; большие БД, многопроцессный CLI и отдельный мониторинг не тестировались.
- Проверка wheel выполнена локально в чистом `venv`; независимый второй студент/преподаватель для приёмки релиза не привлекался.
- ИИ-модель не подключена; условная проверка ИИ-валидации не применима.
