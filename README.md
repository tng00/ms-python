# school-lab

Основа системы онлайн-школы: приём сдач лабораторных, валидация, защита от дубликатов и конфликтов, а также расширяемые анализаторы.

## Установка

```powershell
poetry install
```

## Запуск

Импорт сдач из JSONL:

```powershell
poetry run school-lab import data/submissions.jsonl --assignments data/assignments.json
```

Импорт файла с ошибочными строками и конфликтом:

```powershell
poetry run school-lab import data/invalid_submissions.jsonl --assignments data/assignments.json
```

CLI печатает JSON с ключами `accepted`, `duplicate`, `errors`. Ошибочная строка не останавливает импорт: она попадает в `errors` с номером строки, `code`, `field` и `message`.

## Проверка качества

```powershell
poetry run pytest
poetry run ruff check .
poetry run ruff format --check .
```

## Структура

```text
src/school_lab/
  models.py        модели AIDeclaration, Submission, Assignment
  errors.py        коды и типы ошибок
  parser.py        runtime-валидация JSON
  hashing.py       канонический JSON и SHA-256
  ports.py         Protocol-порты
  repositories.py  in-memory репозиторий и каталог заданий
  sources.py       JSONL-источник с контекстным менеджером
  acceptance.py    сервис приёма и отчёт импорта
  cli.py           CLI import
data/              синтетические примеры данных
tests/             unit- и интеграционные тесты
```

## Контракт сдачи

- `schema_version` — целое `1`; `bool` не допускается.
- `submission_id`, `student_id`, `assignment_id` — непустые строки после `strip()`.
- `submitted_at` — ISO 8601 с часовым поясом; хранится в исходном строковом представлении.
- `text`, `code` — строки, хотя бы одна непустая после `strip()`.
- `template_id` — непустая строка или `null`.
- `ai_declaration` — объект ровно с четырьмя полями: `used: bool`, `tool: str | null`, `purpose: str | null`, `verified_by_student: bool`. При `used=true` поля `tool` и `purpose` должны быть непустыми строками.
- Лишние поля на верхнем уровне и в `ai_declaration` считаются нарушением схемы.

Коды ошибок приёма: `format_error`, `schema_error`, `conflict`, `unknown_assignment`.

## Дубликаты, конфликты и хеш

Хеш сдачи — SHA-256 по каноническому JSON полей `schema_version`, `student_id`, `assignment_id`, `text`, `code`, `template_id`, `ai_declaration`. Поля `submission_id` и `submitted_at` в хеш не входят: повторная сдача с тем же идентификатором и тем же содержимым возвращает уже принятую версию (`duplicate`), а с изменённым содержимым даёт `conflict`. Исходная принятая сдача при конфликте не перезаписывается.

Встроенный `hash()` для строк зависит от `PYTHONHASHSEED` и не стабилен между запусками, поэтому для идентификации содержимого используется SHA-256.

## Проверка понимания

- **Аннотации и runtime-валидация.** Аннотации типов не проверяются во время выполнения, а dataclass не валидирует типы в конструкторе. Поэтому недоверенный JSON проходит явную проверку в `parser.py` до создания модели.
- **Границы `frozen`.** `frozen=True` запрещает присваивание и удаление атрибутов, `slots=True` — добавление новых. Вложенная `AIDeclaration` тоже заморожена, а последовательности хранятся в `tuple`. Это не защита от `object.__setattr__`, а дисциплина модели.
- **Конфликт.** Сервис сначала читает существующую сдачу из репозитория и сравнивает хеши; при конфликте возвращается ошибка, а исходный объект остаётся в репозитории без изменений.
- **Входные данные.** Parser не изменяет переданный словарь, включая вложенную AI-декларацию.

## Ограничения этапа А

- Репозиторий in-memory: данные живут в пределах одного запуска.
- Анализаторы, реестр и второй источник данных добавляются на этапе Б.
