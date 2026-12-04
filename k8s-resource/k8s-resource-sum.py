#!/usr/bin/env python3
"""
Kubernetes Resource Request Calculator

Parses Kubernetes manifest YAML files and calculates the sum of CPU and memory
resource requests from all pods in workload resources (Pod, Deployment, StatefulSet,
DaemonSet, Job, CronJob, ReplicaSet).
"""

import sys
import yaml
SAFE_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
import argparse
from typing import Dict, Iterator, List, Any, Optional, Tuple
from dataclasses import dataclass


@dataclass
class ResourceTotal:
    """Holds total resource requests."""
    cpu_millicores: int = 0
    memory_bytes: int = 0

    def add_cpu(self, millicores: int):
        self.cpu_millicores += millicores

    def add_memory(self, bytes_: int):
        self.memory_bytes += bytes_

    def cpu_cores(self) -> float:
        return self.cpu_millicores / 1000.0

    def memory_gib(self) -> float:
        return self.memory_bytes / (1024 ** 3)

    def memory_mib(self) -> float:
        return self.memory_bytes / (1024 ** 2)

    def __str__(self) -> str:
        cpu_str = f"{self.cpu_cores():.2f} cores"
        if self.cpu_millicores < 1000:
            cpu_str = f"{self.cpu_millicores}m"

        mem_gib = self.memory_gib()
        if mem_gib >= 1:
            mem_str = f"{mem_gib:.2f} GiB"
        else:
            mem_str = f"{self.memory_mib():.2f} MiB"

        return f"CPU: {cpu_str}, Memory: {mem_str}"


# Kubernetes workload resource kinds that contain pod templates
WORKLOAD_KINDS = {
    'Pod',
    'Deployment',
    'StatefulSet',
    'DaemonSet',
    'Job',
    'CronJob',
    'ReplicaSet',
    'ReplicationController',
}

# Resource kinds that have pod templates directly under .spec.template
TEMPLATE_KINDS = {
    'Deployment',
    'StatefulSet',
    'DaemonSet',
    'Job',
    'CronJob',
    'ReplicaSet',
    'ReplicationController',
}


# SI and binary unit multipliers
CPU_UNITS = {
    'm': 1,           # millicores
    '': 1000,         # cores
}

MEMORY_UNITS = {
    'Ki': 1024,
    'Mi': 1024 ** 2,
    'Gi': 1024 ** 3,
    'Ti': 1024 ** 4,
    'Pi': 1024 ** 5,
    'Ei': 1024 ** 6,
    'k': 1000,
    'M': 1000 ** 2,
    'G': 1000 ** 3,
    'T': 1000 ** 4,
    'P': 1000 ** 5,
    'E': 1000 ** 6,
}


def parse_cpu(cpu_str: str) -> int:
    """
    Parse CPU string to millicores.
    Examples: '500m' -> 500, '1' -> 1000, '2.5' -> 2500
    """
    cpu_str = cpu_str.strip()
    if cpu_str.endswith('m'):
        return int(float(cpu_str[:-1]))
    return int(float(cpu_str) * 1000)


def parse_memory(mem_str: str) -> int:
    """
    Parse memory string to bytes.
    Examples: '512Mi' -> 512*1024^2, '1Gi' -> 1024^3, '500M' -> 500*1000^2
    """
    mem_str = mem_str.strip()

    # Check for binary units (Ki, Mi, Gi, etc.)
    for unit, multiplier in MEMORY_UNITS.items():
        if mem_str.endswith(unit):
            value = float(mem_str[:-len(unit)])
            return int(value * multiplier)

    # No unit - assume bytes
    return int(float(mem_str))


def extract_resources_from_container(container: Dict[str, Any]) -> Tuple[int, int]:
    """
    Extract CPU and memory requests from a container spec.
    Returns (cpu_millicores, memory_bytes).
    """
    cpu_millicores = 0
    memory_bytes = 0

    resources = container.get('resources', {})
    requests = resources.get('requests', {})

    if 'cpu' in requests:
        cpu_millicores = parse_cpu(requests['cpu'])

    if 'memory' in requests:
        memory_bytes = parse_memory(requests['memory'])

    return cpu_millicores, memory_bytes


def extract_resources_from_pod_spec(pod_spec: Dict[str, Any]) -> Tuple[int, int]:
    """
    Extract total CPU and memory requests from a pod spec (including init containers).
    Returns (cpu_millicores, memory_bytes).
    """
    total_cpu = 0
    total_memory = 0

    # Regular containers
    for container in pod_spec.get('containers', []):
        cpu, mem = extract_resources_from_container(container)
        total_cpu += cpu
        total_memory += mem

    # Init containers
    for container in pod_spec.get('initContainers', []):
        cpu, mem = extract_resources_from_container(container)
        total_cpu += cpu
        total_memory += mem

    # Ephemeral containers (less common)
    for container in pod_spec.get('ephemeralContainers', []):
        cpu, mem = extract_resources_from_container(container)
        total_cpu += cpu
        total_memory += mem

    return total_cpu, total_memory


