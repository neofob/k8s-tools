# Kubernetes Resource Calculator

A Python script to calculate total CPU and memory resource requests from Kubernetes manifest YAML files.

## Features

- Parses multiple YAML documents from single or multiple files
- Supports all Kubernetes workload resources:
  - Pod
  - Deployment
  - StatefulSet
  - DaemonSet
  - Job
  - CronJob
  - ReplicaSet
  - ReplicationController
- Handles standard Kubernetes resource formats:
  - CPU: millicores (`500m`), cores (`1`, `0.5`)
  - Memory: binary (`512Mi`, `1Gi`, `256Ki`) and decimal (`500M`, `1G`)
- Accounts for replica counts (Deployment, StatefulSet, etc.) and parallelism (CronJob)
- Includes init containers and ephemeral containers
- Outputs human-readable summary or JSON

## Installation

```bash
# Make executable
chmod +x k8s-resource-sum.py

# Or run directly with python3
python3 k8s-resource-sum.py
```

## Usage

```bash
# Single file
python3 k8s-resource-sum.py deployment.yaml

# Multiple files
python3 k8s-resource-sum.py deployment.yaml service.yaml

# Using glob patterns
python3 k8s-resource-sum.py manifests/*.yaml

# Using -f flag
python3 k8s-resource-sum.py -f deployment.yaml -f service.yaml

# JSON output
python3 k8s-resource-sum.py deployment.yaml -o json
```

## Example Output

### Human-readable (default)
```
==================================================
Kubernetes Resource Request Summary
==================================================

Total CPU Requests:    3.750 cores (3750m)
Total Memory Requests: 3.938 GiB (4032.0 MiB)

  CPU: 3750 millicores = 3.750 cores
  Memory: 4,227,858,432 bytes = 3.938 GiB

==================================================
```

### JSON output
```json
{
  "cpu_millicores": 3750,
  "cpu_cores": 3.75,
  "memory_bytes": 4227858432,
  "memory_gib": 3.9375,
  "memory_mib": 4032.0
}
```

## Supported Resource Formats

| Format | Example | Parsed Value |
|--------|---------|--------------|
| CPU (millicores) | `500m` | 500 millicores |
| CPU (cores) | `1` | 1000 millicores |
| CPU (fractional) | `0.5` | 500 millicores |
| Memory (binary) | `1Gi` | 1,073,741,824 bytes |
| Memory (binary) | `512Mi` | 536,870,912 bytes |
| Memory (binary) | `256Ki` | 262,144 bytes |
| Memory (decimal) | `1G` | 1,000,000,000 bytes |
| Memory (decimal) | `500M` | 500,000,000 bytes |

## Requirements

- Python 3.6+
- PyYAML (`pip install pyyaml`)

## License

GPL v3
