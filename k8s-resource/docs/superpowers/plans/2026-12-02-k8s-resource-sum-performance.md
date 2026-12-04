# k8s-resource-sum.py Performance Optimization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `k8s-resource-sum.py` run ~10× faster on large manifests by using PyYAML's C loader (with pure-Python fallback) and streaming documents, with byte-identical behavior.

**Architecture:** 99% of runtime is YAML parsing. PyYAML's `yaml.safe_load_all` silently uses the pure-Python loader even when the C extension is installed. The fix: pick `yaml.CSafeLoader` at import time when available, fall back to `yaml.SafeLoader` otherwise, and iterate documents lazily instead of materializing a list. No behavior, output, exit code, or dependency changes.

**Tech Stack:** Python 3, PyYAML (already a dependency), stdlib `unittest` + `subprocess` for tests (no pytest in this environment; no new dependencies allowed).

**Spec:** `docs/superpowers/specs/2026-12-02-k8s-resource-sum-performance-design.md`

## Global Constraints

- **No new dependencies.** Tests use stdlib only (`unittest`, `subprocess`, `importlib`). The script keeps PyYAML as its only third-party import.
- **Behavior is byte-identical.** stdout, exit codes, and the script's own error/warning messages must not change for any input. PyYAML's embedded parse-error detail wording may differ between C and pure-Python loaders — explicitly accepted (see spec). The Task 1 baseline suite is the guard; it must pass unchanged after Tasks 2 and 3.
- **Safe parsing only.** The chosen loader must be `CSafeLoader` or `SafeLoader` — never `Loader`/`FullLoader` (arbitrary object construction).
- **Pure-Python PyYAML must still work.** The C extension is not guaranteed on every system; `SAFE_LOADER` must fall back to `yaml.SafeLoader` when `CSafeLoader` is absent.
- **Python 3.6+ compatibility** for the script (README floor): no walrus operator, no `capture_output` in the script.
- The script file is `k8s-resource-sum.py` (dash in name): tests must load it via `importlib.util.spec_from_file_location`, not `import k8s_resource_sum`.
- Run tests from the repo root: `python3 -m unittest discover -s tests -v`.

## Review Focus

1. **System without the PyYAML C extension** (e.g. minimal Docker image): script must still run, using `SafeLoader`, with identical output. → pinned by `test_fallback_to_safe_loader_without_c_extension` (Task 2).
2. **YAML syntax error mid-file**: error to stderr, that file skipped, other files still processed, no traceback. → pinned by `test_malformed_yaml_reported` (Task 1).
3. **Non-workload documents** (Service, ConfigMap) and empty `---` documents: silently ignored, no crash. → pinned by `test_non_workload_ignored` (Task 1).
4. **Missing/unreadable file**: `Error reading ...` to stderr, processing continues, no traceback. → pinned by `test_missing_file_reported` (Task 1).
5. **Zero resource requests found** (all inputs non-workload or empty): warning to stderr and exit code 1, not 0. → pinned by `test_no_resources_exit_1` (Task 1).

---

### Task 1: Behavior baseline suite (characterization tests)

This task must complete before any change to `k8s-resource-sum.py`. It pins the current behavior so Tasks 2 and 3 can be proven behavior-preserving.

**Files:**
- Create: `tests/test_k8s_resource_sum.py`

**Interfaces:**
- Consumes: the script's current CLI contract (positional `files`, `-o {human,json}`, `-f`, `-v`; exit 0 on success, 1 on zero resources, 2 on usage error).
- Produces: `tests/test_k8s_resource_sum.py` with a `run_cli(*args)` helper (returns a `subprocess.CompletedProcess` with decoded stdout/stderr) and `TestBaseline` (this task) that later tasks' tests join.

- [ ] **Step 1: Write the baseline test file**

Create `tests/test_k8s_resource_sum.py`. The runner helper (exact shape, later tasks depend on it):

```python
import importlib.util
import json
import os
import subprocess
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO_ROOT, 'k8s-resource-sum.py')


def run_cli(*args):
    return subprocess.run(
        [sys.executable, SCRIPT, *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        cwd=REPO_ROOT,
    )
```

Add `TestBaseline(unittest.TestCase)` with these tests (asserting the exact captured values):

