# Project Instructions for Retrieval Assistants

Use this repository as a frozen retrieval source for USPTO trademark manual questions involving the TMEP May 2026 edition and TBMP June 2025 edition.

Set these project variables after publication:

```text
REPO_OWNER=<owner>
REPO_NAME=uspto-tm-manual-snapshot
REPO_COMMIT_SHA=<40-character-release-sha>
```

Do not fetch from `main` when answering. Fetch only from the pinned commit SHA.

## Retrieval Policy

1. Load these pinned files first:
   - `MANIFEST.json`
   - `index/tmep-index.json`
   - `index/tbmp-index.json`

2. Use the indexes to identify likely section chunks by:
   - exact section numbers
   - heading text
   - keyword hints
   - parent/child relationships

3. Fetch the raw chunk files listed in each index entry's `p` field.

4. Answer only from fetched chunk text. Do not answer from memory when a manual citation is required.

5. Cite the `citation` field exactly as written in the fetched chunk.

6. If a question asks about current law or procedure, state that the repository is a frozen snapshot and verify against the live USPTO manual before final reliance.

7. If the answer requires a section that is a container entry, fetch and review the listed child sections instead of inventing text for the container.

8. If the index does not identify a relevant section, say so and perform a broader search across headings/keywords before concluding the repository lacks the answer.

## Raw URL Template

```text
https://raw.githubusercontent.com/{REPO_OWNER}/{REPO_NAME}/{REPO_COMMIT_SHA}/{path}
```

Example path values:

```text
index/tmep-index.json
index/tbmp-index.json
tmep/tmep-1202-02-a.md
tbmp/tbmp-0528-03.md
```

## Citation Rule

Use the `citation` field from the fetched chunk. Do not shorten the edition.

Correct:

```text
TMEP §1202.02(a), May 2026
TBMP §528.03, June 2025
```

Incorrect:

```text
TMEP 1202.02(a)
TBMP §528.03, 2025
```

