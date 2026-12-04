# k8s-resource-sum.py Performance Optimization — Design

Date: 2026-12-02
Status: Approved (approach and design confirmed by user)

## Intent

Make `k8s-resource-sum.py` run as fast as possible without changing its behavior.

## Why

Benchmarking showed 99% of runtime is YAML parsing, not the script's logic.
A 1.05 MiB / 1,500-workload manifest takes 4.2 s wall-clock; the parse alone
takes 4,062 ms with `yaml.safe_load_all` (pure-Python loader) versus 426 ms
with `yaml.CSafeLoader` (~10×). The C extension is available in this
environment but unused by the script.

## Goals

- ~10× speedup on parse-dominated workloads by using PyYAML's C loader.
- Stream documents instead of materializing the full list (lower memory on huge files).

## Non-goals

- No new dependencies (ruamel.yaml explicitly rejected: small extra gain for a new dependency).
- No cross-file parallelism (user usage is single-file / few-files; complexity not justified).
- No changes to behavior: stdout (totals and summary), exit codes, and the script's own messages (`Error parsing X:`, `Error reading X:`, `Warning: …`) are byte-identical for all inputs. PyYAML's embedded problem-detail wording inside parse errors may differ between the C and pure-Python loader implementations — intrinsic to the approved C-loader approach and explicitly accepted.

## Constraints

- PyYAML's C extension is not guaranteed on all systems (e.g. minimal images):
  the script must fall back to the pure-Python `SafeLoader` when `CSafeLoader` is absent.
- `CSafeLoader` must remain *safe* (no arbitrary Python object construction) — it is the C
  implementation of the same SafeLoader, so this holds by construction.

## Approaches considered

1. **C loader with automatic fallback (chosen).** ~10× on the dominant cost, one-function
   change, no dependency or behavior change.
2. Add `ruamel.yaml`. Rejected: not installed, marginally faster than CSafeLoader, new
   dependency for a small win.
3. Script-level micro-optimizations only. Rejected: parsing dominates; gains would be
   milliseconds.
4. Parallel parsing across files. Rejected: pays off only for many-files-per-run usage,
   which the user does not report.

## Design

- At import, detect `yaml.CSafeLoader`; store as module constant
  `FAST_SAFE_LOADER = yaml.CSafeLoader if available else yaml.SafeLoader`.
- `load_yaml_documents` iterates `yaml.load_all(f, Loader=FAST_SAFE_LOADER)` and returns
  the generator (documents are consumed one at a time in `calculate_resources`), so the
  full document list is never materialized. Callers must not rely on receiving a `List`
  (only `calculate_resources` does, and it just iterates). Post-implementation correction
  (2026-12-02, final review): `calculate_resources` materializes the generator per file
  with `list()` inside its existing try block, restoring the pre-change all-or-nothing
  accumulation on mid-file parse errors; the byte-identity contract outranks the
  streaming detail.
- Everything else is untouched.

## Verification

- Diff output (stdout + stderr + exit code) on all four test manifests before/after: must be identical.
- Benchmark the 1.05 MiB / 1,500-workload file before/after: expect ~10× (4.2 s → ~0.5 s).

## Left to the builder

- Exact code shape of the loader constant and the generator-based `load_yaml_documents`.
- Type hint adjustment for `load_yaml_documents` return value.
