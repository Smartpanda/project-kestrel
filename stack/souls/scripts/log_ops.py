#!/usr/bin/env python3
"""Append lessons to S.O.U.L OPS_LOG.md files with FIFO + token_cap eviction and schema checks."""

from __future__ import annotations

import argparse
import datetime
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
VALID_LOG_TYPES = ("user-log", "operations-user-log")
REQUIRED_HEADINGS = (
    "## Standing Calibrations",
    "## Active Anchors",
    "## Recent Operations",
)
MAX_ENTRY_TOKENS = 110
MAX_PINNED_ENTRIES = 2
VALID_LESSON_KINDS = ("INV", "DOM")
VALID_OUTCOMES = ("helped", "hurt", "confounded", "no_effect")

FRONTMATTER_BLOCK_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
HEADING_RE = re.compile(r"^#{1,2}\s+")
BULLET_LINE_RE = re.compile(r"^- \*\*")
BULLET_PARSE_RE = re.compile(
    r"^- \*\*(\d{4}-\d{2}-\d{2})(?: \[([^\]]+)\])?:\*\*\s*(.+?)"
    r"(?:\s+\[(?:kind:)?(INV|DOM)\])?"
    r"(?:\s+\[(?:effect|outcome):(helped|hurt|confounded|no_effect)\])?"
    r"(?:\s+\[pinned\])?$"
)
TUPLE_LINE_RE = re.compile(r"^- \d{4}-\d{2}-\d{2}\s*\|\s*@")
TUPLE_PARSE_RE = re.compile(
    r"^- (\d{4}-\d{2}-\d{2})\s*\|\s*@([^|\s]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|\n]+?)"
    r"(?:\s+\[(?:kind:)?(INV|DOM)\])?"
    r"(?:\s+\[(?:effect|outcome):(helped|hurt|confounded|no_effect)\])?"
    r"(?:\s+\[pinned\])?$"
)
PINNED_SUFFIX_RE = re.compile(r"\s+\[pinned\]$")
TRAILING_KIND_TAG_RE = re.compile(r"\s+\[(?:kind:)?(?P<kind>INV|DOM)\]$")
TRAILING_OUTCOME_TAG_RE = re.compile(
    r"\s+\[(?:effect|outcome):(?P<outcome>helped|hurt|confounded|no_effect)\]$"
)
BRACKETED_METADATA_TAG_RE = re.compile(r"\[(?P<tag>kind|effect|outcome):(?P<val>[^\]\n]*)\]")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ARCHIVE_ENTRY_RE = re.compile(
    r"^- \[evicted:(?P<reason>fifo|token_cap)\]"
    r"(?: \[(?:kind:)?(?P<kind>INV|DOM)\])?"
    r"(?: \[(?:effect|outcome):(?P<outcome>helped|hurt|confounded|no_effect)\])?"
    r"(?: \[(?P<resolution>graduated|wont-graduate):(?P<target>[^\]\n]+)\])?"
    r"(?: \[(?:kind:)?(?P<kind2>INV|DOM)\])?"
    r"(?: \[(?:effect|outcome):(?P<outcome2>helped|hurt|confounded|no_effect)\])?"
    r" (?P<body>.+)$"
)


@dataclass
class OpsLogData:
    soul: str
    log_type: str
    max_recent_entries: int
    token_cap: int
    est_tokens: int
    lines: list[str]
    idx_recent: int
    idx_next: int
    leading_lines: list[str]
    bullets: list[str]
    trailing_lines: list[str]


def est_tokens(text: str) -> int:
    return round(len(text) / 4.0)


def parse_frontmatter(text: str) -> tuple[dict[str, str], int]:
    match = FRONTMATTER_BLOCK_RE.match(text)
    if not match:
        raise ValueError("Missing or malformed leading YAML frontmatter")
    fields: dict[str, str] = {}
    for raw_line in match.group(1).splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if ":" not in stripped:
            raise ValueError(f"Malformed frontmatter line: {raw_line}")
        key, val = stripped.split(":", 1)
        fields[key.strip()] = val.strip().strip('"').strip("'")
    body_start_line = len(match.group(0).splitlines())
    return fields, body_start_line


def _parse_positive_int(fields: dict[str, str], key: str) -> int:
    raw = fields.get(key)
    if raw is None or not re.fullmatch(r"\d+", raw):
        raise ValueError(f"Frontmatter '{key}' must be a positive integer (got {raw!r})")
    value = int(raw)
    if value < 1:
        raise ValueError(f"Frontmatter '{key}' must be >= 1 (got {value})")
    return value


def parse_ops_log(text: str, expected_soul: str | None = None) -> OpsLogData:
    fields, body_start_line = parse_frontmatter(text)

    soul = fields.get("soul", "")
    if not soul:
        raise ValueError("Frontmatter missing 'soul'")
    if expected_soul is not None and soul != expected_soul:
        raise ValueError(f"Frontmatter soul '{soul}' != expected '{expected_soul}'")

    log_type = fields.get("log_type", "")
    if log_type not in VALID_LOG_TYPES:
        raise ValueError(
            f"Frontmatter log_type '{log_type}' not in {', '.join(VALID_LOG_TYPES)}"
        )

    max_recent = _parse_positive_int(fields, "max_recent_entries")
    token_cap = _parse_positive_int(fields, "token_cap")

    lines = text.splitlines()
    heading_indices: dict[str, int] = {}
    for idx in range(body_start_line, len(lines)):
        stripped = lines[idx].strip()
        if stripped in REQUIRED_HEADINGS and stripped not in heading_indices:
            heading_indices[stripped] = idx

    missing = [h for h in REQUIRED_HEADINGS if h not in heading_indices]
    if missing:
        raise ValueError(f"Missing required heading(s): {', '.join(missing)}")

    idx_standing, idx_anchors, idx_recent = (heading_indices[h] for h in REQUIRED_HEADINGS)
    if not (idx_standing < idx_anchors < idx_recent):
        raise ValueError("Required headings are out of order")

    idx_next = len(lines)
    for idx in range(idx_recent + 1, len(lines)):
        if HEADING_RE.match(lines[idx]):
            idx_next = idx
            break

    section = lines[idx_recent + 1 : idx_next]
    bullet_positions = [i for i, line in enumerate(section) if is_recent_bullet(line)]
    if bullet_positions:
        first_b, last_b = bullet_positions[0], bullet_positions[-1]
        leading = section[:first_b]
        bullets = [section[i] for i in bullet_positions]
        trailing = section[last_b + 1 :]
    else:
        leading = []
        bullets = []
        trailing = section

    return OpsLogData(
        soul=soul,
        log_type=log_type,
        max_recent_entries=max_recent,
        token_cap=token_cap,
        est_tokens=est_tokens(text),
        lines=lines,
        idx_recent=idx_recent,
        idx_next=idx_next,
        leading_lines=leading,
        bullets=bullets,
        trailing_lines=trailing,
    )