def get_pod_template(resource: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Get the pod template from a workload resource.
    Returns the pod template spec or None if not found.
    """
    kind = resource.get('kind', '')

    if kind == 'Pod':
        return resource.get('spec', {})

    if kind in TEMPLATE_KINDS:
        spec = resource.get('spec', {})
        
        # CronJob has a different structure: spec.jobTemplate.spec.template.spec
        if kind == 'CronJob':
            job_template = spec.get('jobTemplate', {})
            job_spec = job_template.get('spec', {})  # This is the Job spec inside CronJob
            template = job_spec.get('template', {})
            return template.get('spec', {})
        
        # Standard workload resources: spec.template.spec
        template = spec.get('template', {})
        return template.get('spec', {})

    return None


def process_resource(resource: Dict[str, Any], totals: ResourceTotal) -> bool:
    """
    Process a single Kubernetes resource, adding its resource requests to totals.
    Returns True if the resource was processed (is a workload), False otherwise.
    """
    if not isinstance(resource, dict):
        return False

    kind = resource.get('kind', '')
    if kind not in WORKLOAD_KINDS:
        return False

    pod_spec = get_pod_template(resource)
    if not pod_spec:
        return False

    cpu, mem = extract_resources_from_pod_spec(pod_spec)

    # For replicated resources, multiply by replica count (if specified)
    replicas = 1
    if kind == 'CronJob':
        # CronJob: replicas = parallelism (or completions if higher)
        spec = resource.get('spec', {})
        job_template = spec.get('jobTemplate', {})
        job_spec = job_template.get('spec', {})
        parallelism = job_spec.get('parallelism', 1) or 1
        completions = job_spec.get('completions', 1) or 1
        replicas = max(parallelism, completions)
    elif kind in TEMPLATE_KINDS:
        spec = resource.get('spec', {})
        replicas = spec.get('replicas', 1)

    totals.add_cpu(cpu * replicas)
    totals.add_memory(mem * replicas)

    return True


def load_yaml_documents(filepath: str) -> Iterator[Dict[str, Any]]:
    """Yield all YAML documents from a file lazily."""
    with open(filepath, 'r') as f:
        yield from yaml.load_all(f, Loader=SAFE_LOADER)


def calculate_resources(filepaths: List[str]) -> ResourceTotal:
    """Calculate total resource requests from manifest files."""
    totals = ResourceTotal()

    for filepath in filepaths:
        try:
            documents = list(load_yaml_documents(filepath))
            for doc in documents:
                if doc is None:
                    continue
                process_resource(doc, totals)
        except yaml.YAMLError as e:
            print(f"Error parsing {filepath}: {e}", file=sys.stderr)
        except IOError as e:
            print(f"Error reading {filepath}: {e}", file=sys.stderr)

    return totals


def format_output(totals: ResourceTotal, show_details: bool = False) -> str:
    """Format the output as a human-readable summary."""
    lines = []
    lines.append("=" * 50)
    lines.append("Kubernetes Resource Request Summary")
    lines.append("=" * 50)

    lines.append(f"\nTotal CPU Requests:    {totals.cpu_cores():.3f} cores ({totals.cpu_millicores}m)")
    lines.append(f"Total Memory Requests: {totals.memory_gib():.3f} GiB ({totals.memory_mib():.1f} MiB)")

    if totals.cpu_millicores > 0:
        lines.append(f"\n  CPU: {totals.cpu_millicores} millicores = {totals.cpu_cores():.3f} cores")
    if totals.memory_bytes > 0:
        gib = totals.memory_gib()
        mib = totals.memory_mib()
        if gib >= 1:
            lines.append(f"  Memory: {totals.memory_bytes:,} bytes = {gib:.3f} GiB")
        else:
            lines.append(f"  Memory: {totals.memory_bytes:,} bytes = {mib:.1f} MiB")

    lines.append("\n" + "=" * 50)

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description='Calculate total CPU and memory requests from Kubernetes manifests',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s deployment.yaml
  %(prog)s manifests/*.yaml
  %(prog)s -f deployment.yaml -f service.yaml
        """
    )
    parser.add_argument(
        'files',
        nargs='*',
        help='Kubernetes manifest YAML files (supports multiple documents per file)'
    )
    parser.add_argument(
        '-f', '--file',
        action='append',
        dest='files',
        help='Additional manifest file (can be used multiple times)'
    )
    parser.add_argument(
        '-o', '--output',
        choices=['human', 'json'],
        default='human',
        help='Output format (default: human)'
    )
    parser.add_argument(
        '-v', '--verbose',
        action='store_true',
        help='Show detailed breakdown per resource'
    )

    args = parser.parse_args()

    if not args.files:
        parser.error("At least one manifest file must be provided")

    totals = calculate_resources(args.files)

    if args.output == 'json':
        import json
        output = {
            'cpu_millicores': totals.cpu_millicores,
            'cpu_cores': totals.cpu_cores(),
            'memory_bytes': totals.memory_bytes,
            'memory_gib': totals.memory_gib(),
            'memory_mib': totals.memory_mib(),
        }
        print(json.dumps(output, indent=2))
    else:
        print(format_output(totals, args.verbose))

    # Exit with error code if no resources found
    if totals.cpu_millicores == 0 and totals.memory_bytes == 0:
        print("\nWarning: No resource requests found in the provided manifests", file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()