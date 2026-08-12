<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-08-11 | Updated: 2026-08-11 -->

# src

## Purpose

Src-layout container. Holds nothing but the `scoreocr` package, so that the
installed package — not the working directory — is what tests and the
`score-transcribe` entry point import.

## Subdirectories

| Directory | Purpose |
|-----------|---------|
| `scoreocr/` | The whole Python implementation (see `scoreocr/AGENTS.md`) |

## For AI Agents

### Working In This Directory

Nothing belongs directly in `src/`. New Python code goes under
`src/scoreocr/`. The package must be installed (`pip install -e ".[dev]"`) for
imports to resolve.

<!-- MANUAL: -->
