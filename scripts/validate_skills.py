#!/usr/bin/env python3
"""Zero-dependency validator for Agent Skills repositories (SKILL.md spec)."""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter, defaultdict

NAME_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
FRONTMATTER_PATTERN = re.compile(r"\A---\r?\n(.*?)\r?\n---", re.S)


def parse_frontmatter_basic(fm: str) -> tuple[dict[str, str], list[str]]:
    """Parse top-level YAML scalars without PyYAML and flag common syntax errors."""
    data: dict[str, str] = {}
    errors: list[str] = []
    lines = fm.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if "\t" in line:
            errors.append(f"Tab character in YAML frontmatter: {line[:60]!r}")
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if line[0].isspace():
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, rest = line.split(":", 1)
        key = key.strip()
        val = rest.strip()
        if val in ("|", ">", "|-", ">-", "|+", ">+"):
            block_lines: list[str] = []
            i += 1
            while i < len(lines) and (not lines[i].strip() or lines[i][0].isspace()):
                block_lines.append(lines[i].strip())
                i += 1
            data[key] = " ".join(x for x in block_lines if x).strip()
            continue
        if val and val[0] not in ('"', "'") and ": " in val:
            errors.append(f"Unquoted ': ' in YAML scalar '{key}': {val[:80]!r}")
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            val = val[1:-1]
        data[key] = val
        i += 1
    return data, errors


def check_broken_links(skill_dir: str, text: str) -> list[str]:
    """Return relative markdown links whose targets do not exist on disk."""
    broken: list[str] = []
    lines_out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines_out.append(line)
    body = re.sub(r"`[^`\n]+`", "", "\n".join(lines_out))
    for match in re.finditer(r"\[[^\]]{1,120}\]\(([^)\s]{1,200})\)", body):
        target = match.group(1)
        if (
            target.startswith(("#", "http://", "https://", "mailto:", "file://", "/", "tel:", "data:"))
            or "{" in target
            or "<" in target
        ):
            continue
        path_part = target.split("#", 1)[0].split("?", 1)[0]
        if not path_part:
            continue
        abs_target = os.path.normpath(os.path.join(skill_dir, path_part))
        if not os.path.exists(abs_target):
            broken.append(target)
    return broken


def validate_repo(root: str) -> dict[str, object]:
    skills: list[str] = []
    nested_git_dirs: list[str] = []
    for dp, dn, fn in os.walk(root):
        if dp == root:
            if ".git" in dn:
                dn.remove(".git")
        else:
            if ".git" in dn:
                nested_git_dirs.append(os.path.relpath(dp, root))
                dn.remove(".git")
        if "SKILL.md" in fn:
            skills.append(os.path.join(dp, "SKILL.md"))
    skills.sort()

    skill_dirs = {os.path.dirname(s) for s in skills}
    nested_skills: list[tuple[str, str]] = []
    for d in sorted(skill_dirs):
        parent = os.path.dirname(d)
        while len(parent) >= len(root):
            if parent in skill_dirs:
                nested_skills.append((os.path.relpath(d, root), os.path.relpath(parent, root)))
                break
            parent = os.path.dirname(parent)

    errors: list[str] = []
    warnings: list[str] = []
    name_map: dict[str, list[str]] = defaultdict(list)
    category_counts: Counter[str] = Counter()
    broken_link_count = 0
    mismatch_count = 0

    for skill_path in skills:
        rel = os.path.relpath(skill_path, root)
        skill_dir = os.path.dirname(skill_path)
        dir_name = os.path.basename(skill_dir)
        category_counts[rel.split(os.sep)[0]] += 1

        raw = open(skill_path, "r", encoding="utf-8", errors="replace").read()
        fm_match = FRONTMATTER_PATTERN.match(raw)
        if not fm_match:
            errors.append(f"[NO_FRONTMATTER] {rel}")
            continue

        data, yaml_errors = parse_frontmatter_basic(fm_match.group(1))
        for err in yaml_errors:
            errors.append(f"[YAML] {rel}: {err}")

        name = data.get("name", "").strip()
        desc = data.get("description", "").strip()

        if not name:
            errors.append(f"[MISSING_NAME] {rel}")
        else:
            name_map[name].append(rel)
            if not NAME_PATTERN.match(name):
                errors.append(f"[BAD_NAME] {rel}: {name!r}")
            if len(name) > 64:
                errors.append(f"[LONG_NAME] {rel}: {len(name)} chars (>64)")
            if name != dir_name:
                mismatch_count += 1
                warnings.append(f"[DIR_MISMATCH] {rel}: dir={dir_name!r} name={name!r}")

        if not desc:
            errors.append(f"[MISSING_DESC] {rel}")
        elif len(desc) > 1024:
            errors.append(f"[LONG_DESC] {rel}: {len(desc)} chars (>1024)")

        broken = check_broken_links(skill_dir, raw)
        if broken:
            broken_link_count += len(broken)
            warnings.append(f"[BROKEN_LINKS] {rel}: {len(broken)} ({', '.join(broken[:3])})")

    duplicates = {k: v for k, v in sorted(name_map.items()) if len(v) > 1}
    for name, paths in duplicates.items():
        errors.append(f"[DUPLICATE_NAME] {name!r}: {' | '.join(paths)}")
    for child, parent in nested_skills:
        errors.append(f"[NESTED_SKILL] {child} inside {parent}")
    for gdir in nested_git_dirs:
        errors.append(f"[EMBEDDED_GIT] {gdir}")

    return {
        "total_files": len(skills),
        "unique_names": len(name_map),
        "category_counts": dict(sorted(category_counts.items())),
        "errors": errors,
        "warnings": warnings,
        "yaml_errors": sum(1 for e in errors if e.startswith("[YAML]")),
        "duplicates": len(duplicates),
        "nested_skills": len(nested_skills),
        "embedded_git": len(nested_git_dirs),
        "dir_mismatches": mismatch_count,
        "broken_links": broken_link_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Agent Skills repository.")
    parser.add_argument(
        "--root",
        default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        help="Repository root directory.",
    )
    parser.add_argument("--strict", action="store_true", help="Exit 1 on errors.")
    parser.add_argument("--show-warnings", action="store_true", help="Print warning lines.")
    args = parser.parse_args()

    result = validate_repo(os.path.abspath(args.root))
    print(f"Total SKILL.md files : {result['total_files']}")
    print(f"Unique skill names   : {result['unique_names']}")
    print(f"Categories           : {result['category_counts']}")
    print(f"Errors               : {len(result['errors'])}")
    print(f"  YAML syntax        : {result['yaml_errors']}")
    print(f"  Duplicate names    : {result['duplicates']}")
    print(f"  Nested skills      : {result['nested_skills']}")
    print(f"  Embedded .git dirs : {result['embedded_git']}")
    print(f"Warnings             : {len(result['warnings'])}")
    print(f"  Dir/name mismatch  : {result['dir_mismatches']}")
    print(f"  Broken rel links   : {result['broken_links']}")

    if result["errors"]:
        print("\nErrors:")
        for line in result["errors"]:
            print(f"  {line}")
    if args.show_warnings and result["warnings"]:
        print("\nWarnings:")
        for line in result["warnings"][:50]:
            print(f"  {line}")

    if args.strict and result["errors"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
