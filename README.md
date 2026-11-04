# school-lab

Основа системы онлайн-школы: приём и валидация сдач лабораторных, защита от дубликатов и конфликтов, а также расширяемые анализаторы с явным реестром.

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
- Runtime-валидация входного JSON: формат, схема, временная зона, строгий набор полей AI-декларации.
- In-memory репозиторий, сервис приёма, duplicate/conflict без перезаписи исходной версии.
- Детерминированный SHA-256 по каноническому содержимому сдачи.
- JSONL- и in-memory источники с общим контрактом и контекстным менеджером.
- Реестр анализаторов, `LengthAnalyzer`, `TemplateAnalyzer`, валидация отчётов.

### Запуск

Импорт сдач из JSONL:

```powershell
poetry run school-lab import data/submissions.jsonl --assignments data/assignments.json
```

Импорт файла с ошибочными строками и конфликтом:

```powershell
poetry run school-lab import data/invalid_submissions.jsonl --assignments data/assignments.json
```

CLI `import` печатает JSON с ключами `accepted`, `duplicate`, `errors`. Ошибочная строка не останавливает импорт: она попадает в `errors` с номером строки, `code`, `field` и `message`.

Запуск всех зарегистрированных анализаторов:

```powershell
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json
```

Запуск конкретного анализатора (флаг `--analyzer` можно повторять):

```powershell
poetry run school-lab analyze data/submissions.jsonl --assignments data/assignments.json --analyzer length
```

CLI `analyze` печатает JSON-массив `AnalysisReport`. Дубликаты не анализируются повторно, конфликты и ошибочные строки выводятся в `stderr`, код возврата при таких ошибках — `1`.

### Контракт сдачи

- `schema_version` — целое `1`; `bool` не допускается.
- `submission_id`, `student_id`, `assignment_id` — непустые строки после `strip()`.
- `submitted_at` — ISO 8601 с часовым поясом; хранится в исходном строковом представлении.
- `text`, `code` — строки, хотя бы одна непустая после `strip()`.
- `template_id` — непустая строка или `null`.
- `ai_declaration` — объект ровно с четырьмя полями: `used: bool`, `tool: str | null`, `purpose: str | null`, `verified_by_student: bool`. При `used=true` поля `tool` и `purpose` должны быть непустыми строками.
- Лишние поля на верхнем уровне и в `ai_declaration` считаются нарушением схемы.

Коды ошибок приёма: `format_error`, `schema_error`, `conflict`, `unknown_assignment`.

### Дубликаты, конфликты и хеш

Хеш сдачи — SHA-256 по каноническому JSON полей `schema_version`, `student_id`, `assignment_id`, `text`, `code`, `template_id`, `ai_declaration`. Поля `submission_id` и `submitted_at` в хеш не входят: повторная сдача с тем же идентификатором и тем же содержимым возвращает уже принятую версию (`duplicate`), а с изменённым содержимым даёт `conflict`. Исходная принятая сдача при конфликте не перезаписывается.

Встроенный `hash()` для строк зависит от `PYTHONHASHSEED` и не стабилен между запусками, поэтому для идентификации содержимого используется SHA-256.

### Источники данных

`JsonlSubmissionSource` и `InMemorySubmissionSource` реализуют общий контракт `SubmissionSource`: обе используются через `with` и выдают `SourceRecord` с номером строки. JSONL-источник открывает файл в `__enter__` и закрывает в `__exit__`, поэтому файл закрывается при нормальном завершении, досрочном выходе из цикла и исключении. Некорректный JSON не прерывает чтение: строка возвращается как `format_error`.

### Контракт анализатора

```python
class Analyzer(Protocol):
    analyzer_id: str
    analyzer_version: str

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport: ...
```

`AnalysisContext` передаёт `Assignment`, `mode` (`baseline` или `stub`) и `config_version`. `config_hash` отчёта — SHA-256 канонического JSON `context.config_payload()`. `submission_hash` — хеш сдачи, описанный выше.

`AnalysisService` выбирает анализатор по `analyzer_id` из `AnalyzerRegistry`, вызывает его и проверяет отчёт: идентичность анализатора, хеши, `created_at` с зоной, `review_required`, наличие findings, допустимые `kind`, `score` и диапазоны `evidence`. При исключении анализатора или нарушении контракта отчёта сервис возвращает `AnalysisReport` с `Finding(kind="processing_error", score=None, evidence=())` и `review_required=True`, не пробрасывая исключение.

#### Встроенные анализаторы

- `LengthAnalyzer` (`length`, `1.0.0`) — считает непустые строки `text` и `code`, возвращает один `Finding(kind="rubric_feedback", score=None)` с пояснением и без evidence.
- `TemplateAnalyzer` (`template`, `1.0.0`) — ищет точные строки `allowed_template` только в `code`, без `strip()`. `similarity` = число уникальных непустых строк шаблона, найденных в коде, делённое на общее число уникальных непустых строк шаблона. Evidence содержит по одному `Evidence(field="code", start_line=end_line=...)` на каждое совпадение. Возвращает два `Finding`: `similarity` и `rubric_feedback` с пояснением, что совпадения с разрешённым шаблоном допустимы.

#### Расширение

Третий анализатор подключается без изменения `AnalysisService`:

```python
registry = build_default_registry()
registry.register("ai-declaration", AIUsageAnalyzer)
service = AnalysisService(registry)
```

Пример такого анализатора и тесты — в `tests/integration/test_extension.py`.

### Protocol и наследование

`Protocol` задаёт структурный контракт: классу не нужно явно наследоваться от порта, достаточно иметь нужные атрибуты и методы. Это снижает связанность, упрощает подмену реализаций в тестах и позволяет добавлять адаптеры без изменения сервиса. Наследование от `ABC` — номинальный контракт: требует явного наследования и общего базового класса, зато позволяет переиспользовать реализацию и проверять принадлежность через `isinstance`. В проекте порты описаны через `Protocol`, а реализации собираются композицией.

### Проверка лабораторной №1

```powershell
poetry run pytest
poetry run pytest --cov=school_lab --cov-report=term-missing
poetry run ruff check .
poetry run ruff format --check .
```

## Структура проекта

```text
src/school_lab/
  models.py        AIDeclaration, Submission, Assignment, Evidence, Finding,
                   AnalysisReport, AnalysisContext
  errors.py        коды и типы ошибок
  parser.py        runtime-валидация JSON
  hashing.py       канонический JSON и SHA-256
  ports.py         Protocol-порты: репозиторий, каталог, источник, анализатор
  repositories.py  in-memory репозиторий и каталог заданий
  sources.py       JSONL-источник и in-memory источник
  acceptance.py    сервис приёма и отчёт импорта
  analysis.py      реестр анализаторов, сервис анализа, валидация отчётов
  analyzers/       LengthAnalyzer, TemplateAnalyzer, сборка реестра
  cli.py           CLI import и analyze
data/              синтетические примеры данных
tests/
  unit/            модульные тесты
  contract/        общие контрактные тесты источников и анализаторов
  integration/     CLI, данные и подключение третьего анализатора
```

## Ограничения

- Репозиторий in-memory: данные живут в пределах одного запуска.
- Анализаторы синхронные; конкурентный адаптер появится в следующих лабораторных.
- `LengthAnalyzer` и `TemplateAnalyzer` простые и не запускают принятый код.
- Нет аутентификации, постоянного хранилища и сетевого API.
