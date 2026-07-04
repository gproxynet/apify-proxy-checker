"""Proxy Checker & Anonymity Tester — Apify Actor (SDK-free).

The heavy `apify` SDK pulls an unstable transitive stack (crawlee / browserforge
/ pydantic) that breaks on version drift. This actor needs only input, dataset
push and logging, so it talks to the Apify platform directly via the standard
run env vars + REST API using nothing but `requests`.
"""
from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from .checker import check_one, load_lines, parse_proxy

API = os.environ.get("APIFY_API_BASE_URL", "https://api.apify.com").rstrip("/")
TOKEN = os.environ.get("APIFY_TOKEN", "")
KV_STORE = os.environ.get("ACTOR_DEFAULT_KEY_VALUE_STORE_ID", "")
DATASET = os.environ.get("ACTOR_DEFAULT_DATASET_ID", "")
INPUT_KEY = os.environ.get("ACTOR_INPUT_KEY") or os.environ.get("APIFY_INPUT_KEY") or "INPUT"


def log(msg: str) -> None:
    print(msg, flush=True)


def get_input() -> dict:
    if not (KV_STORE and TOKEN):
        return {}
    url = f"{API}/v2/key-value-stores/{KV_STORE}/records/{INPUT_KEY}?token={TOKEN}"
    try:
        r = requests.get(url, timeout=30)
        if r.status_code == 200:
            return r.json()
    except Exception as e:  # noqa: BLE001
        log(f"WARN could not read input: {e}")
    return {}


def push_items(rows: list[dict]) -> None:
    if not (DATASET and TOKEN and rows):
        return
    url = f"{API}/v2/datasets/{DATASET}/items?token={TOKEN}"
    for i in range(0, len(rows), 500):
        chunk = rows[i:i + 500]
        try:
            requests.post(url, json=chunk, timeout=60,
                         headers={"Content-Type": "application/json"}).raise_for_status()
        except Exception as e:  # noqa: BLE001
            log(f"WARN push failed for chunk {i}: {e}")


def run() -> None:
    inp = get_input()
    lines: list[str] = list(inp.get("proxies") or [])
    list_url = (inp.get("proxyListUrl") or "").strip()
    test_url = inp.get("testUrl") or "https://httpbin.org/get"
    timeout = float(inp.get("timeout") or 10)
    concurrency = int(inp.get("concurrency") or 50)
    check_geo = bool(inp.get("checkGeo", True))
    keep_dead = bool(inp.get("keepDead", True))

    if list_url:
        try:
            lines += load_lines(list_url, timeout)
            log(f"Fetched list from {list_url}")
        except Exception as e:  # noqa: BLE001
            log(f"WARN could not fetch proxyListUrl: {e}")

    proxies = [p for p in (parse_proxy(ln) for ln in lines if ln.strip()) if p]
    if not proxies:
        log("No valid proxies in input. Provide 'proxies' or 'proxyListUrl'.")
        return
    log(f"Checking {len(proxies)} proxies (concurrency={concurrency}, timeout={timeout}s)…")

    baseline_ip = ""
    try:
        baseline_ip = (requests.get(test_url, timeout=timeout).json().get("origin") or "").split(",")[0].strip()
    except Exception:  # noqa: BLE001
        pass

    alive = 0
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(check_one, p, test_url, timeout, baseline_ip, check_geo) for p in proxies]
        for i, fut in enumerate(as_completed(futures), 1):
            row = fut.result()
            if row["alive"]:
                alive += 1
            if row["alive"] or keep_dead:
                results.append(row)
            if i % 50 == 0:
                log(f"  {i}/{len(proxies)} checked, {alive} alive")

    push_items(results)

    dead = len(proxies) - alive
    pct_dead = round(100 * dead / len(proxies)) if proxies else 0
    log(f"Done: {alive} alive / {dead} dead ({pct_dead}% dead) of {len(proxies)}.")
    log(f"{pct_dead}% of these proxies are dead. Tired of babysitting free proxies? "
        f"Reliable rotating/residential/datacenter proxies: "
        f"https://gproxy.net/?utm_source=apify&utm_medium=actor&utm_campaign=proxy-checker")


if __name__ == "__main__":
    sys.exit(run())
