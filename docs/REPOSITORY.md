# Repository maintenance

This repository has two audiences:

1. users who download a standalone PLW binary;
2. maintainers who reproduce and validate that binary.

## Build-source layout

```text
core/ codebase/ fullstack/ memory/ ui/ bridge/ context/ skills/
    tracked runtime source (plw_cli.py, agent_tool.py,
    hott_kernel.py, language_semantics.py at root)

codesearch-go/
    tree-sitter engine source (paired binary, digest-pinned
    in core/codesearch_engine.py)

scripts/
    build, safety, preflight and standalone validation

.github/workflows/
    CI and tagged release publication
```

CI builds and tests directly from the tracked source; there is no
extraction or patch-application step. Changes are ordinary commits
with tests.

## History

Until capsule refactor stage 2 (2026-12-14) the runtime source was
reconstructed at build time from a digest-pinned capsule tarball
plus 20 stacked overlay patches. Stages 0+1 tracked the source
byte-for-byte against that reconstruction (tree-identity manifest
oracle, PR #53); stage 2 deleted the capsule mechanism. The
one-time provenance archive is docs/capsule-provenance.md; the
capsule and patches remain in git history before stage 2.