def validate_ops_log(
    text: str,
    expected_soul: str | None = None,
    expected_max_recent: int | None = None,
    expected_token_cap: int | None = None,
) -> tuple[OpsLogData | None, list[str]]:
    errors: list[str] = []
    try:
        parsed = parse_ops_log(text, expected_soul=expected_soul)
    except ValueError as exc:
        return None, [str(exc)]

    if expected_max_recent is not None and parsed.max_recent_entries != expected_max_recent:
        errors.append(
            f"max_recent_entries={parsed.max_recent_entries} != expected {expected_max_recent}"
        )
    if expected_token_cap is not None and parsed.token_cap != expected_token_cap:
        errors.append(f"token_cap={parsed.token_cap} != expected {expected_token_cap}")

    entry_count = len(parsed.bullets)
    if entry_count < 1 or entry_count > parsed.max_recent_entries:
        errors.append(
            f"Recent Operations bullet count {entry_count} outside 1..{parsed.max_recent_entries}"
        )
    if parsed.est_tokens > parsed.token_cap:
        errors.append(
            f"est_tokens ({parsed.est_tokens}) exceeds token_cap ({parsed.token_cap})"
        )
    pinned_count = sum(1 for b in parsed.bullets if is_pinned(b))
    if pinned_count > MAX_PINNED_ENTRIES:
        errors.append(
            f"pinned entry count ({pinned_count}) exceeds max {MAX_PINNED_ENTRIES}"
        )
    for bullet in parsed.bullets:
        if TUPLE_LINE_RE.match(bullet) and parse_bullet_parts(bullet) is None:
            errors.append(f"Malformed tuple bullet: {bullet}")
        for tag_err in _find_malformed_metadata_tags(bullet):
            errors.append(f"Malformed metadata tag {tag_err} in bullet: {bullet}")
    return parsed, errors


def ops_density_metrics(ops_data: OpsLogData) -> dict[str, object]:
    n = len(ops_data.bullets)
    t = ops_data.est_tokens
    return {
        "entries": n,
        "est_tokens": t,
        "entries_per_100_tokens": round(n / max(t / 100.0, 0.01), 2),
    }


def reassemble_ops_log(data: OpsLogData, bullets: list[str]) -> str:
    new_lines = (
        data.lines[: data.idx_recent + 1]
        + data.leading_lines
        + bullets
        + data.trailing_lines
        + data.lines[data.idx_next :]
    )
    return "\n".join(new_lines) + "\n"


def normalize_lesson(raw_lesson: str) -> str:
    if "\n" in raw_lesson or "\r" in raw_lesson:
        raise ValueError("Lesson text must not contain newlines or carriage returns")
    lesson = raw_lesson.strip()
    if not lesson:
        raise ValueError("Lesson text must not be empty")
    if lesson[-1] not in ".!?":
        lesson += "."
    return lesson


def normalize_scope(raw_scope: str | None) -> str | None:
    if raw_scope is None:
        return None
    if "\n" in raw_scope or "\r" in raw_scope:
        raise ValueError("Scope must not contain newlines or carriage returns")
    scope = raw_scope.strip()
    if not scope:
        raise ValueError("Scope must not be empty when specified")
    if "[" in scope or "]" in scope:
        raise ValueError("Scope must not contain '[' or ']'")
    return scope


def validate_date(raw_date: str | None) -> str:
    if raw_date is None:
        return datetime.date.today().isoformat()
    if not DATE_RE.match(raw_date):
        raise ValueError(f"Date must be YYYY-MM-DD (got {raw_date!r})")
    try:
        datetime.date.fromisoformat(raw_date)
    except ValueError as exc:
        raise ValueError(f"Invalid calendar date {raw_date!r}: {exc}") from exc
    return raw_date


