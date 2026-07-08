#!/usr/bin/env python3
"""Build section-level USPTO TMEP/TBMP chunks from preserved source Markdown."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


SPEC_VERSION = "1.1"
RETRIEVED = "2026-06-08"
CONVERTED = "2026-06-08T18:34:48+00:00"
EDITIONS = {"TMEP": "May 2026", "TBMP": "June 2025"}

NUMBERED_HEADING_RE = re.compile(
    r"^(?P<marks>#{2,6})\s+"
    r"(?P<section>\d{3,4}(?:\.\d{1,3})*(?:\([A-Za-z0-9ivxlcdmIVXLCDM]+\))*)"
    r"(?:\s+(?P<heading>.+?))?\s*$"
)
ANY_HEADING_RE = re.compile(r"^(?P<marks>#{2,6})\s+(?P<heading>.+?)\s*$")
TOKEN_RE = re.compile(r"[a-z][a-z0-9]{4,}", re.IGNORECASE)


@dataclass
class SourceDoc:
    manual: str
    path: Path
    repo_path: str
    lines: list[str]
    content_start_index: int
    source_url: str | None
    title: str


@dataclass
class Heading:
    manual: str
    section: str
    heading: str
    line_index: int
    line_number: int
    source_doc: SourceDoc


@dataclass
class Chunk:
    manual: str
    kind: str
    slug: str
    heading: str
    body: str
    source_doc: SourceDoc
    source_start_line: int
    source_end_line: int
    section: str | None = None
    parent: str | None = None
    source_heading_line: int | None = None

    @property
    def path(self) -> str:
        folder = "tmep" if self.manual == "TMEP" else "tbmp"
        return f"{folder}/{self.slug}.md"

    @property
    def citation(self) -> str:
        if self.section:
            return f"{self.manual} §{self.section}, {EDITIONS[self.manual]}"
        return f"{self.manual} {self.heading}, {EDITIONS[self.manual]}"

    @property
    def body_sha256(self) -> str:
        return sha256_text(self.body)


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def read_stopwords(root: Path) -> set[str]:
    path = root / "scripts" / "stopwords.txt"
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def parse_frontmatter(lines: list[str]) -> tuple[dict[str, str], int]:
    if not lines or lines[0].strip() != "---":
        return {}, 0
    end = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end = idx
            break
    if end is None:
        return {}, 0
    data: dict[str, str] = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        data[key.strip()] = value
    return data, end + 1


def source_docs(root: Path) -> list[SourceDoc]:
    docs: list[SourceDoc] = []
    for manual, rel in [("TMEP", "source/tmep"), ("TBMP", "source/tbmp")]:
        for path in sorted((root / rel).glob("*.md")):
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            fm, start = parse_frontmatter(lines)
            docs.append(
                SourceDoc(
                    manual=manual,
                    path=path,
                    repo_path=path.relative_to(root).as_posix(),
                    lines=lines,
                    content_start_index=start,
                    source_url=fm.get("source_url") or None,
                    title=fm.get("title") or path.stem,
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


def parse_numbered_headings(doc: SourceDoc) -> list[Heading]:
    skip_h1 = first_manual_h1_index(doc)
    headings: list[Heading] = []
    for idx in range(doc.content_start_index, len(doc.lines)):
        if idx == skip_h1:
            continue
        m = NUMBERED_HEADING_RE.match(doc.lines[idx].rstrip("\n"))
        if not m:
            continue
        heading = (m.group("heading") or "").strip()
        headings.append(
            Heading(
                manual=doc.manual,
                section=m.group("section"),
                heading=heading,
                line_index=idx,
                line_number=idx + 1,
                source_doc=doc,
            )
        )
    return headings


def is_wrapper_line(doc: SourceDoc, idx: int) -> bool:
    if idx < doc.content_start_index:
        return True
    h1_idx = first_manual_h1_index(doc)
    if h1_idx is not None and idx == h1_idx:
        return True
    return False


def content_slice_before_first_heading(doc: SourceDoc, first_heading_idx: int | None) -> tuple[int, int, str]:
    start = doc.content_start_index
    h1_idx = first_manual_h1_index(doc)
    if h1_idx is not None:
        start = h1_idx + 1
        while start < len(doc.lines) and not doc.lines[start].strip():
            start += 1
    end = first_heading_idx if first_heading_idx is not None else len(doc.lines)
    return start, end, "".join(doc.lines[start:end])


def clean_heading_from_line(line: str) -> str:
    m = ANY_HEADING_RE.match(line.rstrip("\n"))
    if not m:
        return line.strip()
    return m.group("heading").strip()


def slugify_text(text: str) -> str:
    text = text.lower()
    text = text.replace("§", "")
    text = re.sub(r"['’]", "", text)
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text or "untitled"


def section_slug(manual: str, section: str) -> str:
    prefix = manual.lower()
    m = re.match(r"^(\d{3,4})(.*)$", section)
    if not m:
        raise ValueError(f"Unparseable section for slug: {manual} {section}")
    leading = m.group(1).zfill(4)
    rest = m.group(2)
    rest = rest.replace(".", "-")
    rest = rest.replace("(", "-").replace(")", "")
    rest = re.sub(r"-+", "-", rest).strip("-")
    rest = rest.lower()
    return f"{prefix}-{leading}{('-' + rest) if rest else ''}"


def nonsection_slug(manual: str, label: str, source_stem: str, used: set[str]) -> str:
    prefix = manual.lower()
    core = slugify_text(label)
    if core in {"index", "contents", "untitled"}:
        core = slugify_text(source_stem)
    slug = f"{prefix}-{core}"
    base = slug
    counter = 2
    while slug in used:
        slug = f"{base}-{counter}"
        counter += 1
    return slug


def parent_section(section: str) -> str | None:
    if section.endswith(")"):
        return re.sub(r"\([^)]+\)$", "", section) or None
    if "." in section:
        return section.rsplit(".", 1)[0]
    return None


def direct_child(parent: str | None, child: str) -> bool:
    return parent_section(child) == parent


def section_sort_key(section: str) -> tuple:
    parts: list[tuple[int, int | str]] = []
    pos = 0
    first = re.match(r"\d{3,4}", section)
    if not first:
        return ((1, section),)
    parts.append((0, int(first.group(0))))
    pos = first.end()
    while pos < len(section):
        if section[pos] == ".":
            pos += 1
            m = re.match(r"\d{1,3}", section[pos:])
            if not m:
                break
            parts.append((0, int(m.group(0))))
            pos += len(m.group(0))
            continue
        if section[pos] == "(":
            end = section.find(")", pos)
            if end == -1:
                break
            token = section[pos + 1 : end]
            parts.append((0, int(token)) if token.isdigit() else (1, token.lower()))
            pos = end + 1
            continue
        break
    return tuple(parts)


def build_numbered_chunks(doc: SourceDoc, headings: list[Heading], used_slugs: set[str]) -> tuple[list[Chunk], list[dict]]:
    chunks: list[Chunk] = []
    containers: list[dict] = []
    for idx, heading in enumerate(headings):
        start = heading.line_index + 1
        end = headings[idx + 1].line_index if idx + 1 < len(headings) else len(doc.lines)
        body = "".join(doc.lines[start:end])
        parent = parent_section(heading.section)
        if body.strip():
            slug = section_slug(doc.manual, heading.section)
            if slug in used_slugs:
                raise ValueError(f"Duplicate slug generated: {slug}")
            used_slugs.add(slug)
            chunks.append(
                Chunk(
                    manual=doc.manual,
                    kind="section",
                    slug=slug,
                    section=heading.section,
                    heading=heading.heading,
                    body=body,
                    parent=parent,
                    source_doc=doc,
                    source_start_line=start + 1,
                    source_end_line=end,
                    source_heading_line=heading.line_number,
                )
            )
        else:
            containers.append(
                {
                    "manual": doc.manual,
                    "section": heading.section,
                    "heading": heading.heading,
                    "parent": parent,
                    "source_chapter_file": doc.repo_path,
                    "source_heading_line": heading.line_number,
                }
            )
    return chunks, containers


def build_nonnumbered_chunks(doc: SourceDoc, used_slugs: set[str], first_numbered_idx: int | None = None) -> list[Chunk]:
    chunks: list[Chunk] = []
    pre_start, pre_end, pre_body = content_slice_before_first_heading(doc, first_numbered_idx)
    if first_numbered_idx is not None:
        if pre_body.strip():
            label = doc.title
            heading_line: int | None = None
            for i in range(pre_start, pre_end):
                if ANY_HEADING_RE.match(doc.lines[i].rstrip("\n")):
                    label = clean_heading_from_line(doc.lines[i])
                    heading_line = i + 1
                    pre_start = i + 1
                    pre_body = "".join(doc.lines[pre_start:pre_end])
                    break
            if pre_body.strip():
                slug = nonsection_slug(doc.manual, f"{label} intro", doc.path.stem, used_slugs)
                used_slugs.add(slug)
                chunks.append(
                    Chunk(
                        manual=doc.manual,
                        kind="front_back",
                        slug=slug,
                        heading=f"{label} Intro",
                        body=pre_body,
                        source_doc=doc,
                        source_start_line=pre_start + 1,
                        source_end_line=pre_end,
                        source_heading_line=heading_line,
                    )
                )
        return chunks

    start, end, body = content_slice_before_first_heading(doc, None)
    heading_indices = [
        idx
        for idx in range(start, end)
        if ANY_HEADING_RE.match(doc.lines[idx].rstrip("\n")) and not is_wrapper_line(doc, idx)
    ]
    if not heading_indices:
        if body.strip():
            slug = nonsection_slug(doc.manual, doc.title, doc.path.stem, used_slugs)
            used_slugs.add(slug)
            chunks.append(
                Chunk(
                    manual=doc.manual,
                    kind="front_back",
                    slug=slug,
                    heading=doc.title,
                    body=body,
                    source_doc=doc,
                    source_start_line=start + 1,
                    source_end_line=end,
                )
            )
        return chunks

    if start < heading_indices[0] and "".join(doc.lines[start:heading_indices[0]]).strip():
        slug = nonsection_slug(doc.manual, f"{doc.title} preface", doc.path.stem, used_slugs)
        used_slugs.add(slug)
        chunks.append(
            Chunk(
                manual=doc.manual,
                kind="front_back",
                slug=slug,
                heading=f"{doc.title} Preface",
                body="".join(doc.lines[start:heading_indices[0]]),
                source_doc=doc,
                source_start_line=start + 1,
                source_end_line=heading_indices[0],
            )
        )

    for pos, hidx in enumerate(heading_indices):
        next_idx = heading_indices[pos + 1] if pos + 1 < len(heading_indices) else end
        chunk_body = "".join(doc.lines[hidx + 1:next_idx])
        label = clean_heading_from_line(doc.lines[hidx])
        if not chunk_body.strip():
            if "reserved" not in label.lower():
                continue
            chunk_body = doc.lines[hidx]
            start_line = hidx + 1
            end_line = hidx + 1
        else:
            start_line = hidx + 2
            end_line = next_idx
        slug = nonsection_slug(doc.manual, label, doc.path.stem, used_slugs)
        used_slugs.add(slug)
        chunks.append(
            Chunk(
                manual=doc.manual,
                kind="front_back",
                slug=slug,
                heading=label,
                body=chunk_body,
                source_doc=doc,
                source_start_line=start_line,
                source_end_line=end_line,
                source_heading_line=None if "reserved" in label.lower() and chunk_body == doc.lines[hidx] else hidx + 1,
            )
        )
    return chunks


def yaml_value(value: str | int | None) -> str:
    if value is None:
        return "null"
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def chunk_text(chunk: Chunk) -> str:
    lines = [
        "---",
        f"manual: {yaml_value(chunk.manual)}",
        f"section: {yaml_value(chunk.section)}",
        f"kind: {yaml_value(chunk.kind)}",
        f"heading: {yaml_value(chunk.heading)}",
        f"edition: {yaml_value(EDITIONS[chunk.manual])}",
        f"retrieved: {yaml_value(RETRIEVED)}",
        f"converted: {yaml_value(CONVERTED)}",
        f"parent: {yaml_value(chunk.parent)}",
        f"citation: {yaml_value(chunk.citation)}",
        f"source_chapter_file: {yaml_value(chunk.source_doc.repo_path)}",
        f"source_start_line: {yaml_value(chunk.source_start_line)}",
        f"source_end_line: {yaml_value(chunk.source_end_line)}",
        f"source_body_sha256: {yaml_value(chunk.body_sha256)}",
    ]
    if chunk.source_heading_line is not None:
        lines.append(f"source_heading_line: {yaml_value(chunk.source_heading_line)}")
    if chunk.source_doc.source_url:
        lines.append(f"source_url: {yaml_value(chunk.source_doc.source_url)}")
    lines.extend(["---", ""])
    if chunk.section:
        lines.append(f"# {chunk.manual} §{chunk.section} - {chunk.heading}")
    else:
        lines.append(f"# {chunk.manual} - {chunk.heading}")
    lines.append("")
    return "\n".join(lines) + "\n" + chunk.body


def corpus_common_tokens(chunks: list[Chunk], stopwords: set[str]) -> set[str]:
    counts: Counter[str] = Counter()
    for chunk in chunks:
        for token in TOKEN_RE.findall(chunk.body.lower()):
            if token not in stopwords:
                counts[token] += 1
    return {token for token, _ in counts.most_common(100)}


def keywords_for(chunk: Chunk, stopwords: set[str], common: set[str]) -> list[str]:
    heading_tokens: list[str] = []
    for token in TOKEN_RE.findall(chunk.heading.lower()):
        if token not in stopwords and token not in heading_tokens:
            heading_tokens.append(token)
    body_counts: Counter[str] = Counter()
    for token in TOKEN_RE.findall(chunk.body.lower()):
        if token not in stopwords and token not in common:
            body_counts[token] += 1
    result = list(heading_tokens)
    for token, _ in body_counts.most_common(16):
        if token not in result:
            result.append(token)
        if len(result) >= 3:
            break
    return result[:3]


def container_keywords(heading: str, stopwords: set[str]) -> list[str]:
    result: list[str] = []
    for token in TOKEN_RE.findall(heading.lower()):
        if token not in stopwords and token not in result:
            result.append(token)
    return result[:3]


def make_indexes(root: Path, chunks: list[Chunk], containers: list[dict], stopwords: set[str]) -> dict[str, list[dict]]:
    common = corpus_common_tokens(chunks, stopwords)
    children: dict[str, dict[str, list[str]]] = {"TMEP": defaultdict(list), "TBMP": defaultdict(list)}
    all_sections: dict[str, set[str]] = {"TMEP": set(), "TBMP": set()}
    for chunk in chunks:
        if chunk.section:
            all_sections[chunk.manual].add(chunk.section)
    for item in containers:
        all_sections[item["manual"]].add(item["section"])
    for manual in all_sections:
        for section in sorted(all_sections[manual], key=section_sort_key):
            parent = parent_section(section)
            if parent:
                children[manual][parent].append(section)
        for key in children[manual]:
            children[manual][key] = sorted(children[manual][key], key=section_sort_key)

    by_manual: dict[str, list[dict]] = {"TMEP": [], "TBMP": []}
    for chunk in chunks:
        if chunk.section:
            entry = {
                "s": chunk.section,
                "h": chunk.heading,
                "k": keywords_for(chunk, stopwords, common),
                "p": chunk.path,
            }
            if chunk.parent:
                entry["up"] = chunk.parent
        else:
            entry = {
                "s": chunk.slug.replace(f"{chunk.manual.lower()}-", ""),
                "h": chunk.heading,
                "k": keywords_for(chunk, stopwords, common),
                "p": chunk.path,
                "kind": chunk.kind,
            }
        by_manual[chunk.manual].append(entry)
    for item in containers:
        entry = {
            "s": item["section"],
            "h": item["heading"],
            "k": container_keywords(item["heading"], stopwords),
            "container": True,
            "ch": children[item["manual"]].get(item["section"], []),
        }
        if item["parent"]:
            entry["up"] = item["parent"]
        by_manual[item["manual"]].append(entry)
    for manual in by_manual:
        by_manual[manual].sort(key=lambda e: (0 if isinstance(e["s"], str) and re.match(r"^\d", e["s"]) else 1, section_sort_key(e["s"]) if isinstance(e["s"], str) and re.match(r"^\d", e["s"]) else e["s"]))
    return by_manual


def write_indexes(root: Path, indexes: dict[str, list[dict]]) -> None:
    (root / "index").mkdir(exist_ok=True)
    for manual, entries in indexes.items():
        chunks = sum(1 for entry in entries if not entry.get("container"))
        containers = sum(1 for entry in entries if entry.get("container"))
        payload = {
            "meta": {
                "manual": manual,
                "edition": EDITIONS[manual],
                "retrieved": RETRIEVED,
                "converted": CONVERTED,
                "repo": "uspto-tm-manual-snapshot",
                "commit": "SET_AFTER_RELEASE",
                "entry_count": len(entries),
                "chunk_count": chunks,
                "container_count": containers,
            },
            "entries": entries,
        }
        name = "tmep-index.json" if manual == "TMEP" else "tbmp-index.json"
        (root / "index" / name).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def write_manifest(root: Path, chunks: list[Chunk], containers: list[dict]) -> None:
    checksums: dict[str, str] = {}
    for rel_dir in ["source", "tmep", "tbmp", "index"]:
        for path in sorted((root / rel_dir).rglob("*")):
            if path.is_file():
                checksums[path.relative_to(root).as_posix()] = sha256_bytes(path.read_bytes())
    oversize = []
    for chunk in chunks:
        path = root / chunk.path
        if path.stat().st_size > 150 * 1024:
            oversize.append({"path": chunk.path, "bytes": path.stat().st_size})
    payload = {
        "spec_version": SPEC_VERSION,
        "editions": EDITIONS,
        "retrieved": RETRIEVED,
        "converted": CONVERTED,
        "counts": {
            "source_files": {
                "tmep": len(list((root / "source" / "tmep").glob("*.md"))),
                "tbmp": len(list((root / "source" / "tbmp").glob("*.md"))),
            },
            "chunks": {
                "tmep": sum(1 for chunk in chunks if chunk.manual == "TMEP"),
                "tbmp": sum(1 for chunk in chunks if chunk.manual == "TBMP"),
            },
            "containers": {
                "tmep": sum(1 for item in containers if item["manual"] == "TMEP"),
                "tbmp": sum(1 for item in containers if item["manual"] == "TBMP"),
            },
            "front_back_chunks": {
                "tmep": sum(1 for chunk in chunks if chunk.manual == "TMEP" and chunk.kind == "front_back"),
                "tbmp": sum(1 for chunk in chunks if chunk.manual == "TBMP" and chunk.kind == "front_back"),
            },
        },
        "oversize_files": oversize,
        "normalizations": [],
        "checksums": checksums,
    }
    (root / "MANIFEST.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build(root: Path) -> dict:
    for rel in ["tmep", "tbmp", "index"]:
        path = root / rel
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)
    docs = source_docs(root)
    stopwords = read_stopwords(root)
    used_slugs: set[str] = set()
    chunks: list[Chunk] = []
    containers: list[dict] = []
    heading_counts = {"TMEP": 0, "TBMP": 0}
    for doc in docs:
        numbered = parse_numbered_headings(doc)
        heading_counts[doc.manual] += len(numbered)
        if numbered:
            first_idx = numbered[0].line_index
            chunks.extend(build_nonnumbered_chunks(doc, used_slugs, first_idx))
            section_chunks, section_containers = build_numbered_chunks(doc, numbered, used_slugs)
            chunks.extend(section_chunks)
            containers.extend(section_containers)
        else:
            chunks.extend(build_nonnumbered_chunks(doc, used_slugs, None))

    for chunk in chunks:
        out = root / chunk.path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(chunk_text(chunk), encoding="utf-8")

    indexes = make_indexes(root, chunks, containers, stopwords)
    write_indexes(root, indexes)
    write_manifest(root, chunks, containers)

    summary = {
        "source_files": len(docs),
        "heading_counts": heading_counts,
        "chunks": {
            "TMEP": sum(1 for c in chunks if c.manual == "TMEP"),
            "TBMP": sum(1 for c in chunks if c.manual == "TBMP"),
        },
        "containers": {
            "TMEP": sum(1 for c in containers if c["manual"] == "TMEP"),
            "TBMP": sum(1 for c in containers if c["manual"] == "TBMP"),
        },
    }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".", help="Repository root")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    summary = build(root)
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
