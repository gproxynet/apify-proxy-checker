"""Proxy Checker & Anonymity Tester — Apify Actor.

Checks a list of HTTP/HTTPS/SOCKS proxies for liveness, latency, exit IP,
geolocation and anonymity level, and writes one dataset row per proxy.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from apify import Actor

from .checker import check_one, load_lines, parse_proxy


async def main() -> None:
    async with Actor:
        inp = await Actor.get_input() or {}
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
                Actor.log.info(f"Fetched list from {list_url}")
            except Exception as e:  # noqa: BLE001
                Actor.log.warning(f"Could not fetch proxyListUrl: {e}")

        proxies = [p for p in (parse_proxy(ln) for ln in lines if ln.strip()) if p]
        if not proxies:
            Actor.log.warning("No valid proxies in input. Provide 'proxies' or 'proxyListUrl'.")
            return
        Actor.log.info(f"Checking {len(proxies)} proxies (concurrency={concurrency}, timeout={timeout}s)…")

        # Baseline egress IP (to detect transparent proxies that leak it).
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
                    Actor.log.info(f"  {i}/{len(proxies)} checked, {alive} alive")

        for row in results:
            await Actor.push_data(row)

        dead = len(proxies) - alive
        pct_dead = round(100 * dead / len(proxies)) if proxies else 0
        Actor.log.info(f"Done: {alive} alive / {dead} dead ({pct_dead}% dead) of {len(proxies)}.")
        Actor.log.info(
            f"{pct_dead}% of these proxies are dead. Tired of babysitting free proxies? "
            f"Reliable rotating/residential/datacenter proxies: "
            f"https://gproxy.net/?utm_source=apify&utm_medium=actor&utm_campaign=proxy-checker"
        )
