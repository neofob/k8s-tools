import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO_ROOT, 'k8s-resource-sum.py')


def run_cli(*args):
    return subprocess.run(
        [sys.executable, SCRIPT, *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        cwd=REPO_ROOT,
    )


def _load_script_module():
    spec = importlib.util.spec_from_file_location('k8s_resource_sum', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestBaseline(unittest.TestCase):
    def test_manifest_output(self):
        result = run_cli('test-manifest.yaml', '-o', 'json')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {
            'cpu_millicores': 3750,
            'cpu_cores': 3.75,
            'memory_bytes': 4227858432,
            'memory_gib': 3.9375,
            'memory_mib': 4032.0,
        })

    def test_units_output(self):
        result = run_cli('test-units.yaml', '-o', 'json')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {
            'cpu_millicores': 1000,
            'cpu_cores': 1.0,
            'memory_bytes': 1073741824,
            'memory_gib': 1.0,
            'memory_mib': 1024.0,
        })

    def test_edge_cases_output(self):
        result = run_cli('test-edge-cases.yaml', '-o', 'json')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {
            'cpu_millicores': 275,
            'cpu_cores': 0.275,
            'memory_bytes': 184549376,
            'memory_gib': 0.171875,
            'memory_mib': 176.0,
        })

    def test_extended_output(self):
        result = run_cli('test-extended.yaml', '-o', 'json')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {
            'cpu_millicores': 200,
            'cpu_cores': 0.2,
            'memory_bytes': 402653184,
            'memory_gib': 0.375,
            'memory_mib': 384.0,
        })

    def test_combined_human_output(self):
        result = run_cli('test-manifest.yaml', 'test-units.yaml',
                         'test-edge-cases.yaml', 'test-extended.yaml')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), """\
==================================================
Kubernetes Resource Request Summary
==================================================

Total CPU Requests:    5.225 cores (5225m)
Total Memory Requests: 5.484 GiB (5616.0 MiB)

  CPU: 5225 millicores = 5.225 cores
  Memory: 5,888,802,816 bytes = 5.484 GiB

==================================================""")

    def test_missing_file_reported(self):
        result = run_cli('does-not-exist.yaml')
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith('Error reading does-not-exist.yaml:'),
                        result.stderr)
        self.assertIn('Warning: No resource requests found in the provided manifests',
                      result.stderr)
        self.assertIn('Total CPU Requests:    0.000 cores (0m)', result.stdout)

    def test_no_files_exit_2(self):
        result = run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn('error: At least one manifest file must be provided',
                      result.stderr)

    def test_malformed_yaml_reported(self):
        tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
        try:
            with tmp as f:
                f.write('kind: [unclosed')
            result = run_cli(tmp.name)
            self.assertEqual(result.returncode, 1)
            self.assertTrue(result.stderr.startswith('Error parsing '),
                            result.stderr)
            self.assertIn('Warning: No resource requests found', result.stderr)
            self.assertNotIn('Traceback', result.stderr)
        finally:
            os.unlink(tmp.name)

    def test_mid_file_parse_error_counts_nothing(self):
        tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
        try:
            with tmp as f:
                f.write("""\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: first
spec:
  replicas: 1
  template:
    spec:
      containers:
      - name: app
        image: nginx
        resources:
          requests:
            cpu: "100m"
            memory: "64Mi"
---
kind: [unclosed
""")
            result = run_cli(tmp.name)
            self.assertEqual(result.returncode, 1)
            self.assertIn('0.000 cores (0m)', result.stdout)
            self.assertTrue(result.stderr.startswith('Error parsing '),
                            result.stderr)
            self.assertIn('Warning: No resource requests found in the provided manifests',
                          result.stderr)
            self.assertNotIn('Traceback', result.stderr)
        finally:
            os.unlink(tmp.name)

    def test_non_workload_ignored(self):
        tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
        try:
            with tmp as f:
                f.write("""\
apiVersion: v1
kind: Service
metadata:
  name: my-service
spec:
  selector:
    app: my-app
  ports:
    - port: 80
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: my-config
data:
  key: value
---
""")
            result = run_cli(tmp.name)
            self.assertEqual(result.returncode, 1)
            for line in result.stderr.splitlines():
                self.assertFalse(line.startswith('Error'),
                                 'unexpected Error line in stderr: %r' % line)
            self.assertIn('0.000 cores (0m)', result.stdout)
        finally:
            os.unlink(tmp.name)

    def test_no_resources_exit_1(self):
        tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
        try:
            with tmp as f:
                f.write("""\
apiVersion: v1
kind: Service
metadata:
  name: my-service
spec:
  selector:
    app: my-app
  ports:
    - port: 80
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: my-config
data:
  key: value
---
""")
            result = run_cli(tmp.name)
            self.assertEqual(result.returncode, 1)
            self.assertIn('Warning: No resource requests found in the provided manifests',
                          result.stderr)
        finally:
            os.unlink(tmp.name)


class TestLoaderSelection(unittest.TestCase):
    def test_uses_c_safe_loader_when_available(self):
        import yaml
        mod = _load_script_module()
        if hasattr(yaml, 'CSafeLoader'):
            self.assertIs(mod.SAFE_LOADER, yaml.CSafeLoader)
        else:
            self.assertIs(mod.SAFE_LOADER, yaml.SafeLoader)

    def test_fallback_to_safe_loader_without_c_extension(self):
        import yaml
        saved = yaml.CSafeLoader
        del yaml.CSafeLoader
        try:
            mod = _load_script_module()
            self.assertIs(mod.SAFE_LOADER, yaml.SafeLoader)
        finally:
            yaml.CSafeLoader = saved

    def test_loader_is_safe(self):
        import yaml
        mod = _load_script_module()
        self.assertIn(mod.SAFE_LOADER,
                      (getattr(yaml, 'CSafeLoader', object()), yaml.SafeLoader))


class TestStreaming(unittest.TestCase):
    def test_load_yaml_documents_returns_generator(self):
        mod = _load_script_module()
        result = mod.load_yaml_documents('test-manifest.yaml')
        self.assertIsInstance(result, types.GeneratorType)


if __name__ == '__main__':
    unittest.main()
