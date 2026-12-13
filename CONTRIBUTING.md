# Contributing to PLW

PLW changes should preserve conservative authority boundaries and standalone distribution behavior.

## Development expectations

Before proposing a runtime change:

1. keep target repositories read-only unless a command explicitly declares mutation authority;
2. add focused positive and negative tests for new analyzers;
3. preserve fail-closed behavior for ambiguous syntax/evidence;
4. run the relevant source reference checks;
5. ensure the standalone binary can run without the PLW source tree beside it;
6. do not write PLW cache/state into the analyzed target.

## Simplification rules

A new simplification rule should provide:

- a mechanical witness;
- explicit exclusions for known ambiguous constructs;
- a bounded recommendation/adjudication path;
- positive fixtures;
- negative fixtures;
- a statement of what the rule does **not** prove.

A candidate is not permission to edit source automatically.

## Runtime source changes

The runtime source is ordinary tracked source (`core/`, `codebase/`,
`fullstack/`, `memory/`, `ui/`, `bridge/`, `context/`, `skills/`,
`plw_cli.py`): edit it directly, with tests, in a normal commit. CI
builds and smokes the binary from that source. Engine pin changes
(`PINNED_ENGINE_DIGESTS` in `core/codesearch_engine.py`) land in the
same commit as the engine change they pin.

## Pull requests

Keep PRs scoped. Include:

- the behavior being added or changed;
- authority/boundary implications;
- tests run;
- standalone binary impact;
- known unsupported cases.


## Versions and releases

Keep `VERSION` on a `*-dev` value during ordinary development. A release PR changes it to a final semantic version only after feature validation is complete. Publication occurs from the validated main CI artifact; an existing version release is not replaced automatically.
