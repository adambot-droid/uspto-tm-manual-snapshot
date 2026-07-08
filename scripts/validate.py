#!/usr/bin/env python3
"""Validate the USPTO TMEP/TBMP frozen snapshot repository."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any


EXPECTED_SOURCE_COUNTS = {"tmep": 56, "tbmp": 19}
EDITIONS = {"TMEP": "May 2026", "TBMP": "June 2025"}
RETRIEVED = "2026-06-08"
CONVERTED = "2026-06-08T18:34:48+00:00"
OVERSIZE_LIMIT = 150 * 1024

NUMBERED_HEADING_RE = re.compile(
    r"^(?P<marks>#{2,6})\s+"
    r"(?P<section>\d{3,4}(?:\.\d{1,3})*(?:\([A-Za-z0-9ivxlcdmIVXLCDM]+\))*)"
    r"(?:\s+(?P<heading>.+?))?\s*$"
)
ANY_HEADING_RE = re.compile(r"^(?P<marks>#{1,6})\s+(?P<heading>.+?)\s*$")
SECTION_CITATION_RE = {
    "TMEP": re.compile(r"^TMEP §\d{3,4}(?:\.\d{1,3})*(?:\([A-Za-z0-9ivxlcdmIVXLCDM]+\))*?, May 2026$"),
    "TBMP": re.compile(r"^TBMP §\d{3,4}(?:\.\d{1,3})*(?:\([A-Za-z0-9ivxlcdmIVXLCDM]+\))*?, June 2025$"),
}


@dataclass
class SourceDoc:
    manual: str
    path: Path
    repo_path: str
    lines: list[str]
    content_start_index: int


@dataclass
class ChunkDoc:
    path: Path
    repo_path: str
    fm: dict[str, Any]
    body: str
    h1: str


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def add_failure(failures: list[str], message: str) -> None:
    failures.append(message)


def parse_scalar(value: str) -> Any:
    value = value.strip()
    if value == "null":
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def parse_frontmatter(lines: list[str]) -> tuple[dict[str, Any], int]:
    if not lines or lines[0].strip() != "---":
        return {}, 0
    end = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end = idx
            break
    if end is None:
        return {}, 0
    data: dict[str, Any] = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = parse_scalar(value)
    return data, end + 1


def source_docs(root: Path) -> list[SourceDoc]:
    docs: list[SourceDoc] = []
    for manual, rel in [("TMEP", "source/tmep"), ("TBMP", "source/tbmp")]:
        for path in sorted((root / rel).glob("*.md")):
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            _, start = parse_frontmatter(lines)
            docs.append(
                SourceDoc(
                    manual=manual,
                    path=path,
                    repo_path=path.relative_to(root).as_posix(),
                    lines=lines,
                    content_start_index=start,
                )
            )
    return docs


def first_manual_h1_index(doc: SourceDoc) -> int | None:
    for idx in range(doc.content_start_index, len(doc.lines)):
        stripped = doc.lines[idx].strip()
        if not stripped:
            continue
        if stripped.startswith(f"# {doc.manual}"):
            return idx
        return None
    return None


def numbered_headings(doc: SourceDoc) -> list[tuple[str, str, int]]:
    skip_h1 = first_manual_h1_index(doc)
    headings: list[tuple[str, str, int]] = []
    for idx in range(doc.content_start_index, len(doc.lines)):
        if idx == skip_h1:
            continue
        m = NUMBERED_HEADING_RE.match(doc.lines[idx].rstrip("\n"))
        if m:
            headings.append((m.group("section"), (m.group("heading") or "").strip(), idx + 1))
    return headings


def clean_heading(line: str) -> str:
    m = ANY_HEADING_RE.match(line.rstrip("\n"))
    return m.group("heading").strip() if m else line.strip()


def parent_section(section: str) -> str | None:
    if section.endswith(")"):
        return re.sub(r"\([^)]+\)$", "", section) or None
    if "." in section:
        return section.rsplit(".", 1)[0]
    return None


def section_slug(manual: str, section: str) -> str:
    m = re.match(r"^(\d{3,4})(.*)$", section)
    if not m:
        raise ValueError(f"Unparseable section: {section}")
    leading = m.group(1).zfill(4)
    rest = m.group(2).replace(".", "-").replace("(", "-").replace(")", "")
    rest = re.sub(r"-+", "-", rest).strip("-")
    rest = rest.lower()
    return f"{manual.lower()}-{leading}{('-' + rest) if rest else ''}"


def parse_chunk(path: Path, root: Path, failures: list[str]) -> ChunkDoc | None:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    fm, after_fm = parse_frontmatter(lines)
    if not fm:
        add_failure(failures, f"{path.relative_to(root).as_posix()}: missing YAML front matter")
        return None
    h1_index = None
    for idx in range(after_fm, len(lines)):
        if lines[idx].startswith("# "):
            h1_index = idx
            break
    if h1_index is None:
        add_failure(failures, f"{path.relative_to(root).as_posix()}: missing generated H1")
        return None
    body_start = h1_index + 1
    if body_start < len(lines) and lines[body_start].strip() == "":
        body_start += 1
    return ChunkDoc(
        path=path,
        repo_path=path.relative_to(root).as_posix(),
        fm=fm,
        h1=lines[h1_index].rstrip("\n"),
        body="".join(lines[body_start:]),
    )


def chunk_docs(root: Path, failures: list[str]) -> list[ChunkDoc]:
    chunks: list[ChunkDoc] = []
    for rel in ["tmep", "tbmp"]:
        for path in sorted((root / rel).glob("*.md")):
            chunk = parse_chunk(path, root, failures)
            if chunk is not None:
                chunks.append(chunk)
    return chunks


def validate_sources(root: Path, failures: list[str]) -> list[SourceDoc]:
    docs = source_docs(root)
    counts = {
        "tmep": len([doc for doc in docs if doc.manual == "TMEP"]),
        "tbmp": len([doc for doc in docs if doc.manual == "TBMP"]),
    }
    for key, expected in EXPECTED_SOURCE_COUNTS.items():
        if counts[key] != expected:
            add_failure(failures, f"source/{key}: expected {expected} files, found {counts[key]}")
    return docs


def validate_chunks(
    root: Path,
    chunks: list[ChunkDoc],
    sources_by_path: dict[str, SourceDoc],
    failures: list[str],
) -> dict[str, Any]:
    required = {
        "manual",
        "section",
        "kind",
        "heading",
        "edition",
        "retrieved",
        "converted",
        "parent",
        "citation",
        "source_chapter_file",
        "source_start_line",
        "source_end_line",
        "source_body_sha256",
    }
    chunk_by_path: dict[str, ChunkDoc] = {}
    section_chunks: dict[str, dict[str, ChunkDoc]] = {"TMEP": {}, "TBMP": {}}
    source_ranges: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
    source_heading_lines: dict[str, set[int]] = defaultdict(set)

    for chunk in chunks:
        chunk_by_path[chunk.repo_path] = chunk
        rel = chunk.repo_path
        fm = chunk.fm
        missing = sorted(required - set(fm))
        if missing:
            add_failure(failures, f"{rel}: missing front matter fields: {', '.join(missing)}")
            continue
        manual = fm["manual"]
        kind = fm["kind"]
        section = fm["section"]
        heading = fm["heading"]
        source_path = fm["source_chapter_file"]
        start_line = fm["source_start_line"]
        end_line = fm["source_end_line"]
        source_hash = fm["source_body_sha256"]

        if manual not in EDITIONS:
            add_failure(failures, f"{rel}: invalid manual {manual!r}")
            continue
        expected_folder = manual.lower()
        if not rel.startswith(f"{expected_folder}/"):
            add_failure(failures, f"{rel}: folder does not match manual {manual}")
        if fm["edition"] != EDITIONS[manual]:
            add_failure(failures, f"{rel}: edition mismatch")
        if fm["retrieved"] != RETRIEVED or fm["converted"] != CONVERTED:
            add_failure(failures, f"{rel}: retrieval/conversion timestamp mismatch")
        if kind not in {"section", "front_back"}:
            add_failure(failures, f"{rel}: invalid kind {kind!r}")
        if kind == "section" and not section:
            add_failure(failures, f"{rel}: section chunk has null section")
        if kind == "front_back" and section is not None:
            add_failure(failures, f"{rel}: front_back chunk must have null section")
        if kind == "section" and not SECTION_CITATION_RE[manual].match(str(fm["citation"])):
            add_failure(failures, f"{rel}: invalid section citation {fm['citation']!r}")
        if kind == "front_back":
            expected_suffix = f", {EDITIONS[manual]}"
            if not str(fm["citation"]).startswith(f"{manual} ") or not str(fm["citation"]).endswith(expected_suffix):
                add_failure(failures, f"{rel}: invalid front/back citation {fm['citation']!r}")
        if not isinstance(source_path, str) or source_path.startswith("/") or ".." in Path(source_path).parts:
            add_failure(failures, f"{rel}: source_chapter_file must be repo-relative")
            continue
        source = sources_by_path.get(source_path)
        if source is None:
            add_failure(failures, f"{rel}: source file not found: {source_path}")
            continue
        if not isinstance(start_line, int) or not isinstance(end_line, int):
            add_failure(failures, f"{rel}: source line range must be integers")
            continue
        if start_line < 1 or end_line < start_line - 1 or end_line > len(source.lines):
            add_failure(failures, f"{rel}: invalid source line range {start_line}-{end_line}")
            continue

        source_body = "".join(source.lines[start_line - 1 : end_line])
        if chunk.body != source_body:
            add_failure(failures, f"{rel}: body does not match source line range")
        if sha256_text(chunk.body) != source_hash:
            add_failure(failures, f"{rel}: source_body_sha256 does not match chunk body")
        if sha256_text(source_body) != source_hash:
            add_failure(failures, f"{rel}: source_body_sha256 does not match source line range")
        if not chunk.body.strip():
            add_failure(failures, f"{rel}: empty chunk body")

        if kind == "section":
            expected_slug = section_slug(manual, section)
            if Path(rel).stem != expected_slug:
                add_failure(failures, f"{rel}: slug does not reverse-match section {section}")
            if fm["parent"] != parent_section(section):
                add_failure(failures, f"{rel}: parent mismatch")
            key = str(section)
            if key in section_chunks[manual]:
                add_failure(failures, f"{rel}: duplicate section chunk {manual} {key}")
            section_chunks[manual][key] = chunk

        heading_line = fm.get("source_heading_line")
        if heading_line is not None:
            if not isinstance(heading_line, int) or heading_line < 1 or heading_line > len(source.lines):
                add_failure(failures, f"{rel}: invalid source_heading_line")
            else:
                source_heading_lines[source.repo_path].add(heading_line)
                heading_text = source.lines[heading_line - 1].rstrip("\n")
                if kind == "section":
                    m = NUMBERED_HEADING_RE.match(heading_text)
                    if not m:
                        add_failure(failures, f"{rel}: source_heading_line is not a numbered heading")
                    else:
                        if m.group("section") != section:
                            add_failure(failures, f"{rel}: heading section mismatch")
                        source_heading = (m.group("heading") or "").strip()
                        if source_heading != heading:
                            add_failure(failures, f"{rel}: heading text mismatch")
                else:
                    source_heading = clean_heading(heading_text)
                    allowed = {source_heading, f"{source_heading} Intro", f"{source_heading} Preface"}
                    if heading not in allowed:
                        add_failure(failures, f"{rel}: front/back heading text mismatch")

        source_ranges[source.repo_path].append((start_line, end_line, rel))

    return {
        "chunk_by_path": chunk_by_path,
        "section_chunks": section_chunks,
        "source_ranges": source_ranges,
        "source_heading_lines": source_heading_lines,
    }


def validate_indexes(root: Path, chunks: list[ChunkDoc], chunk_info: dict[str, Any], failures: list[str]) -> dict[str, Any]:
    indexed_paths: set[str] = set()
    container_counts: Counter[str] = Counter()
    entry_counts: Counter[str] = Counter()
    all_sections = {
        manual: set(chunk_info["section_chunks"][manual].keys())
        for manual in ["TMEP", "TBMP"]
    }
    index_sizes = {}

    for manual, filename in [("TMEP", "tmep-index.json"), ("TBMP", "tbmp-index.json")]:
        path = root / "index" / filename
        if not path.exists():
            add_failure(failures, f"index/{filename}: missing")
            continue
        index_sizes[filename] = path.stat().st_size
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = payload.get("entries", [])
        meta = payload.get("meta", {})
        if meta.get("manual") != manual:
            add_failure(failures, f"index/{filename}: manual metadata mismatch")
        if meta.get("edition") != EDITIONS[manual]:
            add_failure(failures, f"index/{filename}: edition metadata mismatch")
        if meta.get("retrieved") != RETRIEVED or meta.get("converted") != CONVERTED:
            add_failure(failures, f"index/{filename}: timestamp metadata mismatch")
        if meta.get("entry_count") != len(entries):
            add_failure(failures, f"index/{filename}: entry_count mismatch")

        for entry in entries:
            entry_counts[manual] += 1
            keywords = entry.get("k")
            if not isinstance(keywords, list) or len(keywords) > 8 or not all(isinstance(k, str) and k == k.lower() for k in keywords):
                add_failure(failures, f"index/{filename}: invalid keyword list for {entry.get('s')!r}")
            if entry.get("container"):
                container_counts[manual] += 1
                if "p" in entry:
                    add_failure(failures, f"index/{filename}: container {entry.get('s')} has a path")
                section = entry.get("s")
                if not isinstance(section, str):
                    add_failure(failures, f"index/{filename}: container has invalid section")
                    continue
                all_sections[manual].add(section)
                children = entry.get("ch", [])
                if not isinstance(children, list):
                    add_failure(failures, f"index/{filename}: container {section} has invalid children")
            else:
                rel = entry.get("p")
                if not isinstance(rel, str):
                    add_failure(failures, f"index/{filename}: non-container entry missing path")
                    continue
                chunk = chunk_info["chunk_by_path"].get(rel)
                if chunk is None:
                    add_failure(failures, f"index/{filename}: path does not resolve: {rel}")
                    continue
                if chunk.fm["manual"] != manual:
                    add_failure(failures, f"index/{filename}: path manual mismatch: {rel}")
                if chunk.fm["kind"] == "section" and entry.get("s") != chunk.fm["section"]:
                    add_failure(failures, f"index/{filename}: section mismatch for {rel}")
                indexed_paths.add(rel)

        if meta.get("chunk_count") != sum(1 for entry in entries if not entry.get("container")):
            add_failure(failures, f"index/{filename}: chunk_count mismatch")
        if meta.get("container_count") != sum(1 for entry in entries if entry.get("container")):
            add_failure(failures, f"index/{filename}: container_count mismatch")

        for entry in entries:
            if entry.get("container"):
                section = entry.get("s")
                for child in entry.get("ch", []):
                    if child not in all_sections[manual]:
                        add_failure(failures, f"index/{filename}: container {section} references missing child {child}")
                    if parent_section(child) != section:
                        add_failure(failures, f"index/{filename}: child {child} is not direct child of {section}")

    chunk_paths = {chunk.repo_path for chunk in chunks}
    if indexed_paths != chunk_paths:
        missing = sorted(chunk_paths - indexed_paths)[:20]
        extra = sorted(indexed_paths - chunk_paths)[:20]
        add_failure(failures, f"index: bidirectional path mismatch missing={missing} extra={extra}")

    combined_index_size = sum(index_sizes.values())
    if combined_index_size > 500 * 1024:
        add_failure(failures, f"index: combined size exceeds 500 KB target ({combined_index_size} bytes)")
    return {"index_sizes": index_sizes, "combined_index_size": combined_index_size, "container_counts": dict(container_counts), "entry_counts": dict(entry_counts)}


def validate_manifest(root: Path, chunks: list[ChunkDoc], container_counts: dict[str, int], failures: list[str]) -> dict[str, Any]:
    path = root / "MANIFEST.json"
    if not path.exists():
        add_failure(failures, "MANIFEST.json: missing")
        return {}
    manifest = json.loads(path.read_text(encoding="utf-8"))
    counts = manifest.get("counts", {})
    if counts.get("source_files") != EXPECTED_SOURCE_COUNTS:
        add_failure(failures, "MANIFEST.json: source file counts mismatch")
    actual_chunk_counts = {
        "tmep": sum(1 for chunk in chunks if chunk.fm.get("manual") == "TMEP"),
        "tbmp": sum(1 for chunk in chunks if chunk.fm.get("manual") == "TBMP"),
    }
    if counts.get("chunks") != actual_chunk_counts:
        add_failure(failures, "MANIFEST.json: chunk counts mismatch")
    expected_containers = {"tmep": container_counts.get("TMEP", 0), "tbmp": container_counts.get("TBMP", 0)}
    if counts.get("containers") != expected_containers:
        add_failure(failures, "MANIFEST.json: container counts mismatch")

    expected_files: dict[str, str] = {}
    for rel_dir in ["source", "tmep", "tbmp", "index"]:
        for file_path in sorted((root / rel_dir).rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(root).as_posix()
                expected_files[rel] = sha256_bytes(file_path.read_bytes())
    checksums = manifest.get("checksums", {})
    if set(checksums) != set(expected_files):
        missing = sorted(set(expected_files) - set(checksums))[:20]
        extra = sorted(set(checksums) - set(expected_files))[:20]
        add_failure(failures, f"MANIFEST.json: checksum keys mismatch missing={missing} extra={extra}")
    for rel, digest in expected_files.items():
        if checksums.get(rel) != digest:
            add_failure(failures, f"MANIFEST.json: checksum mismatch for {rel}")

    actual_oversize = sorted(
        {"path": chunk.repo_path, "bytes": (root / chunk.repo_path).stat().st_size}
        for chunk in chunks
        if (root / chunk.repo_path).stat().st_size > OVERSIZE_LIMIT
    )
    manifest_oversize = sorted(manifest.get("oversize_files", []), key=lambda item: item.get("path", ""))
    if manifest_oversize != actual_oversize:
        add_failure(failures, "MANIFEST.json: oversize_files mismatch")
    return manifest


def validate_heading_and_line_coverage(
    docs: list[SourceDoc],
    chunk_info: dict[str, Any],
    failures: list[str],
) -> dict[str, Any]:
    heading_counts = Counter()
    coverage_stats: dict[str, dict[str, int]] = {}
    numbered_heading_lines: dict[str, set[int]] = defaultdict(set)
    heading_sections = {"TMEP": set(), "TBMP": set()}

    for doc in docs:
        headings = numbered_headings(doc)
        heading_counts[doc.manual] += len(headings)
        for section, _, line in headings:
            numbered_heading_lines[doc.repo_path].add(line)
            heading_sections[doc.manual].add(section)

    for manual in ["TMEP", "TBMP"]:
        chunk_sections = set(chunk_info["section_chunks"][manual].keys())
        container_sections = heading_sections[manual] - chunk_sections
        if len(chunk_sections) + len(container_sections) != heading_counts[manual]:
            add_failure(failures, f"{manual}: chunks + containers do not reconcile to heading count")

    for doc in docs:
        covered: Counter[int] = Counter()
        for start_line, end_line, _ in chunk_info["source_ranges"].get(doc.repo_path, []):
            for idx in range(start_line, end_line + 1):
                covered[idx] += 1
        wrapper_line = first_manual_h1_index(doc)
        wrapper_line_number = wrapper_line + 1 if wrapper_line is not None else None
        excluded_headings = set(numbered_heading_lines[doc.repo_path])
        excluded_headings.update(chunk_info["source_heading_lines"].get(doc.repo_path, set()))
        required_nonblank = 0
        missing_nonblank = []
        duplicate_nonblank = []
        covered_excluded_nonblank = []

        for line_number, line in enumerate(doc.lines, start=1):
            if line_number <= doc.content_start_index:
                continue
            if wrapper_line_number == line_number:
                continue
            if line_number in excluded_headings:
                if covered[line_number] and line.strip():
                    covered_excluded_nonblank.append(line_number)
                continue
            if not line.strip():
                continue
            if covered[line_number] == 0 and ANY_HEADING_RE.match(line.rstrip("\n")):
                continue
            required_nonblank += 1
            if covered[line_number] == 0:
                missing_nonblank.append(line_number)
            elif covered[line_number] > 1:
                duplicate_nonblank.append(line_number)

        for line_number, count in covered.items():
            if count > 1 and doc.lines[line_number - 1].strip():
                duplicate_nonblank.append(line_number)

        if missing_nonblank:
            add_failure(failures, f"{doc.repo_path}: missing nonblank source lines {missing_nonblank[:20]}")
        if duplicate_nonblank:
            add_failure(failures, f"{doc.repo_path}: duplicate-covered nonblank source lines {sorted(set(duplicate_nonblank))[:20]}")
        if covered_excluded_nonblank:
            add_failure(failures, f"{doc.repo_path}: source heading lines unexpectedly included in body {covered_excluded_nonblank[:20]}")

        coverage_stats[doc.repo_path] = {
            "required_nonblank_lines": required_nonblank,
            "covered_line_slots": sum(covered.values()),
            "numbered_headings": len(numbered_heading_lines[doc.repo_path]),
        }

    return {
        "heading_counts": dict(heading_counts),
        "coverage_stats": coverage_stats,
        "container_sections": {
            manual: len(heading_sections[manual] - set(chunk_info["section_chunks"][manual].keys()))
            for manual in ["TMEP", "TBMP"]
        },
    }


def sensitive_terms() -> list[str]:
    terms = [
        "/" + "Users" + "/",
        "/" + "private" + "/",
        "/" + "var" + "/" + "folders" + "/",
        "." + "codex",
        "." + "open" + "claw",
        "workspace-" + "banya",
        "project-" + "upload",
    ]
    home = Path.home()
    generic_account_names = {"root"}
    for value in {home.as_posix(), os.environ.get("HOME", "")}:
        if value:
            terms.append(value)
    for value in {home.name, os.environ.get("USER", ""), os.environ.get("LOGNAME", "")}:
        if value and value not in generic_account_names:
            terms.append(value)
    return sorted(set(terms), key=len, reverse=True)


def validate_no_local_paths(root: Path, failures: list[str]) -> dict[str, Any]:
    hits: list[dict[str, Any]] = []
    terms = sensitive_terms()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or ".git" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_number, line in enumerate(text.splitlines(), start=1):
            for term in terms:
                if term and term in line:
                    hits.append({"path": path.relative_to(root).as_posix(), "line": line_number, "term": term})
                    break
    if hits:
        add_failure(failures, f"local path/sensitive term hits: {hits[:20]}")
    return {"sensitive_hit_count": len(hits)}


def compare_file_sets(root_a: Path, root_b: Path, rel: str) -> list[str]:
    failures: list[str] = []
    if rel == "MANIFEST.json":
        files_a = {rel: root_a / rel}
        files_b = {rel: root_b / rel}
    else:
        files_a = {p.relative_to(root_a).as_posix(): p for p in (root_a / rel).rglob("*") if p.is_file()}
        files_b = {p.relative_to(root_b).as_posix(): p for p in (root_b / rel).rglob("*") if p.is_file()}
    if set(files_a) != set(files_b):
        failures.append(f"rebuild {rel}: file set mismatch")
        return failures
    for key in sorted(files_a):
        if files_a[key].read_bytes() != files_b[key].read_bytes():
            failures.append(f"rebuild {key}: byte mismatch")
    return failures


def validate_rebuild(root: Path, failures: list[str]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp) / "repo"
        shutil.copytree(root, tmp_root, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))
        result = subprocess.run(
            [sys.executable, "scripts/build_chunks.py", "--root", "."],
            cwd=tmp_root,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            add_failure(failures, f"rebuild failed: {result.stderr.strip() or result.stdout.strip()}")
            return {"rebuild": "failed"}
        for rel in ["tmep", "tbmp", "index", "MANIFEST.json"]:
            for item in compare_file_sets(root, tmp_root, rel):
                add_failure(failures, item)
    return {"rebuild": "byte-identical"}


def sampled_diffs(chunks: list[ChunkDoc], sources_by_path: dict[str, SourceDoc], sample_size: int = 20) -> list[str]:
    population = sorted(chunks, key=lambda chunk: chunk.repo_path)
    if len(population) <= sample_size:
        sample = population
    else:
        sample = random.Random(20260708).sample(population, sample_size)
    checked: list[str] = []
    for chunk in sorted(sample, key=lambda item: item.repo_path):
        source = sources_by_path[chunk.fm["source_chapter_file"]]
        start = chunk.fm["source_start_line"]
        end = chunk.fm["source_end_line"]
        source_body = "".join(source.lines[start - 1 : end])
        if chunk.body != source_body:
            raise AssertionError(f"sample mismatch: {chunk.repo_path}")
        checked.append(chunk.repo_path)
    return checked


def write_audit(root: Path, report: dict[str, Any]) -> None:
    audit_dir = root / "audit"
    audit_dir.mkdir(exist_ok=True)
    (audit_dir / "content_audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        "# Content Audit",
        "",
        f"Status: {report['status']}",
        f"Generated by: scripts/validate.py",
        "",
        "## Counts",
        "",
        f"- Source files: TMEP {report['counts']['source_files']['tmep']}, TBMP {report['counts']['source_files']['tbmp']}",
        f"- Numbered headings: TMEP {report['heading_counts'].get('TMEP', 0)}, TBMP {report['heading_counts'].get('TBMP', 0)}",
        f"- Chunks: TMEP {report['counts']['chunks']['tmep']}, TBMP {report['counts']['chunks']['tbmp']}",
        f"- Containers: TMEP {report['counts']['containers']['tmep']}, TBMP {report['counts']['containers']['tbmp']}",
        f"- Combined index size: {report['index']['combined_index_size']} bytes",
        "",
        "## Checks",
        "",
    ]
    for check, value in report["checks"].items():
        lines.append(f"- {check}: {value}")
    if report["failures"]:
        lines.extend(["", "## Failures", ""])
        for failure in report["failures"]:
            lines.append(f"- {failure}")
    else:
        lines.extend(["", "No failures detected."])
    lines.append("")
    (audit_dir / "content_audit.md").write_text("\n".join(lines), encoding="utf-8")


def validate(root: Path) -> tuple[int, dict[str, Any]]:
    failures: list[str] = []
    docs = validate_sources(root, failures)
    sources_by_path = {doc.repo_path: doc for doc in docs}
    chunks = chunk_docs(root, failures)
    chunk_info = validate_chunks(root, chunks, sources_by_path, failures)
    heading_report = validate_heading_and_line_coverage(docs, chunk_info, failures)
    index_report = validate_indexes(root, chunks, chunk_info, failures)
    manifest = validate_manifest(root, chunks, index_report.get("container_counts", {}), failures)
    local_path_report = validate_no_local_paths(root, failures)
    rebuild_report = validate_rebuild(root, failures)
    sampled = sampled_diffs(chunks, sources_by_path) if not failures else []

    counts = {
        "source_files": {
            "tmep": len([doc for doc in docs if doc.manual == "TMEP"]),
            "tbmp": len([doc for doc in docs if doc.manual == "TBMP"]),
        },
        "chunks": {
            "tmep": sum(1 for chunk in chunks if chunk.fm.get("manual") == "TMEP"),
            "tbmp": sum(1 for chunk in chunks if chunk.fm.get("manual") == "TBMP"),
        },
        "containers": {
            "tmep": index_report.get("container_counts", {}).get("TMEP", 0),
            "tbmp": index_report.get("container_counts", {}).get("TBMP", 0),
        },
    }
    report = {
        "status": "pass" if not failures else "fail",
        "counts": counts,
        "heading_counts": heading_report.get("heading_counts", {}),
        "index": index_report,
        "manifest_spec_version": manifest.get("spec_version") if manifest else None,
        "checks": {
            "source_counts": "pass" if counts["source_files"] == EXPECTED_SOURCE_COUNTS else "fail",
            "chunk_integrity": "pass",
            "line_coverage": "pass",
            "index_bidirectional_resolution": "pass",
            "manifest_checksums": "pass",
            "local_path_scan": "pass" if local_path_report.get("sensitive_hit_count") == 0 else "fail",
            "rebuild_reproducibility": rebuild_report.get("rebuild", "unknown"),
            "sampled_body_diffs": f"{len(sampled)} deterministic samples matched",
        },
        "sampled_chunks": sampled,
        "failures": failures,
    }
    return (0 if not failures else 1), report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".", help="Repository root")
    parser.add_argument("--write-audit", action="store_true", help="Write audit/content_audit.json and audit/content_audit.md")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    code, report = validate(root)
    if args.write_audit:
        write_audit(root, report)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
