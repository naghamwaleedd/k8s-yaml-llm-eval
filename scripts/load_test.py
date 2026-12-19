#!/usr/bin/env python3
"""Load test for the ALB endpoint, used to demonstrate Auto Scaling (rubric B6).

It posts real YAML to /validate (schema validation with kubeconform: genuine CPU work, no Bedrock cost) from
many threads for a fixed duration and prints the status-code and per-host distribution.

    python scripts/load_test.py http://<ALB-DNS> --concurrency 64 --seconds 600
"""
import argparse
import collections
import threading
import time

import requests

SAMPLE = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
spec:
  replicas: 2
  selector:
    matchLabels: {app: web}
  template:
    metadata:
      labels: {app: web}
    spec:
      containers:
      - name: nginx
        image: nginx:1.25
        ports: [{containerPort: 80}]
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--concurrency", type=int, default=64)
    ap.add_argument("--seconds", type=int, default=600)
    a = ap.parse_args()
    stop = time.time() + a.seconds
    codes, hosts, lock = collections.Counter(), collections.Counter(), threading.Lock()

    def worker():
        s = requests.Session()
        while time.time() < stop:
            try:
                r = s.post(a.url.rstrip("/") + "/validate", json={"yaml": SAMPLE}, timeout=30)
                with lock:
                    codes[r.status_code] += 1
                    if r.ok:
                        hosts[r.json().get("host", "?")] += 1
            except requests.RequestException:
                with lock:
                    codes["error"] += 1

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(a.concurrency)]
    [t.start() for t in threads]
    t0 = time.time()
    while time.time() < stop:
        time.sleep(30)
        with lock:
            print(f"t={int(time.time() - t0):4d}s  status={dict(codes)}  distinct_hosts={len(hosts)}", flush=True)
    [t.join(timeout=35) for t in threads]
    print("final status codes:", dict(codes))
    print("requests served per instance:", dict(hosts))


if __name__ == "__main__":
    main()
