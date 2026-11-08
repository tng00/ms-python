"""Deterministically build the synthetic educational similarity corpus for Lab 2."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "data" / "similarity"


@dataclass(frozen=True, slots=True)
class FamilySpec:
    family_id: str
    assignment_id: str
    split: str
    base_code: str
    rename_map: tuple[tuple[str, str], ...]


FAMILIES: tuple[FamilySpec, ...] = (
    FamilySpec(
        family_id="fam-01",
        assignment_id="lab-1",
        split="tuning",
        base_code=(
            "def solve():\n"
            "    values = [1, 2, 3, 4]\n"
            "    result = 0\n"
            "    for value in values:\n"
            "        result += value\n"
            "    return result\n"
        ),
        rename_map=(("values", "items"), ("value", "item")),
    ),
    FamilySpec(
        family_id="fam-02",
        assignment_id="lab-1",
        split="tuning",
        base_code=(
            "def solve():\n"
            "    number = 5\n"
            "    result = 1\n"
            "    for factor in range(2, number + 1):\n"
            "        result *= factor\n"
            "    return result\n"
        ),
        rename_map=(("number", "n"), ("factor", "k")),
    ),
    FamilySpec(
        family_id="fam-03",
        assignment_id="lab-2",
        split="tuning",
        base_code=(
            "def main():\n"
            "    numbers = [1, 2, 3, 4, 5, 6]\n"
            "    count = 0\n"
            "    for number in numbers:\n"
            "        if number % 2 == 0:\n"
            "            count += 1\n"
            "    print(count)\n"
        ),
        rename_map=(("numbers", "items"), ("number", "item"), ("count", "total")),
    ),
    FamilySpec(
        family_id="fam-04",
        assignment_id="lab-1",
        split="tuning",
        base_code=(
            "def solve():\n"
            "    values = [4, 9, 2, 7]\n"
            "    result = values[0]\n"
            "    for value in values[1:]:\n"
            "        if value > result:\n"
            "            result = value\n"
            "    return result\n"
        ),
        rename_map=(("values", "items"), ("value", "item")),
    ),
    FamilySpec(
        family_id="fam-05",
        assignment_id="lab-1",
        split="evaluation",
        base_code=(
            "def solve():\n"
            '    text = "similarity"\n'
            '    result = ""\n'
            "    for char in text:\n"
            "        result = char + result\n"
            "    return result\n"
        ),
        rename_map=(
            ("solve", "reverse_text"),
            ("text", "source"),
            ("char", "symbol"),
            ("result", "output"),
        ),
    ),
    FamilySpec(
        family_id="fam-06",
        assignment_id="lab-1",
        split="evaluation",
        base_code=(
            "def solve():\n"
            '    word = "education"\n'
            "    result = 0\n"
            "    for letter in word:\n"
            '        if letter in "aeiou":\n'
            "            result += 1\n"
            "    return result\n"
        ),
        rename_map=(("word", "phrase"), ("letter", "ch"), ("result", "count")),
    ),
    FamilySpec(
        family_id="fam-07",
        assignment_id="lab-2",
        split="evaluation",
        base_code=(
            "def main():\n"
            "    values = [-2, 3, 0, 5, -1]\n"
            "    positives = []\n"
            "    for value in values:\n"
            "        if value > 0:\n"
            "            positives.append(value)\n"
            "    print(positives)\n"
        ),
        rename_map=(("values", "numbers"), ("value", "item"), ("positives", "kept")),
    ),
    FamilySpec(
        family_id="fam-08",
        assignment_id="lab-1",
        split="evaluation",
        base_code=(
            "def solve():\n"
            "    limit = 4\n"
            "    result = 0\n"
            "    for number in range(1, limit + 1):\n"
            "        result += number * number\n"
            "    return result\n"
        ),
        rename_map=(("limit", "bound"), ("number", "n")),
    ),
)

LAB1_TEMPLATE = "def solve():\n    return result\n"
LAB2_TEMPLATE = "def main():\n    pass\n"
TEMPLATE_LINES = frozenset({"def solve():", "    return result", "def main():", "    pass"})


def replace_identifiers(code: str, mapping: tuple[tuple[str, str], ...]) -> str:
    result = code
    for old, new in mapping:
        result = re.sub(rf"\b{re.escape(old)}\b", new, result)
    return result


def format_variant(code: str) -> str:
    lines = ["# formatting change: comments and extra spacing", ""]
    for line in code.splitlines():
        if line in TEMPLATE_LINES:
            lines.append(line)
        else:
            lines.append(line.replace(" = ", "  =  ").replace(" += ", "  +=  ") + "  # line")
        lines.append("")
    return "\n".join(lines) + "\n"


def build_corpus() -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    submissions: list[dict[str, object]] = []
    pairs: list[dict[str, object]] = []
    student_number = 0

    def next_student() -> str:
        nonlocal student_number
        student_number += 1
        return f"student-{student_number:03d}"

    def add_submission(
        *,
        submission_id: str,
        assignment_id: str,
        family_id: str,
        split: str,
        variant: str,
        derived_from: str | None,
        provenance: str,
        code: str,
    ) -> None:
        submissions.append(
            {
                "submission_id": submission_id,
                "student_id": next_student(),
                "assignment_id": assignment_id,
                "family_id": family_id,
                "split": split,
                "variant": variant,
                "derived_from": derived_from,
                "provenance": provenance,
                "code": code,
            }
        )

    def add_pair(
        *,
        pair_id: str,
        left: str,
        right: str,
        assignment_id: str,
        left_family_id: str,
        right_family_id: str,
        split: str,
        relation: str,
        template_only: bool,
        provenance: str,
    ) -> None:
        family_id = left_family_id if left_family_id == right_family_id else None
        pairs.append(
            {
                "pair_id": pair_id,
                "left_submission_id": left,
                "right_submission_id": right,
                "assignment_id": assignment_id,
                "family_id": family_id,
                "left_family_id": left_family_id,
                "right_family_id": right_family_id,
                "split": split,
                "derivation_relation": relation,
                "template_only": template_only,
                "provenance": provenance,
            }
        )

    original_ids: dict[str, str] = {}
    pair_number = 0

    def next_pair_id() -> str:
        nonlocal pair_number
        pair_number += 1
        return f"pair-{pair_number:03d}"

    for spec in FAMILIES:
        original_id = f"sub-{spec.family_id}-orig"
        exact_id = f"sub-{spec.family_id}-copy"
        formatting_id = f"sub-{spec.family_id}-fmt"
        rename_id = f"sub-{spec.family_id}-rename"
        original_ids[spec.family_id] = original_id
        add_submission(
            submission_id=original_id,
            assignment_id=spec.assignment_id,
            family_id=spec.family_id,
            split=spec.split,
            variant="original",
            derived_from=None,
            provenance=(
                f"synthetic: original solution for {spec.family_id}; "
                f"authored for the Lab 2 educational corpus"
            ),
            code=spec.base_code,
        )
        add_submission(
            submission_id=exact_id,
            assignment_id=spec.assignment_id,
            family_id=spec.family_id,
            split=spec.split,
            variant="exact_copy",
            derived_from=original_id,
            provenance=f"synthetic: exact copy of {original_id} by another student",
            code=spec.base_code,
        )
        add_submission(
            submission_id=formatting_id,
            assignment_id=spec.assignment_id,
            family_id=spec.family_id,
            split=spec.split,
            variant="formatting_change",
            derived_from=original_id,
            provenance=(
                f"synthetic: formatting and comment change of {original_id}; token stream unchanged"
            ),
            code=format_variant(spec.base_code),
        )
        add_submission(
            submission_id=rename_id,
            assignment_id=spec.assignment_id,
            family_id=spec.family_id,
            split=spec.split,
            variant="identifier_rename",
            derived_from=original_id,
            provenance=(
                f"synthetic: identifier rename of {original_id} using {dict(spec.rename_map)}"
            ),
            code=replace_identifiers(spec.base_code, spec.rename_map),
        )
        pair_specs = (
            (original_id, exact_id, "exact_copy", "same family: original vs exact copy"),
            (
                original_id,
                formatting_id,
                "formatting_change",
                "same family: original vs formatting/comment change",
            ),
            (
                original_id,
                rename_id,
                "identifier_rename",
                "same family: original vs identifier rename",
            ),
            (
                exact_id,
                formatting_id,
                "formatting_change",
                "same family: exact copy vs formatting change",
            ),
            (
                exact_id,
                rename_id,
                "identifier_rename",
                "same family: exact copy vs identifier rename",
            ),
            (
                formatting_id,
                rename_id,
                "identifier_rename",
                "same family: formatting change vs identifier rename",
            ),
        )
        for left, right, relation, note in pair_specs:
            add_pair(
                pair_id=next_pair_id(),
                left=left,
                right=right,
                assignment_id=spec.assignment_id,
                left_family_id=spec.family_id,
                right_family_id=spec.family_id,
                split=spec.split,
                relation=relation,
                template_only=False,
                provenance=f"synthetic provenance: {note}",
            )

    def add_cross_pair(
        left_family: str,
        right_family: str,
        *,
        relation: str,
        template_only: bool,
        provenance: str,
    ) -> None:
        left_spec = next(spec for spec in FAMILIES if spec.family_id == left_family)
        right_spec = next(spec for spec in FAMILIES if spec.family_id == right_family)
        if (
            left_spec.assignment_id != right_spec.assignment_id
            or left_spec.split != right_spec.split
        ):
            raise ValueError("Cross-family pairs must share assignment and split")
        add_pair(
            pair_id=next_pair_id(),
            left=original_ids[left_family],
            right=original_ids[right_family],
            assignment_id=left_spec.assignment_id,
            left_family_id=left_family,
            right_family_id=right_family,
            split=left_spec.split,
            relation=relation,
            template_only=template_only,
            provenance=provenance,
        )

    add_cross_pair(
        "fam-01",
        "fam-02",
        relation="independent",
        template_only=False,
        provenance="synthetic provenance: independent tuning solutions lab-1",
    )
    add_cross_pair(
        "fam-01",
        "fam-04",
        relation="independent",
        template_only=False,
        provenance="synthetic provenance: independent tuning solutions lab-1",
    )
    add_cross_pair(
        "fam-02",
        "fam-04",
        relation="independent",
        template_only=False,
        provenance="synthetic provenance: independent tuning solutions lab-1",
    )
    add_cross_pair(
        "fam-05",
        "fam-06",
        relation="independent",
        template_only=False,
        provenance="synthetic provenance: independent evaluation solutions lab-1",
    )
    add_cross_pair(
        "fam-05",
        "fam-08",
        relation="independent",
        template_only=False,
        provenance="synthetic provenance: independent evaluation solutions lab-1",
    )
    add_cross_pair(
        "fam-06",
        "fam-08",
        relation="independent",
        template_only=False,
        provenance="synthetic provenance: independent evaluation solutions lab-1",
    )

    template_groups = (
        ("tuning", "lab-1", LAB1_TEMPLATE, ("tpl-t1", "tpl-t2", "tpl-t3")),
        (
            "evaluation",
            "lab-1",
            LAB1_TEMPLATE,
            ("tpl-e1", "tpl-e2", "tpl-e3", "tpl-e4"),
        ),
        ("evaluation", "lab-2", LAB2_TEMPLATE, ("tpl-e5", "tpl-e6")),
    )
    for split, assignment_id, template_code, names in template_groups:
        ids: list[str] = []
        families: list[str] = []
        for name in names:
            submission_id = f"sub-{name}"
            family_id = f"fam-{name}"
            ids.append(submission_id)
            families.append(family_id)
            add_submission(
                submission_id=submission_id,
                assignment_id=assignment_id,
                family_id=family_id,
                split=split,
                variant="template_only",
                derived_from=None,
                provenance=(
                    f"synthetic: independent submission using only the allowed "
                    f"{assignment_id} template"
                ),
                code=template_code,
            )
        for left_index, left_id in enumerate(ids):
            for right_index in range(left_index + 1, len(ids)):
                right_id = ids[right_index]
                add_pair(
                    pair_id=next_pair_id(),
                    left=left_id,
                    right=right_id,
                    assignment_id=assignment_id,
                    left_family_id=families[left_index],
                    right_family_id=families[right_index],
                    split=split,
                    relation="common_template",
                    template_only=True,
                    provenance=(
                        "synthetic provenance: independent submissions that both use "
                        "only the allowed template"
                    ),
                )

    boilerplate_code = LAB1_TEMPLATE + "\nprint(solve())\n"
    boilerplate_ids = ("sub-bp-1", "sub-bp-2")
    boilerplate_families = ("fam-bp-1", "fam-bp-2")
    for submission_id, family_id in zip(boilerplate_ids, boilerplate_families, strict=True):
        add_submission(
            submission_id=submission_id,
            assignment_id="lab-1",
            family_id=family_id,
            split="evaluation",
            variant="template_with_public_driver",
            derived_from=None,
            provenance=(
                "synthetic: independent solution using the allowed template plus a generic "
                "print(solve()) driver line; the driver is not covered by allowed_template"
            ),
            code=boilerplate_code,
        )
    add_pair(
        pair_id=next_pair_id(),
        left=boilerplate_ids[0],
        right=boilerplate_ids[1],
        assignment_id="lab-1",
        left_family_id=boilerplate_families[0],
        right_family_id=boilerplate_families[1],
        split="evaluation",
        relation="independent",
        template_only=False,
        provenance=(
            "synthetic provenance: independent solutions sharing the allowed template and "
            "a generic print(solve()) driver outside the template; not derived from each other"
        ),
    )

    syntax_code = "def broken(value):\n    return value +\n"
    syntax_ids = ("sub-syntax-1", "sub-syntax-2")
    for index, submission_id in enumerate(syntax_ids, start=1):
        add_submission(
            submission_id=submission_id,
            assignment_id="lab-2",
            family_id="fam-syntax",
            split="evaluation",
            variant="original" if index == 1 else "exact_copy",
            derived_from=None if index == 1 else syntax_ids[0],
            provenance=(
                "synthetic: intentionally invalid code for SyntaxError handling "
                f"({index} of 2 identical copies)"
            ),
            code=syntax_code,
        )
    add_pair(
        pair_id=next_pair_id(),
        left=syntax_ids[0],
        right=syntax_ids[1],
        assignment_id="lab-2",
        left_family_id="fam-syntax",
        right_family_id="fam-syntax",
        split="evaluation",
        relation="exact_copy",
        template_only=False,
        provenance="synthetic provenance: identical syntax-error copies; AST result undefined",
    )

    empty_ids = ("sub-empty-1", "sub-empty-2")
    empty_families = ("fam-empty-1", "fam-empty-2")
    for submission_id, family_id in zip(empty_ids, empty_families, strict=True):
        add_submission(
            submission_id=submission_id,
            assignment_id="lab-1",
            family_id=family_id,
            split="evaluation",
            variant="empty_input",
            derived_from=None,
            provenance="synthetic: empty code edge case for insufficient-data handling",
            code="",
        )
    add_pair(
        pair_id=next_pair_id(),
        left=empty_ids[0],
        right=empty_ids[1],
        assignment_id="lab-1",
        left_family_id=empty_families[0],
        right_family_id=empty_families[1],
        split="evaluation",
        relation="independent",
        template_only=False,
        provenance="synthetic provenance: two empty-code edge cases; union of features is empty",
    )

    return submissions, pairs


def write_jsonl(path: Path, records: list[dict[str, object]]) -> None:
    lines = [json.dumps(record, ensure_ascii=False) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    submissions, pairs = build_corpus()
    write_jsonl(OUTPUT_DIR / "corpus.jsonl", submissions)
    write_jsonl(OUTPUT_DIR / "pairs.jsonl", pairs)
    print(f"wrote {len(submissions)} submissions and {len(pairs)} pairs to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
