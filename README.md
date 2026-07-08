# USPTO TMEP/TBMP Frozen Snapshot

This repository is a frozen, audit-ready Markdown snapshot of two USPTO trademark manuals:

- TMEP, May 2026 edition
- TBMP, June 2025 edition

The source materials were retrieved on 2026-06-08 and converted to Markdown at 2026-06-08T18:34:48+00:00. This repository is designed for AI-assisted legal research workflows that need stable, edition-anchored citations such as `TMEP §1202.02(a), May 2026` or `TBMP §528.03, June 2025`.

This is not a substitute for the live USPTO manuals. Before relying on an answer, verify the cited section against the official sources:

- [TMEP](https://tmep.uspto.gov/)
- [TBMP](https://tbmp.uspto.gov/)

## Architecture

The repository has two evidence layers.

`source/` is the preserved source layer. It contains the converted chapter-level Markdown files exactly as used for this build:

- `source/tmep/`: 56 TMEP chapter/front/back/index files
- `source/tbmp/`: 19 TBMP chapter/front/back files

`tmep/` and `tbmp/` are the derived retrieval layer. These files are section-level chunks generated from numbered headings in the preserved source files. Each chunk contains generated YAML front matter, one generated H1, and a body copied byte-for-byte from the corresponding source line range.

`index/` contains compact lookup files for retrieval:

- `index/tmep-index.json`
- `index/tbmp-index.json`

`MANIFEST.json` records editions, timestamps, counts, oversize files, normalizations, and SHA-256 checksums for every file in `source/`, `tmep/`, `tbmp/`, and `index/`.

## Citation Model

Every section chunk has a `citation` field. Assistants should quote that field exactly when citing the snapshot.

Examples:

- `TMEP §1202.02(a), May 2026`
- `TBMP §528.03, June 2025`

Front/back matter chunks use descriptive citations because they are not numbered sections.

## Raw Fetch Pattern

Consumers should fetch by immutable commit SHA, not by branch name:

```text
https://raw.githubusercontent.com/<owner>/uspto-tm-manual-snapshot/<40-character-commit-sha>/MANIFEST.json
https://raw.githubusercontent.com/<owner>/uspto-tm-manual-snapshot/<40-character-commit-sha>/index/tmep-index.json
https://raw.githubusercontent.com/<owner>/uspto-tm-manual-snapshot/<40-character-commit-sha>/tmep/tmep-1202-02-a.md
```

Using a pinned SHA makes the cited text auditable even after future editions are added.

## Rebuild

The chunk layer is reproducible from the preserved source layer:

```bash
python3 scripts/build_chunks.py --root .
```

This regenerates `tmep/`, `tbmp/`, `index/`, and `MANIFEST.json`.

## Validate

Run the self-audit before using or publishing the repository:

```bash
python3 scripts/validate.py --root . --write-audit
```

The validator checks source counts, heading reconciliation, no empty chunk bodies, citation formats, source line hashes, chunk/index bidirectional integrity, reversible section slugs, manifest checksums, local path leakage, rebuild reproducibility, and deterministic sampled source diffs.

## Consumer Workflow

For an AI assistant with web fetch access:

1. Load the pinned `MANIFEST.json`.
2. Load `index/tmep-index.json` and `index/tbmp-index.json`.
3. Select candidate entries by section number, heading, and keywords.
4. Fetch the pinned raw chunk file listed in `p`.
5. Answer only from fetched chunks.
6. Cite the chunk's `citation` field exactly.
7. For legal reliance, cross-check the same section against the live USPTO source.

See `PROJECT_INSTRUCTIONS.md` for a Claude/Lucy-style project prompt.

## Release Discipline

The intended release tag is:

```text
tmep-may2026_tbmp-june2025_v1
```

Future manual editions should be added in new commits with new tags. Do not rewrite published history.