def normalize_lesson_kind(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip().upper()
    if value not in VALID_LESSON_KINDS:
        raise ValueError(
            f"Invalid lesson kind {raw!r} (expected one of {', '.join(VALID_LESSON_KINDS)})"
        )
    return value


def normalize_outcome(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip().lower()
    if value not in VALID_OUTCOMES:
        raise ValueError(
            f"Invalid outcome {raw!r} (expected one of {', '.join(VALID_OUTCOMES)})"
        )
    return value


def _find_malformed_metadata_tags(text: str) -> list[str]:
    bad: list[str] = []
    for match in BRACKETED_METADATA_TAG_RE.finditer(text):
        tag = match.group("tag")
        val = match.group("val")
        if tag == "kind" and val not in VALID_LESSON_KINDS:
            bad.append(match.group(0))
        elif tag in ("effect", "outcome") and val not in VALID_OUTCOMES:
            bad.append(match.group(0))
    return bad


def _strip_trailing_metadata_tags(text: str) -> tuple[str, str | None, str | None]:
    clean = text.rstrip()
    kind: str | None = None
    outcome: str | None = None
    while True:
        km = TRAILING_KIND_TAG_RE.search(clean)
        if km:
            if kind is None:
                kind = km.group("kind")
            clean = clean[: km.start()].rstrip()
            continue
        om = TRAILING_OUTCOME_TAG_RE.search(clean)
        if om:
            if outcome is None:
                outcome = om.group("outcome")
            clean = clean[: om.start()].rstrip()
            continue
        break
    return clean, kind, outcome


def _format_metadata_suffix(kind: str | None = None, outcome: str | None = None) -> str:
    parts: list[str] = []
    if kind:
        parts.append(f" [{kind}]")
    if outcome:
        parts.append(f" [effect:{outcome}]")
    return "".join(parts)


def is_pinned(bullet: str) -> bool:
    return bool(PINNED_SUFFIX_RE.search(bullet.rstrip()))


def strip_pinned_tag(bullet: str) -> str:
    return PINNED_SUFFIX_RE.sub("", bullet.rstrip())


def pop_oldest_unpinned(entries: list[str]) -> str | None:
    for idx, entry in enumerate(entries):
        if not is_pinned(entry):
            return entries.pop(idx)
    return None


def is_recent_bullet(line: str) -> bool:
    return bool(BULLET_LINE_RE.match(line) or TUPLE_LINE_RE.match(line))


def parse_bullet_parts(bullet: str) -> tuple[str, str | None, str] | None:
    clean = strip_pinned_tag(bullet)
    clean, _, _ = _strip_trailing_metadata_tags(clean)
    legacy_match = BULLET_PARSE_RE.match(clean)
    if legacy_match:
        date_str, scope, body = legacy_match.groups()[:3]
        return date_str, scope, body.strip()
    tuple_match = TUPLE_PARSE_RE.match(clean)
    if tuple_match:
        date_str, soul_scope, delta, guard, status = tuple_match.groups()[:5]
        if "/" in soul_scope:
            _, raw_scope = soul_scope.split("/", 1)
            scope = raw_scope.strip() or None
        else:
            scope = None
        body = f"{delta.strip()} | {guard.strip()} | {status.strip()}"
        return date_str, scope, body
    return None


def normalize_tuple_field(raw: str, field_name: str, prefix: str | None = None) -> str:
    if "\n" in raw or "\r" in raw:
        raise ValueError(f"{field_name} must not contain newlines or carriage returns")
    if "|" in raw:
        raise ValueError(f"{field_name} must not contain '|'")
    value = raw.strip()
    if not value:
        raise ValueError(f"{field_name} must not be empty")
    if prefix:
        if not value.startswith(prefix):
            value = f"{prefix}{value}"
        if value == prefix:
            raise ValueError(f"{field_name} must not be empty")
    return value


def normalize_tuple_scope(raw_scope: str | None) -> str | None:
    scope = normalize_scope(raw_scope)
    if scope is None:
        return None
    if "|" in scope:
        raise ValueError("Scope must not contain '|'")
    if "/" in scope:
        raise ValueError("Scope must not contain '/'")
    if re.search(r"\s", scope):
        raise ValueError("Scope must not contain whitespace in tuple format")
    return scope


def format_bullet(
    date_str: str,
    scope: str | None,
    lesson: str,
    pinned: bool = False,
    kind: str | None = None,
    outcome: str | None = None,
) -> str:
    norm_kind = normalize_lesson_kind(kind)
    norm_outcome = normalize_outcome(outcome)
    base = (
        f"- **{date_str} [{scope}]:** {lesson}"
        if scope
        else f"- **{date_str}:** {lesson}"
    )
    suffix = _format_metadata_suffix(norm_kind, norm_outcome)
    return f"{base}{suffix} [pinned]" if pinned else f"{base}{suffix}"


def format_tuple_bullet(
    date_str: str,
    soul: str,
    scope: str | None,
    delta: str,
    guard: str,
    status: str,
    pinned: bool = False,
    kind: str | None = None,
    outcome: str | None = None,
) -> str:
    norm_kind = normalize_lesson_kind(kind)
    norm_outcome = normalize_outcome(outcome)
    target = f"@{soul}/{scope}" if scope else f"@{soul}"
    base = f"- {date_str} | {target} | {delta} | {guard} | {status}"
    suffix = _format_metadata_suffix(norm_kind, norm_outcome)
    return f"{base}{suffix} [pinned]" if pinned else f"{base}{suffix}"


def is_duplicate_latest(latest_bullet: str, new_bullet: str, scope: str | None, lesson: str) -> bool:
    latest_clean, _, _ = _strip_trailing_metadata_tags(strip_pinned_tag(latest_bullet))
    new_clean, _, _ = _strip_trailing_metadata_tags(strip_pinned_tag(new_bullet))
    if latest_clean == new_clean:
        return True
    latest_parts = parse_bullet_parts(latest_clean)
    if not latest_parts:
        return False
    new_parts = parse_bullet_parts(new_clean)
    if new_parts:
        return latest_parts[1] == new_parts[1] and latest_parts[2] == new_parts[2]
    _, existing_scope, existing_body = latest_parts
    lesson_clean, _, _ = _strip_trailing_metadata_tags(lesson)
    return existing_scope == scope and existing_body.strip() == lesson_clean


def render_empty_ops_archive(soul: str) -> str:
    return (
        f"# {soul} — Operations Log Archive\n\n"
        "Cold archive of lessons evicted from `OPS_LOG.md` (not auto-loaded into active context). "
        "Promote recurring rules into `SKILL.md` or workflow `FINDINGS.md`.\n\n"
        "## Archived Entries\n"
    )


def ensure_ops_archive(archive_path: Path, soul: str, *, dry_run: bool = False) -> bool:
    if archive_path.is_file():
        return False
    if not dry_run:
        atomic_write(archive_path, render_empty_ops_archive(soul))
    return True


def _extract_archive_body(line: str) -> str | None:
    match = ARCHIVE_ENTRY_RE.match(line)
    if not match:
        return None
    raw_body = match.group("body").strip()
    clean_body, _, _ = _strip_trailing_metadata_tags(raw_body)
    return clean_body or None


def archive_evicted_entries(
    archive_path: Path, soul: str, evicted_items: list[tuple[str, str]]
) -> int:
    if not evicted_items:
        return 0
    ensure_ops_archive(archive_path, soul)
    existing_text = archive_path.read_text(encoding="utf-8")
    existing_bodies = {
        body
        for line in existing_text.splitlines()
        if (body := _extract_archive_body(line)) is not None
    }
    new_lines: list[str] = []
    for reason, bullet in evicted_items:
        raw_body = (bullet[2:] if bullet.startswith("- ") else bullet).strip()
        clean_body, kind, outcome = _strip_trailing_metadata_tags(raw_body)
        if clean_body and clean_body not in existing_bodies:
            existing_bodies.add(clean_body)
            meta_suffix = _format_metadata_suffix(kind, outcome)
            new_lines.append(f"- [evicted:{reason}]{meta_suffix} {clean_body}")
    if not new_lines:
        return 0
    base = existing_text if (not existing_text or existing_text.endswith("\n")) else existing_text + "\n"
    updated_text = base + "\n".join(new_lines) + "\n"
    atomic_write(archive_path, updated_text)
    return len(new_lines)


def validate_ops_archive(text: str) -> tuple[int, int, list[str]]:
    lines = text.splitlines()
    errors: list[str] = []
    title_indices = [
        idx for idx, line in enumerate(lines)
        if line.startswith("# ") and line[2:].strip()
    ]
    entries_indices = [
        idx for idx, line in enumerate(lines)
        if line.strip() == "## Archived Entries"
    ]
    if not title_indices:
        errors.append("Missing '# ' title heading")
    if not entries_indices:
        errors.append("Missing '## Archived Entries' heading")
        return 0, 0, errors
    idx_entries = entries_indices[0]
    if title_indices and title_indices[0] > idx_entries:
        errors.append("'# ' title heading must precede '## Archived Entries'")

    idx_next = len(lines)
    for idx in range(idx_entries + 1, len(lines)):
        if HEADING_RE.match(lines[idx]):
            idx_next = idx
            break

    ungraduated = 0
    graduated = 0
    for offset, line in enumerate(lines[idx_entries + 1 : idx_next], start=idx_entries + 2):
        if line.lstrip().startswith("- "):
            match = ARCHIVE_ENTRY_RE.match(line)
            body = match.group("body").strip() if match else ""
            if not match or not body or body.startswith("[") or _find_malformed_metadata_tags(body):
                errors.append(
                    f"Line {offset}: malformed archive bullet "
                    f"(expected '- [evicted:fifo|token_cap] ...'): {line}"
                )
                continue
            if match.group("resolution") is not None:
                graduated += 1
            else:
                ungraduated += 1
    return ungraduated, graduated, errors


def normalize_graduate_target(raw_target: str | None) -> str:
    if raw_target is None:
        raise ValueError("--target is required with --graduate")
    if "\n" in raw_target or "\r" in raw_target:
        raise ValueError("Target must not contain newlines or carriage returns")
    if "]" in raw_target:
        raise ValueError("Target must not contain ']'")
    target = raw_target.strip()
    if not target:
        raise ValueError("Target must not be empty")
    return target


def atomic_write(path: Path, content: str) -> None:
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def run_check(root: Path, soul: str | None, *, require_archive: bool = False) -> int:
    if not root.is_dir():
        print(f"ERROR: Root directory does not exist: {root}", file=sys.stderr)
        return 1

    targets: list[tuple[str, Path]] = []
    if soul is not None:
        targets.append((soul, root / soul / "OPS_LOG.md"))
    else:
        for child in sorted(root.iterdir()):
            ops_path = child / "OPS_LOG.md"
            if child.is_dir() and ops_path.is_file():
                targets.append((child.name, ops_path))

    if not targets:
        print(f"ERROR: No OPS_LOG.md files found under {root}", file=sys.stderr)
        return 1

    enforce_archive = require_archive or root.resolve() == DEFAULT_ROOT.resolve()
    all_errors: list[str] = []
    for soul_name, ops_path in targets:
        if not ops_path.is_file():
            all_errors.append(f"{soul_name}: Missing {ops_path}")
            continue
        parsed, errors = validate_ops_log(ops_path.read_text(encoding="utf-8"), expected_soul=soul_name)
        if errors:
            for err in errors:
                all_errors.append(f"{soul_name}: {err}")
        elif parsed is not None:
            print(
                f"OK: {soul_name}/OPS_LOG.md "
                f"(entries={len(parsed.bullets)}/{parsed.max_recent_entries}, "
                f"est_tokens={parsed.est_tokens}/{parsed.token_cap})"
            )

        archive_path = ops_path.parent / "OPS_ARCHIVE.md"
        if archive_path.is_file():
            ungrad, grad, arc_errors = validate_ops_archive(
                archive_path.read_text(encoding="utf-8")
            )
            if arc_errors:
                for err in arc_errors:
                    all_errors.append(f"{soul_name}/OPS_ARCHIVE.md: {err}")
            else:
                print(
                    f"OK: {soul_name}/OPS_ARCHIVE.md "
                    f"(ungraduated={ungrad}, graduated={grad})"
                )
        elif enforce_archive:
            all_errors.append(
                f"{soul_name}: Missing {archive_path} (run with --no-entry to initialize)"
            )

    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


def run_no_entry(args: argparse.Namespace) -> int:
    root = Path(args.root)
    if not root.is_dir():
        print(f"ERROR: Root directory does not exist: {root}", file=sys.stderr)
        return 1

    targets: list[tuple[str, Path]] = []
    if args.soul is not None:
        targets.append((args.soul, root / args.soul / "OPS_LOG.md"))
    else:
        for child in sorted(root.iterdir()):
            ops_path = child / "OPS_LOG.md"
            if child.is_dir() and ops_path.is_file():
                targets.append((child.name, ops_path))

    if not targets:
        print(f"ERROR: No OPS_LOG.md files found under {root}", file=sys.stderr)
        return 1

    prefix = "[DRY-RUN] " if args.dry_run else ""
    all_errors: list[str] = []
    for soul_name, ops_path in targets:
        if not ops_path.is_file():
            all_errors.append(f"{soul_name}: Missing {ops_path}")
            continue
        _, errors = validate_ops_log(ops_path.read_text(encoding="utf-8"), expected_soul=soul_name)
        if errors:
            for err in errors:
                all_errors.append(f"{soul_name}: {err}")
            continue
        archive_path = ops_path.parent / "OPS_ARCHIVE.md"
        created = ensure_ops_archive(archive_path, soul_name, dry_run=args.dry_run)
        if archive_path.is_file():
            _, _, arc_errors = validate_ops_archive(archive_path.read_text(encoding="utf-8"))
            if arc_errors:
                for err in arc_errors:
                    all_errors.append(f"{soul_name}/OPS_ARCHIVE.md: {err}")
                continue
        print(
            f"{prefix}NO-ENTRY: {soul_name}/OPS_LOG.md unchanged "
            f"(archive={'initialized' if created else 'ok'})"
        )

    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


def run_append(args: argparse.Namespace) -> int:
    if not args.soul:
        print("ERROR: --soul is required when appending a lesson", file=sys.stderr)
        return 2

    entry_format = (
        args.format
        if args.format is not None
        else ("tuple" if args.delta is not None else "legacy")
    )

    if entry_format == "legacy":
        if args.delta is not None or args.guard is not None or args.status is not None:
            print(
                "ERROR: --delta, --guard, and --status require --format tuple (or omit --format)",
                file=sys.stderr,
            )
            return 2
        if args.lesson is None:
            print("ERROR: --lesson is required unless --check is specified", file=sys.stderr)
            return 2
        try:
            lesson = normalize_lesson(args.lesson)
            scope = normalize_scope(args.scope)
            date_str = validate_date(args.date)
            kind = normalize_lesson_kind(args.kind)
            outcome = normalize_outcome(args.outcome)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        new_bullet = format_bullet(
            date_str, scope, lesson, pinned=args.pin, kind=kind, outcome=outcome
        )
        dedupe_body = lesson
    else:
        if args.delta is not None and args.lesson is not None:
            print("ERROR: Pass either --delta or --lesson with --format tuple, not both", file=sys.stderr)
            return 2
        if args.delta is None and args.lesson is None:
            print("ERROR: --delta or --lesson is required with --format tuple", file=sys.stderr)
            return 2
        try:
            scope = normalize_tuple_scope(args.scope)
            date_str = validate_date(args.date)
            kind = normalize_lesson_kind(args.kind)
            outcome = normalize_outcome(args.outcome)
            if args.delta is not None:
                delta = normalize_tuple_field(args.delta, "delta", prefix="+")
                guard = normalize_tuple_field(
                    args.guard if args.guard is not None else "!none",
                    "guard",
                    prefix="!",
                )
                status = normalize_tuple_field(
                    args.status if args.status is not None else "active",
                    "status",
                )
            else:
                raw_lesson = args.lesson
                if "\n" in raw_lesson or "\r" in raw_lesson:
                    raise ValueError("Lesson text must not contain newlines or carriage returns")
                if "|" in raw_lesson:
                    parts = raw_lesson.split("|")
                    if len(parts) not in (2, 3):
                        raise ValueError(
                            "Tuple --lesson with '|' must have 2 or 3 '|'-separated fields "
                            "(delta | guard [| status])"
                        )
                    raw_delta = parts[0]
                    raw_guard = args.guard if args.guard is not None else parts[1]
                    raw_status = (
                        args.status
                        if args.status is not None
                        else (parts[2] if len(parts) == 3 else "active")
                    )
                    delta = normalize_tuple_field(raw_delta, "delta", prefix="+")
                    guard = normalize_tuple_field(raw_guard, "guard", prefix="!")
                    status = normalize_tuple_field(raw_status, "status")
                else:
                    delta = normalize_tuple_field(raw_lesson, "delta", prefix="+")
                    guard = normalize_tuple_field(
                        args.guard if args.guard is not None else "!none",
                        "guard",
                        prefix="!",
                    )
                    status = normalize_tuple_field(
                        args.status if args.status is not None else "active",
                        "status",
                    )
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        new_bullet = format_tuple_bullet(
            date_str,
            args.soul,
            scope,
            delta,
            guard,
            status,
            pinned=args.pin,
            kind=kind,
            outcome=outcome,
        )
        dedupe_body = f"{delta} | {guard} | {status}"

    ops_path = Path(args.root) / args.soul / "OPS_LOG.md"
    if not ops_path.is_file():
        print(f"ERROR: Missing OPS_LOG.md: {ops_path}", file=sys.stderr)
        return 1

    try:
        data = parse_ops_log(ops_path.read_text(encoding="utf-8"), expected_soul=args.soul)
    except ValueError as exc:
        print(f"ERROR: Invalid OPS_LOG.md schema ({ops_path}): {exc}", file=sys.stderr)
        return 1

    entry_tokens = est_tokens(new_bullet)
    if entry_tokens > MAX_ENTRY_TOKENS and not args.force:
        print(
            f"ERROR: New entry est_tokens ({entry_tokens}) exceeds {MAX_ENTRY_TOKENS} token_cap gate "
            "(pass --force to override)",
            file=sys.stderr,
        )
        return 2

    if data.bullets and is_duplicate_latest(data.bullets[-1], new_bullet, scope, dedupe_body):
        print("NOOP: duplicate latest entry")
        return 0

    if args.pin:
        pinned_count = sum(1 for b in data.bullets if is_pinned(b))
        if pinned_count >= MAX_PINNED_ENTRIES:
            print(
                f"ERROR: Maximum {MAX_PINNED_ENTRIES} [pinned] entries allowed in OPS_LOG.md; "
                "use --unpin first",
                file=sys.stderr,
            )
            return 2

    entries = list(data.bullets)
    entries.append(new_bullet)
    evicted_items: list[tuple[str, str]] = []

    while len(entries) > data.max_recent_entries:
        evicted = pop_oldest_unpinned(entries)
        if evicted is None:
            print("ERROR: Cannot FIFO-evict when all entries are [pinned]", file=sys.stderr)
            return 2
        evicted_items.append(("fifo", evicted))
        print(f"EVICTED (fifo): {evicted}")

    candidate = reassemble_ops_log(data, entries)
    tokens = est_tokens(candidate)
    while tokens > data.token_cap and len(entries) > 1:
        evicted = pop_oldest_unpinned(entries)
        if evicted is None:
            break
        evicted_items.append(("token_cap", evicted))
        print(f"EVICTED (token_cap): {evicted}")
        candidate = reassemble_ops_log(data, entries)
        tokens = est_tokens(candidate)

    if tokens > data.token_cap and not args.force:
        print(
            f"ERROR: est_tokens ({tokens}) exceeds token_cap ({data.token_cap}) "
            "(pass --force to override)",
            file=sys.stderr,
        )
        return 2

    if not args.dry_run:
        atomic_write(ops_path, candidate)
        archive_path = ops_path.parent / "OPS_ARCHIVE.md"
        if evicted_items:
            archived_n = archive_evicted_entries(archive_path, args.soul, evicted_items)
            print(
                f"ARCHIVED: {archived_n} entry(ies) -> {archive_path} "
                "(promote durable rules to SKILL.md or FINDINGS.md)"
            )
        elif not archive_path.is_file():
            ensure_ops_archive(archive_path, args.soul)

    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(
        f"{prefix}OK: {args.soul}/OPS_LOG.md "
        f"(entries={len(entries)}/{data.max_recent_entries}, est_tokens={tokens}/{data.token_cap})"
    )
    return 0


def run_graduate(args: argparse.Namespace) -> int:
    if not args.soul:
        print("ERROR: --soul is required with --graduate", file=sys.stderr)
        return 2
    raw_sub = args.graduate
    if raw_sub is None or "\n" in raw_sub or "\r" in raw_sub or not raw_sub.strip():
        print("ERROR: --graduate substring must be a non-empty single line", file=sys.stderr)
        return 2
    substring = raw_sub.strip()

    try:
        target = normalize_graduate_target(args.target)
        date_str = validate_date(args.date)
        override_kind = normalize_lesson_kind(args.kind)
        override_outcome = normalize_outcome(args.outcome)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    archive_path = Path(args.root) / args.soul / "OPS_ARCHIVE.md"
    if not archive_path.is_file():
        print(f"ERROR: Missing OPS_ARCHIVE.md: {archive_path}", file=sys.stderr)
        return 2

    lines = archive_path.read_text(encoding="utf-8").splitlines()
    needle = substring.lower()
    matches: list[tuple[int, str, str, str | None, str | None]] = []
    for idx, line in enumerate(lines):
        match = ARCHIVE_ENTRY_RE.match(line)
        if not match or match.group("resolution") is not None:
            continue
        reason = match.group("reason")
        raw_body = match.group("body").strip()
        clean_body, body_kind, body_outcome = _strip_trailing_metadata_tags(raw_body)
        existing_kind = match.group("kind") or match.group("kind2") or body_kind
        existing_outcome = match.group("outcome") or match.group("outcome2") or body_outcome
        if clean_body and needle in clean_body.lower():
            matches.append((idx, reason, clean_body, existing_kind, existing_outcome))

    if not matches:
        print(
            f"ERROR: No ungraduated entries matching {substring!r} in {archive_path}",
            file=sys.stderr,
        )
        return 2

    if len(matches) > 1 and not args.all_matches:
        print(
            f"ERROR: Ambiguous substring {substring!r} matched {len(matches)} ungraduated entries "
            f"in {archive_path} (pass --all-matches to graduate all):",
            file=sys.stderr,
        )
        for _, _, body, _, _ in matches[:5]:
            preview = body if len(body) <= 100 else body[:97] + "..."
            print(f"  - {preview}", file=sys.stderr)
        return 2

    for idx, reason, clean_body, existing_kind, existing_outcome in matches:
        final_kind = override_kind or existing_kind
        final_outcome = override_outcome or existing_outcome
        meta_suffix = _format_metadata_suffix(final_kind, final_outcome)
        lines[idx] = f"- [evicted:{reason}] [graduated:{target}@{date_str}]{meta_suffix} {clean_body}"

    if not args.dry_run:
        atomic_write(archive_path, "\n".join(lines) + "\n")

    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(
        f"{prefix}GRADUATED: {len(matches)} entry(ies) in {args.soul}/OPS_ARCHIVE.md -> {target}@{date_str}"
    )
    return 0


def normalize_dismiss_reason(raw_reason: str | None) -> str:
    if raw_reason is None:
        raise ValueError("--reason is required with --dismiss")
    if "\n" in raw_reason or "\r" in raw_reason:
        raise ValueError("Reason must not contain newlines or carriage returns")
    if "]" in raw_reason:
        raise ValueError("Reason must not contain ']'")
    reason = raw_reason.strip()
    if not reason:
        raise ValueError("Reason must not be empty")
    return reason


def run_unpin(args: argparse.Namespace) -> int:
    if not args.soul:
        print("ERROR: --soul is required with --unpin", file=sys.stderr)
        return 2
    raw_sub = args.unpin
    if raw_sub is None or "\n" in raw_sub or "\r" in raw_sub or not raw_sub.strip():
        print("ERROR: --unpin substring must be a non-empty single line", file=sys.stderr)
        return 2
    substring = raw_sub.strip().lower()

    ops_path = Path(args.root) / args.soul / "OPS_LOG.md"
    if not ops_path.is_file():
        print(f"ERROR: Missing OPS_LOG.md: {ops_path}", file=sys.stderr)
        return 1
    try:
        data = parse_ops_log(ops_path.read_text(encoding="utf-8"), expected_soul=args.soul)
    except ValueError as exc:
        print(f"ERROR: Invalid OPS_LOG.md schema ({ops_path}): {exc}", file=sys.stderr)
        return 1

    matches = [
        idx for idx, bullet in enumerate(data.bullets)
        if is_pinned(bullet) and substring in bullet.lower()
    ]
    if not matches:
        print(f"ERROR: No [pinned] entries matching {args.unpin!r} in {ops_path}", file=sys.stderr)
        return 2
    if len(matches) > 1 and not args.all_matches:
        print(
            f"ERROR: Ambiguous substring {args.unpin!r} matched {len(matches)} pinned entries "
            "(pass --all-matches to unpin all)",
            file=sys.stderr,
        )
        return 2

    entries = list(data.bullets)
    for idx in matches:
        entries[idx] = strip_pinned_tag(entries[idx])
    updated = reassemble_ops_log(data, entries)
    if not args.dry_run:
        atomic_write(ops_path, updated)
    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(f"{prefix}UNPINNED: {len(matches)} entry(ies) in {args.soul}/OPS_LOG.md")
    return 0


def run_dismiss(args: argparse.Namespace) -> int:
    if not args.soul:
        print("ERROR: --soul is required with --dismiss", file=sys.stderr)
        return 2
    raw_sub = args.dismiss
    if raw_sub is None or "\n" in raw_sub or "\r" in raw_sub or not raw_sub.strip():
        print("ERROR: --dismiss substring must be a non-empty single line", file=sys.stderr)
        return 2
    substring = raw_sub.strip()

    try:
        dismiss_reason = normalize_dismiss_reason(args.reason)
        date_str = validate_date(args.date)
        override_kind = normalize_lesson_kind(args.kind)
        override_outcome = normalize_outcome(args.outcome)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    archive_path = Path(args.root) / args.soul / "OPS_ARCHIVE.md"
    if not archive_path.is_file():
        print(f"ERROR: Missing OPS_ARCHIVE.md: {archive_path}", file=sys.stderr)
        return 2

    lines = archive_path.read_text(encoding="utf-8").splitlines()
    needle = substring.lower()
    matches: list[tuple[int, str, str, str | None, str | None]] = []
    for idx, line in enumerate(lines):
        match = ARCHIVE_ENTRY_RE.match(line)
        if not match or match.group("resolution") is not None:
            continue
        evict_reason = match.group("reason")
        raw_body = match.group("body").strip()
        clean_body, body_kind, body_outcome = _strip_trailing_metadata_tags(raw_body)
        existing_kind = match.group("kind") or match.group("kind2") or body_kind
        existing_outcome = match.group("outcome") or match.group("outcome2") or body_outcome
        if clean_body and needle in clean_body.lower():
            matches.append((idx, evict_reason, clean_body, existing_kind, existing_outcome))

    if not matches:
        print(
            f"ERROR: No unresolved entries matching {substring!r} in {archive_path}",
            file=sys.stderr,
        )
        return 2
    if len(matches) > 1 and not args.all_matches:
        print(
            f"ERROR: Ambiguous substring {substring!r} matched {len(matches)} unresolved entries "
            f"in {archive_path} (pass --all-matches to dismiss all)",
            file=sys.stderr,
        )
        return 2

    for idx, evict_reason, clean_body, existing_kind, existing_outcome in matches:
        final_kind = override_kind or existing_kind
        final_outcome = override_outcome or existing_outcome
        meta_suffix = _format_metadata_suffix(final_kind, final_outcome)
        lines[idx] = (
            f"- [evicted:{evict_reason}] [wont-graduate:{dismiss_reason}@{date_str}]"
            f"{meta_suffix} {clean_body}"
        )

    if not args.dry_run:
        atomic_write(archive_path, "\n".join(lines) + "\n")

    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(
        f"{prefix}DISMISSED: {len(matches)} entry(ies) in {args.soul}/OPS_ARCHIVE.md -> {dismiss_reason}@{date_str}"
    )
    return 0


def _cli_kind(raw: str) -> str:
    return raw.strip().upper()


def _cli_outcome(raw: str) -> str:
    return raw.strip().lower()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Append lessons to S.O.U.L OPS_LOG.md files or validate schemas."
    )
    parser.add_argument("--soul", help="Target soul name (e.g. anansi, kestrel, game-modding, game-dev, web-dev)")
    parser.add_argument("--lesson", help="Single-line operational lesson to append")
    parser.add_argument(
        "--format",
        choices=("legacy", "tuple"),
        default=None,
        help="Entry format (auto-selects tuple when --delta is provided; defaults to legacy)",
    )
    parser.add_argument("--delta", help="Tuple +delta (auto-selects --format tuple)")
    parser.add_argument("--guard", default=None, help="Tuple !guard (defaults to !none)")
    parser.add_argument("--status", default=None, help="Tuple status (defaults to active)")
    parser.add_argument("--scope", help="Optional scope tag (e.g. infra, app)")
    parser.add_argument(
        "--kind",
        type=_cli_kind,
        choices=VALID_LESSON_KINDS,
        default=None,
        help="Optional lesson classification tag (INV or DOM)",
    )
    parser.add_argument(
        "--outcome",
        "--effect",
        dest="outcome",
        type=_cli_outcome,
        choices=VALID_OUTCOMES,
        default=None,
        help="Optional observed outcome tag (helped, hurt, confounded, no_effect)",
    )
    parser.add_argument("--date", help="Entry date YYYY-MM-DD (defaults to local today)")
    parser.add_argument("--pin", action="store_true", help="Tag new lesson as [pinned] (max 2 per OPS_LOG.md)")
    parser.add_argument("--unpin", help="Case-insensitive substring matching [pinned] entries in <soul>/OPS_LOG.md")
    parser.add_argument("--force", action="store_true", help="Override 110-token entry and 600-token log gates")
    parser.add_argument("--dry-run", action="store_true", help="Simulate without writing OPS_LOG.md or OPS_ARCHIVE.md")
    parser.add_argument("--check", action="store_true", help="Validate OPS_LOG.md and OPS_ARCHIVE.md schema(s)")
    parser.add_argument(
        "--require-archive",
        action="store_true",
        help="With --check, treat missing OPS_ARCHIVE.md as an error even for non-default roots",
    )
    parser.add_argument(
        "--no-entry",
        action="store_true",
        help="Explicitly record no OPS_LOG.md change; validate OPS_LOG.md and initialize missing OPS_ARCHIVE.md",
    )
    parser.add_argument(
        "--graduate",
        help="Case-insensitive substring matching ungraduated entries in <soul>/OPS_ARCHIVE.md",
    )
    parser.add_argument(
        "--target",
        help="Graduation destination for --graduate (e.g. execution-director/SKILL.md)",
    )
    parser.add_argument(
        "--dismiss",
        help="Case-insensitive substring matching unresolved entries in <soul>/OPS_ARCHIVE.md",
    )
    parser.add_argument(
        "--reason",
        help="Dismissal reason for --dismiss (tagged [wont-graduate:<reason>@YYYY-MM-DD])",
    )
    parser.add_argument(
        "--all-matches",
        action="store_true",
        help="Allow --graduate, --dismiss, or --unpin to update multiple matched entries",
    )
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="Souls root directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.no_entry:
        if (
            args.lesson is not None
            or args.delta is not None
            or args.guard is not None
            or args.status is not None
            or args.format is not None
            or args.scope is not None
            or args.date is not None
            or args.kind is not None
            or args.outcome is not None
            or args.pin
            or args.unpin is not None
            or args.graduate is not None
            or args.target is not None
            or args.dismiss is not None
            or args.reason is not None
            or args.all_matches
            or args.check
            or args.require_archive
        ):
            print(
                "ERROR: --no-entry cannot be combined with --check or mutation flags",
                file=sys.stderr,
            )
            return 2
        return run_no_entry(args)

    if args.check:
        if (
            args.lesson is not None
            or args.scope is not None
            or args.date is not None
            or args.kind is not None
            or args.outcome is not None
            or args.graduate is not None
            or args.target is not None
            or args.dismiss is not None
            or args.reason is not None
            or args.unpin is not None
            or args.pin
            or args.all_matches
            or args.delta is not None
            or args.guard is not None
            or args.status is not None
            or args.format is not None
        ):
            print(
                "ERROR: --check cannot be combined with mutation flags",
                file=sys.stderr,
            )
            return 2
        return run_check(Path(args.root), args.soul, require_archive=args.require_archive)

    if args.require_archive:
        print("ERROR: --require-archive requires --check", file=sys.stderr)
        return 2

    if args.graduate is not None:
        if (
            args.lesson is not None
            or args.scope is not None
            or args.dismiss is not None
            or args.unpin is not None
            or args.delta is not None
            or args.guard is not None
            or args.status is not None
            or args.format is not None
        ):
            print("ERROR: --graduate cannot be combined with --lesson, --scope, --dismiss, --unpin, or tuple flags", file=sys.stderr)
            return 2
        return run_graduate(args)

    if args.dismiss is not None:
        if (
            args.lesson is not None
            or args.scope is not None
            or args.unpin is not None
            or args.delta is not None
            or args.guard is not None
            or args.status is not None
            or args.format is not None
        ):
            print("ERROR: --dismiss cannot be combined with --lesson, --scope, --unpin, or tuple flags", file=sys.stderr)
            return 2
        return run_dismiss(args)

    if args.unpin is not None:
        if (
            args.lesson is not None
            or args.scope is not None
            or args.pin
            or args.delta is not None
            or args.guard is not None
            or args.status is not None
            or args.format is not None
            or args.kind is not None
            or args.outcome is not None
        ):
            print("ERROR: --unpin cannot be combined with --lesson, --scope, --pin, --kind, --outcome, or tuple flags", file=sys.stderr)
            return 2
        return run_unpin(args)

    if args.target is not None or args.reason is not None or args.all_matches:
        print("ERROR: --target, --reason, and --all-matches require --graduate/--dismiss/--unpin", file=sys.stderr)
        return 2

    return run_append(args)


if __name__ == "__main__":
    sys.exit(main())