- `test_manifest_output`: `run_cli('test-manifest.yaml', '-o', 'json')` → returncode 0; parsed JSON equals `{'cpu_millicores': 3750, 'cpu_cores': 3.75, 'memory_bytes': 4227858432, 'memory_gib': 3.9375, 'memory_mib': 4032.0}`.
- `test_units_output`: same with `test-units.yaml` → `{'cpu_millicores': 1000, 'cpu_cores': 1.0, 'memory_bytes': 1073741824, 'memory_gib': 1.0, 'memory_mib': 1024.0}`.
- `test_edge_cases_output`: same with `test-edge-cases.yaml` → `{'cpu_millicores': 275, 'cpu_cores': 0.275, 'memory_bytes': 184549376, 'memory_gib': 0.171875, 'memory_mib': 176.0}`.
- `test_extended_output`: same with `test-extended.yaml` → `{'cpu_millicores': 200, 'cpu_cores': 0.2, 'memory_bytes': 402653184, 'memory_gib': 0.375, 'memory_mib': 384.0}`.
- `test_combined_human_output`: `run_cli('test-manifest.yaml', 'test-units.yaml', 'test-edge-cases.yaml', 'test-extended.yaml')` → returncode 0 and stdout exactly (compare with `result.stdout.strip()` — trailing-newline tolerant):

```
==================================================
Kubernetes Resource Request Summary
==================================================

Total CPU Requests:    5.225 cores (5225m)
Total Memory Requests: 5.484 GiB (5616.0 MiB)

  CPU: 5225 millicores = 5.225 cores
  Memory: 5,888,802,816 bytes = 5.484 GiB

==================================================
```

- `test_missing_file_reported`: `run_cli('does-not-exist.yaml')` → returncode 1; stderr starts with `Error reading does-not-exist.yaml:` and contains `Warning: No resource requests found in the provided manifests`; stdout contains `Total CPU Requests:    0.000 cores (0m)`.
- `test_no_files_exit_2`: `run_cli()` → returncode 2; stderr contains `error: At least one manifest file must be provided`.
- `test_malformed_yaml_reported`: write a temp file containing `kind: [unclosed` (use `tempfile.NamedTemporaryFile(suffix='.yaml', delete=False)`), run on it → returncode 1; stderr starts with `Error parsing ` and contains `Warning: No resource requests found`; no `Traceback` in stderr. Clean up the temp file in a `finally`.
- `test_non_workload_ignored`: write a temp manifest (`tempfile`, cleaned up in a `finally`) containing a Service, a ConfigMap, and an empty document (`---`), with no resource requests anywhere; run on it → returncode 1; stderr contains no line starting with `Error` (the docs were silently skipped, not crashed on or mis-parsed); stdout contains `0.000 cores (0m)`.
- `test_no_resources_exit_1`: write a temp manifest of its own in the same shape (Service + ConfigMap + empty doc); run on it → returncode 1 and stderr contains `Warning: No resource requests found in the provided manifests` (the zero-total path exits 1, not 0).

- [ ] **Step 2: Run the baseline suite and verify it passes against the unmodified script**

Run: `python3 -m unittest discover -s tests -v`
Expected: all tests PASS. If any assertion fails, the captured value above is wrong or the script changed — do not proceed; re-capture from the current script and fix the expected value.

- [ ] **Step 3: Commit**

```bash
git add tests/test_k8s_resource_sum.py
git commit -m "test: add behavior baseline suite for k8s-resource-sum"
```

---

### Task 2: Use the C YAML loader when available

**Files:**
- Modify: `k8s-resource-sum.py` (import block, `load_yaml_documents`)
- Test: `tests/test_k8s_resource_sum.py`

**Interfaces:**
- Consumes: `run_cli` from Task 1 (for the full-suite regression run).
- Produces: module-level `SAFE_LOADER` (one of `yaml.CSafeLoader` / `yaml.SafeLoader`, chosen at import) — Task 3's `load_yaml_documents` body uses it.

- [ ] **Step 1: Write the failing tests**

Add `TestLoaderSelection(unittest.TestCase)` to `tests/test_k8s_resource_sum.py`:

- A module loader (dash in filename, so no plain import):

```python
def _load_script_module():
    spec = importlib.util.spec_from_file_location('k8s_resource_sum', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
```

