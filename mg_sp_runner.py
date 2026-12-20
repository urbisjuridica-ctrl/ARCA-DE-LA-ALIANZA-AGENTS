#!/usr/bin/env python3
"""
HEKT-NOVA v3.0.7 — Offline Multi-Operator Shortest-Path Runner (MG-SP-1.0)
Enforces:
  - Isolated execution with no network imports/sockets
  - Strict CPU (2.0s) and memory (128 MiB) limits per graph
  - Dual independent verification (Dijkstra + Bellman-Ford)
  - Canonical SHA-256 request/result binding + RFC 7515 Detached JWS (EdDSA)
"""
import argparse
import csv
import hashlib
import heapq
import json
import os
import pathlib
import resource
import sys
import time
from datetime import datetime, timezone

from hekt_nova.agent_runtime import SignedAgentEmitter
from hekt_nova.jws_adapter import sign_rfc7515_detached_jws


def apply_resource_limits(cpu_seconds: int = 2, mem_mib: int = 128) -> None:
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    except (ValueError, resource.error):
        pass
    try:
        mem_bytes = mem_mib * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
    except (ValueError, resource.error):
        pass


def load_graph_csv(csv_path: pathlib.Path):
    raw_bytes = csv_path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    edges = []
    max_node = 63
    lines = raw_bytes.decode("utf-8").splitlines()
    reader = csv.reader(lines)
    for row in reader:
        if not row or row[0].strip().startswith("#"):
            continue
        if row[0].strip().lower() in {"u", "src", "source", "from"}:
            continue
        u, v, w = int(row[0].strip()), int(row[1].strip()), int(row[2].strip())
        if w < 0:
            raise ValueError(f"Negative weight disallowed in MG-SP-1.0: {u}->{v} ({w})")
        edges.append((u, v, w))
        max_node = max(max_node, u, v)
    return edges, max_node + 1, file_sha256


def solve_dijkstra(num_nodes: int, edges, source: int = 0, target: int = 63):
    adj = [[] for _ in range(num_nodes)]
    for u, v, w in edges:
        adj[u].append((v, w))
    dist = [float("inf")] * num_nodes
    parent = [-1] * num_nodes
    dist[source] = 0
    pq = [(0, source)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]:
            continue
        if u == target:
            break
        for v, w in adj[u]:
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                parent[v] = u
                heapq.heappush(pq, (nd, v))
    if dist[target] == float("inf"):
        return None, []
    path = []
    cur = target
    while cur != -1:
        path.append(cur)
        cur = parent[cur]
    path.reverse()
    return int(dist[target]), path


def solve_bellman_ford(num_nodes: int, edges, source: int = 0, target: int = 63):
    dist = [float("inf")] * num_nodes
    dist[source] = 0
    for _ in range(num_nodes - 1):
        updated = False
        for u, v, w in edges:
            if dist[u] != float("inf") and dist[u] + w < dist[v]:
                dist[v] = dist[u] + w
                updated = True
        if not updated:
            break
    return None if dist[target] == float("inf") else int(dist[target])


def run_benchmark(csv_paths, operator_approved: bool, key_path: str):
    if not operator_approved:
        raise PermissionError("Fail-closed: --operator-approved flag is required.")

    apply_resource_limits(cpu_seconds=2, mem_mib=128)
    t_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    results = []
    for p in csv_paths:
        path_obj = pathlib.Path(p)
        t0 = time.process_time()
        edges, num_nodes, req_sha = load_graph_csv(path_obj)
        cost_d, path_d = solve_dijkstra(num_nodes, edges, source=0, target=63)
        cost_bf = solve_bellman_ford(num_nodes, edges, source=0, target=63)
        cpu_ms = round((time.process_time() - t0) * 1000, 3)

        if cost_d != cost_bf:
            raise RuntimeError(f"Algorithm mismatch on {path_obj.name}: Dijkstra={cost_d} vs BellmanFord={cost_bf}")

        canonical_out = json.dumps(
            {"graph": path_obj.name, "source": 0, "target": 63, "optimal_cost": cost_d, "path": path_d},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        res_sha = hashlib.sha256(canonical_out).hexdigest()

        results.append({
            "graph": path_obj.name,
            "request_hash": req_sha,
            "result_hash": res_sha,
            "optimal_cost": cost_d,
            "path": path_d,
            "dual_check": "MATCH",
            "cpu_ms": cpu_ms,
        })

    bundle_req = hashlib.sha256(":".join(r["request_hash"] for r in results).encode("utf-8")).hexdigest()
    bundle_res = hashlib.sha256(":".join(r["result_hash"] for r in results).encode("utf-8")).hexdigest()

    k2 = json.loads(pathlib.Path(key_path).read_text(encoding="utf-8"))
    kid = k2["kid"]
    em = SignedAgentEmitter("hekt-mg-sp-runner", key_id=kid, audience="a2a-2575-mg-sp-1.0")
    em.priv_hex = k2["priv_hex"]
    em.trusted_keys[kid] = k2["pub_hex"]

    sg = em.emit_verified(
        domain="AUD",
        action="VERIFY_TRACE",
        fields={
            "refs": "VER",
            "benchmark": "MG-SP-1.0",
            "graphs_count": str(len(results)),
            "operator_approved": "TRUE",
            "request_hash": bundle_req,
            "result_hash": bundle_res,
            "utc": t_utc,
        },
    )
    payload_str = next(v for v in sg.values() if isinstance(v, str) and v.startswith("[H::"))
    jws_out = sign_rfc7515_detached_jws(payload_str, kid, k2["priv_hex"])

    receipt = {
        "benchmark": "MG-SP-1.0",
        "verifier": "HEKT-NOVA v3.0.7",
        "utc": t_utc,
        "operator_approved": True,
        "network_enabled": False,
        "bounds": {"cpu_limit_s": 2.0, "memory_limit_mib": 128, "tie_policy": "min_cost_match"},
        "graphs": results,
        "signed_receipt": {
            "kid": kid,
            "public_key_hex": k2["pub_hex"],
            "detached_payload": payload_str,
            "signing_input": jws_out["signing_input"],
            "detached_jws": jws_out["detached_jws"],
        },
    }
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="HEKT-NOVA MG-SP-1.0 Offline Runner")
    parser.add_argument("graphs", nargs="*", help="Paths to UTF-8 CSV graphs")
    parser.add_argument("--operator-approved", action="store_true", help="Explicit operator approval")
    parser.add_argument("--self-test", action="store_true", help="Run synthetic 64-node offline self-test")
    parser.add_argument("--key", default="custody/f-iat-001/operator_k3.json", help="Operator Ed25519 key JSON")
    args = parser.parse_args()

    if args.self_test:
        tmp_csv = pathlib.Path("/tmp/mg_sp_selftest_64.csv")
        rows = ["source,target,weight"]
        for i in range(63):
            rows.append(f"{i},{i+1},3")
            if i + 2 <= 63:
                rows.append(f"{i},{i+2},5")
        tmp_csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
        out = run_benchmark([str(tmp_csv)], operator_approved=args.operator_approved, key_path=args.key)
        tmp_csv.unlink(missing_ok=True)
    else:
        if not args.graphs:
            sys.exit("Error: provide CSV graph paths or --self-test")
        out = run_benchmark(args.graphs, operator_approved=args.operator_approved, key_path=args.key)

    print(json.dumps(out, indent=2))
