"""Read-only inventory. Visible capacity is never permission to use it."""
import argparse
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

import psutil

MIB = 1024**2
SCHEDULERS = {"slurm": ("SLURM_JOB_ID", "sbatch"), "pbs": ("PBS_JOBID", "qsub"),
              "lsf": ("LSB_JOBID", "bsub"), "sge": ("JOB_ID", "qstat")}


def read(path):
    try:
        return path.read_text(errors="replace")[:65536].strip()
    except OSError:
        return ""


def positive(value):
    try:
        number = int(value)
        return number if number > 0 else None
    except (TypeError, ValueError):
        return None


def cgroup_limits(root=Path("/sys/fs/cgroup"), membership=Path("/proc/self/cgroup")):
    """Account for ancestor limits, including a container's mounted cgroup root."""
    cpu, ram, remaining = [], [], []
    for line in read(membership).splitlines():
        if not line.startswith("0::"):
            continue
        relative = Path(line[3:].lstrip("/"))
        folder = root if ".." in relative.parts or relative.is_absolute() else root / relative
        while True:
            fields = read(folder / "cpu.max").split()
            if len(fields) == 2 and positive(fields[0]) and positive(fields[1]):
                cpu.append(int(fields[0]) / int(fields[1]))
            limit = positive(read(folder / "memory.max"))
            if limit:
                ram.append(limit)
                used = read(folder / "memory.current")
                if used.isdecimal():
                    remaining.append(max(0, limit - int(used)))
            if folder == root:
                break
            folder = folder.parent
    return min(cpu, default=None), min(ram, default=None), min(remaining, default=None)


def limits(env, affinity, available, cgroup):
    quota, memory, headroom = cgroup
    cpus = [affinity]
    if quota is not None:
        cpus.append(quota)
    task = positive(env.get("SLURM_CPUS_PER_TASK"))
    for key in ("SLURM_CPUS_PER_TASK", "SLURM_CPUS_ON_NODE", "PBS_NP", "NSLOTS"):
        if value := positive(env.get(key)):
            cpus.append(value)
    ceilings = [memory] if memory else []
    if per_node := positive(env.get("SLURM_MEM_PER_NODE")):
        ceilings.append(per_node * MIB)
    if per_cpu := positive(env.get("SLURM_MEM_PER_CPU")):
        ceilings.append(per_cpu * min(task or 1, affinity) * MIB)
    return dict(cpu_upper_bound=min(cpus), affinity_threads=affinity,
                cgroup_cpu_equivalents=quota, ram_ceiling_bytes=min(ceilings, default=None),
                ram_headroom_upper_bytes=min([available, *ceilings] + ([] if headroom is None else [headroom])),
                cgroup_headroom_bytes=headroom, slurm_task_cpus=task)


def topology():
    if os.name == "nt":
        kernel = ctypes.windll.kernel32
        node = ctypes.c_ulong()
        count = node.value + 1 if kernel.GetNumaHighestNodeNumber(ctypes.byref(node)) else None
        features = [name for index, name in ((10, "sse2"), (39, "avx"), (40, "avx2"), (41, "avx512f"))
                    if kernel.IsProcessorFeaturePresent(index)]
        return count, {}, features
    nodes = {node.name: read(node / "cpulist") for node in Path("/sys/devices/system/node").glob("node[0-9]*")}
    flags = next((line.partition(":")[2] for line in read(Path("/proc/cpuinfo")).splitlines()
                  if line.split(":")[0].strip() in ("flags", "Features")), "")
    return len(nodes) or None, nodes, sorted(flags.split())


def gpu_inventory(env):
    mask = env.get("CUDA_VISIBLE_DEVICES", env.get("NVIDIA_VISIBLE_DEVICES"))
    slots = None if mask is None or mask == "all" else len([i for i in mask.split(",")
            if i.strip().isdecimal() or i.strip().startswith(("MIG-", "GPU-"))])
    report = dict(visibility_count=slots, inventory=[], allocated=None, state="unknown")
    tool = shutil.which("nvidia-smi")
    if slots == 0:
        return dict(report, state="masked")
    if not tool:
        return report
    try:
        raw = subprocess.run([tool, "--query-gpu=name,memory.total,memory.free,utilization.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, check=True, timeout=3).stdout
        for line in raw.splitlines():
            name, total, free, usage = (x.strip() for x in line.rsplit(",", 3))
            report["inventory"].append(dict(name=name, total_mib=positive(total),
                free_mib=int(free) if free.isdecimal() else None,
                utilization_pct=int(usage) if usage.isdecimal() else None))
        report["state"] = "inventory" if report["inventory"] else "unknown"
    except (ValueError, OSError, subprocess.SubprocessError):
        report["inventory"] = []
    return report


def discover(directory=Path(".")):
    env = os.environ
    cpu = psutil.cpu_count() or 1
    try:
        affinity = len(psutil.Process().cpu_affinity()) or cpu
    except (AttributeError, psutil.Error, OSError):
        affinity = cpu
    numa, nodes, features = topology()
    vm = psutil.virtual_memory()
    disk = shutil.disk_usage(directory)
    job = next((k for k, (key, _) in SCHEDULERS.items() if env.get(key)), None)
    constraints = limits(env, affinity, vm.available, cgroup_limits() if sys.platform == "linux" else (None,)*3)
    return {
        "schema": 1, "observed_utc": datetime.now(timezone.utc).isoformat(),
        "os": platform.system(), "architecture": platform.machine(),
        "cpu": dict(physical=psutil.cpu_count(False), logical=cpu, features=features,
                    numa_count=numa, numa_nodes=nodes, utilization_pct=psutil.cpu_percent(interval=.1)),
        "memory": dict(total_bytes=vm.total, available_bytes=vm.available),
        "storage": dict(total_bytes=disk.total, free_bytes=disk.free, quota_remaining_bytes=None,
                        quota_tool=bool(shutil.which("quota"))),
        "scheduler": dict(job=job, clients=[k for k, (_, exe) in SCHEDULERS.items() if shutil.which(exe)]),
        "limits": constraints, "gpu": gpu_inventory(env),
        "containers": [exe for exe in ("apptainer", "singularity", "podman", "docker") if shutil.which(exe)],
        "python": dict(version=platform.python_version(), venv=sys.prefix != sys.base_prefix,
                       conda_active=bool(env.get("CONDA_PREFIX")),
                       commands=[s for s in ("python", "python3", "conda", "uv", "pyenv") if shutil.which(s)]),
        "inference_commands": [s for s in ("ollama", "llama-server", "vllm") if shutil.which(s)],
        "policy": dict(network=None, persistent_service=None, ssh_forwarding=None, deployment_authorized=False),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage", type=Path, default=Path.cwd(), help="Existing intended storage directory")
    args = parser.parse_args()
    if not args.storage.is_dir():
        parser.error("Choose an existing directory")
    print(json.dumps(discover(args.storage), indent=2))


if __name__ == "__main__":
    main()