- `test_uses_c_safe_loader_when_available`: `import yaml`; `mod = _load_script_module()`; assert `mod.SAFE_LOADER is yaml.CSafeLoader` when `hasattr(yaml, 'CSafeLoader')`, else `mod.SAFE_LOADER is yaml.SafeLoader` (one assertion covering both environments).
- `test_fallback_to_safe_loader_without_c_extension`: `import yaml`; save `yaml.CSafeLoader`; `del yaml.CSafeLoader` (simulates a build without the C extension); in a `try`: `mod = _load_script_module()` and assert `mod.SAFE_LOADER is yaml.SafeLoader`; in `finally`: restore `yaml.CSafeLoader = saved`.
- `test_loader_is_safe`: `mod = _load_script_module()`; assert `mod.SAFE_LOADER in (getattr(yaml, 'CSafeLoader', object()), yaml.SafeLoader)` — the chosen loader is never `yaml.Loader`/`FullLoader`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_k8s_resource_sum.TestLoaderSelection -v`
Expected: all three FAIL with `AttributeError: ... has no attribute 'SAFE_LOADER'`.

- [ ] **Step 3: Implement loader selection in `k8s-resource-sum.py`**

Add right after `import yaml`:

```python
SAFE_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
```

Change `load_yaml_documents`'s parse call from `yaml.safe_load_all(f)` to `yaml.load_all(f, Loader=SAFE_LOADER)` (return type still `List[Dict[str, Any]]` — the list materialization is removed in Task 3).

- [ ] **Step 4: Run the full suite and verify it passes**

Run: `python3 -m unittest discover -s tests -v`
Expected: all tests PASS — the new loader tests plus every Task 1 baseline (proof the C loader changes nothing observable).

- [ ] **Step 5: Commit**

```bash
git add k8s-resource-sum.py tests/test_k8s_resource_sum.py
git commit -m "perf: use PyYAML C loader when available (SafeLoader fallback)"
```

---

### Task 3: Stream documents instead of materializing a list

**Files:**
- Modify: `k8s-resource-sum.py` (`load_yaml_documents` and its type hint, `typing` import)
- Test: `tests/test_k8s_resource_sum.py`

**Interfaces:**
- Consumes: `SAFE_LOADER` from Task 2; `run_cli` and the module-level `_load_script_module()` helper (both added in Tasks 1–2, same test file).
- Produces: `load_yaml_documents(filepath: str) -> Iterator[Dict[str, Any]]` (a generator; callers may not rely on receiving a `List`). Only `calculate_resources` calls it, and only iterates — already compatible.

- [ ] **Step 1: Write the failing test**

Add `TestStreaming(unittest.TestCase)` with:

- `test_load_yaml_documents_returns_generator`: `mod = _load_script_module()`; `result = mod.load_yaml_documents('test-manifest.yaml')`; assert `isinstance(result, types.GeneratorType)` — requires `import types` at top of the test file.

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_k8s_resource_sum.TestStreaming -v`
Expected: FAIL — `isinstance(result, types.GeneratorType)` is False (currently a `list`).

- [ ] **Step 3: Implement streaming in `k8s-resource-sum.py`**

Rewrite `load_yaml_documents` as a generator function (the `yield from` form keeps the file open for the duration of iteration and closes it when exhausted; do **not** use `return yaml.load_all(...)` inside `with open(...)`, which would close the file before iteration starts):

```python
def load_yaml_documents(filepath: str) -> Iterator[Dict[str, Any]]:
    """Yield all YAML documents from a file lazily."""
    with open(filepath, 'r') as f:
        yield from yaml.load_all(f, Loader=SAFE_LOADER)
```

Add `Iterator` to the `typing` import line. No change needed in `calculate_resources`: its existing `try/except (yaml.YAMLError, IOError)` still wraps both the first `next()` (where `open` can raise `IOError`) and every subsequent document (where `yaml.YAMLError` can raise), so error behavior is unchanged.

- [ ] **Step 4: Run the full suite and verify it passes**

Run: `python3 -m unittest discover -s tests -v`
Expected: all tests PASS — especially `test_missing_file_reported` and `test_malformed_yaml_reported`, which pin the deferred-exception paths.

- [ ] **Step 5: Commit**

```bash
git add k8s-resource-sum.py tests/test_k8s_resource_sum.py
git commit -m "perf: stream YAML documents instead of materializing a list"
```

---

### Task 4: Verify against spec (suite + benchmark)

No code changes. This is the gate from the spec's Verification section.

- [ ] **Step 1: Run the full test suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: all tests PASS.

- [ ] **Step 2: Benchmark against the recorded pre-change baseline**

Generate the benchmark file (1,500 Deployments, ~1.05 MiB — same shape as the pre-change baseline) into a temp dir outside the repo, then time the optimized script:

```bash
BENCH=$(mktemp -d)
python3 - "$BENCH/big.yaml" <<'EOF'
import sys
docs = []
for i in range(1500):
    docs.append(f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: svc-{i:05d}
spec:
  replicas: {i % 5 + 1}
  template:
    spec:
      initContainers:
      - name: init
        image: busybox
        resources:
          requests:
            cpu: "10m"
            memory: "32Mi"
      containers:
      - name: app
        image: nginx
        resources:
          requests:
            cpu: "250m"
            memory: "128Mi"
      - name: sidecar
        image: envoy
        resources:
          requests:
            cpu: "100m"
            memory: "64Mi"
---
""")
open(sys.argv[1], 'w').write('\n'.join(docs))
EOF
time python3 k8s-resource-sum.py "$BENCH/big.yaml" -o json
```

Expected: wall-clock **under 1 second**. Pre-change baseline for the same shape of file: **4.2 s** (parse alone 4,062 ms pure-Python vs 426 ms with the C loader). The totals printed must be consistent (non-zero CPU and memory). If the run is slower than 1 s, stop and investigate before claiming success.

- [ ] **Step 3: Report**

Report to the user: suite result, before/after wall-clock, and the final git log of the three commits. Nothing to commit in this task.
