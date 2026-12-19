"""Evaluation: key-value wildcard match (upstream metric) and functional unit tests on kind clusters.

The unit-test procedure mirrors upstream CloudEval-YAML (metrics/unit_test.py): write the candidate YAML to
labeled_code.yaml, run the problem's unit_test.sh and look for the marker string. Differences, all deliberate:
  * kind clusters (Docker on EC2) instead of minikube, N clusters in parallel;
  * every test gets a fresh namespace, deleted afterwards, plus cleanup of leftover cluster-scoped objects.
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

MARKER = "cloudeval_unit_test_passed"
UPSTREAM_DIR = Path(os.environ.get("CLOUDEVAL_DIR", "/opt/CloudEval-YAML"))
CLUSTER_SCOPED = "pv,storageclass,clusterrole,clusterrolebinding"


def kv_wildcard(generated: str, reference: str) -> float:
    """Upstream key-value wildcard score in [0, 1]; 0 if the YAML cannot be compared."""
    if str(UPSTREAM_DIR) not in sys.path:
        sys.path.insert(0, str(UPSTREAM_DIR))
    try:
        from metrics import kv_wildcard as upstream  # type: ignore
        return float(upstream.test(generated, reference))
    except Exception:
        return 0.0


def _sh(args, env=None, cwd=None, timeout=60, shell_script: str | None = None) -> tuple[int, str]:
    cmd = ["bash", "-c", shell_script] if shell_script is not None else args
    try:
        p = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"")
        out = out.decode() if isinstance(out, bytes) else out
        return 124, out + "\nTIMEOUT"


class ClusterPool:
    """N independent kind clusters; a unit test borrows one for its whole run."""

    def __init__(self, n: int, timeout_s: int = 180, prefix: str = "k8sllm"):
        self.n, self.timeout_s, self.prefix = n, timeout_s, prefix
        self.q: "queue.Queue[int]" = queue.Queue()

    def kubeconfig(self, i: int) -> str:
        return f"/tmp/kubeconfig-{self.prefix}-{i}"

    def ensure(self) -> None:
        _, existing = _sh(["kind", "get", "clusters"])
        for i in range(self.n):
            name = f"{self.prefix}-{i}"
            if name not in existing.split():
                print(f"creating kind cluster {name} ...", flush=True)
                rc, out = _sh(["kind", "create", "cluster", "--name", name, "--kubeconfig",
                               self.kubeconfig(i), "--wait", "180s"], timeout=400)
                if rc != 0:
                    raise RuntimeError(f"kind create cluster failed: {out[-500:]}")
            else:
                _sh(["kind", "export", "kubeconfig", "--name", name, "--kubeconfig", self.kubeconfig(i)])
            self.q.put(i)

    def run_unit_test(self, problem: dict, yaml_text: str) -> tuple[bool, str]:
        i = self.q.get()
        env = {**os.environ, "KUBECONFIG": self.kubeconfig(i)}
        ns = "t" + uuid.uuid4().hex[:10]
        _, before = _sh(["kubectl", "get", CLUSTER_SCOPED, "-o", "name"], env=env)
        before_set = set(before.split())
        try:
            _sh(["kubectl", "create", "namespace", ns], env=env)
            _sh(["kubectl", "config", "set-context", "--current", f"--namespace={ns}"], env=env)
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / "labeled_code.yaml").write_text(yaml_text)
                for rel, content in problem.get("context_files", {}).items():
                    target = Path(d) / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content)
                _, out = _sh(None, env=env, cwd=d, timeout=self.timeout_s, shell_script=problem["unit_test"])
            return MARKER in out, out[-4000:]
        finally:
            _sh(["kubectl", "delete", "namespace", ns, "--wait=false"], env=env, timeout=30)
            _, after = _sh(["kubectl", "get", CLUSTER_SCOPED, "-o", "name"], env=env)
            leftovers = [x for x in after.split() if x not in before_set]
            if leftovers:
                _sh(["kubectl", "delete", "--ignore-not-found", "--wait=false", *leftovers], env=env, timeout=60)
            self.q.put(i)
