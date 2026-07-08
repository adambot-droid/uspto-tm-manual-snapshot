# Judgment Calls

This file records implementation decisions that are not obvious from the source text alone.

1. The preserved source files are chapter-level Markdown files. They are kept in `source/` as the audit anchor, and section-level files are derived from them.

2. Source YAML front matter and the generated chapter H1 wrappers in the preserved source files are not treated as substantive manual body text. They are provenance/wrapper metadata from the prior conversion process.

3. Numbered source headings are not copied into chunk bodies. A generated H1 identifies the chunk, and the body starts on the line after the source heading. This matches the spec definition that the body is the text between a heading and the next numbered heading.

4. Container sections are headings that have no non-whitespace body before the next numbered heading. They do not get empty Markdown files. They appear only in the relevant index with `container: true` and child section references.

5. Non-numbered front/back material gets `kind: "front_back"` and `section: null`. These files are exempt from reversible numbered-section slug checks and from the numbered section citation regex. Their citations are descriptive and edition-anchored.

6. Chapter preambles that appear before the first numbered section are preserved as front/back chunks. When the preamble has a source heading, that heading line is recorded as `source_heading_line` and the chunk body starts on the next line.

7. The line coverage validator treats nonblank source body lines as the forensic coverage target. Structural heading lines are represented by generated H1/front matter metadata, and whitespace-only gaps between headings are not treated as lost manual text.

8. Keywords in the compact indexes are deterministic retrieval hints only. They are not legal summaries and are not part of the forensic text guarantee.

9. No local absolute paths, usernames, transient workspace folder names, or Claude upload staging references are intentionally included in this repository.

10. Preserved source front matter may include `source_file` and `source_sha256` fields from the earlier HTML-to-Markdown conversion. Those fields refer to pre-conversion mirror artifacts that are not shipped in this repository. The public audit anchor for this repository is the preserved Markdown in `source/` plus `MANIFEST.json`.

11. Some source section numbers contain uppercase and numeric parentheticals, such as nested `(B)(1)` style identifiers. Filenames are lowercase for URL stability, while the authoritative section identifier remains the exact `section` field in chunk front matter and the `s` field in the index. The validator checks filenames by deterministic generation from that stored section identifier.
