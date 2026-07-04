"""Pure proxy-checking logic (no Apify dependency) — unit-testable standalone."""
from __future__ import annotations

import re
import time
import urllib.request

import requests

PROXY_HEADER_KEYS = (
    "Via", "X-Forwarded-For", "Forwarded", "Proxy-Connection", "X-Real-Ip", "X-Proxy-Id",
)
_LINE = re.compile(r"^\s*(?:(?P<scheme>socks5|socks4|https?)://)?"
                   r"(?:(?P<user>[^:@/\s]+):(?P<pw>[^@/\s]+)@)?"
                   r"(?P<host>[^:@/\s]+):(?P<port>\d+)"
                   r"(?::(?P<user2>[^:@/\s]+):(?P<pw2>[^:@/\s]+))?\s*$")


def parse_proxy(line: str) -> dict | None:
    m = _LINE.match(line)
    if not m:
        return None
    g = m.groupdict()
    scheme = g["scheme"] or "http"
    user = g["user"] or g["user2"] or ""
    pw = g["pw"] or g["pw2"] or ""
    auth = f"{user}:{pw}@" if user else ""
    url = f"{scheme}://{auth}{g['host']}:{g['port']}"
    return {"raw": line.strip(), "url": url, "scheme": scheme,
            "host": g["host"], "port": int(g["port"])}


def check_one(p: dict, test_url: str, timeout: float, baseline_ip: str, check_geo: bool) -> dict:
    row = {"proxy": p["raw"], "host": p["host"], "port": p["port"],
           "protocol": p["scheme"], "alive": False, "latency_ms": None,
           "exit_ip": None, "country": None, "city": None,
           "anonymity": None, "error": None}
    proxies = {"http": p["url"], "https": p["url"]}
    t0 = time.perf_counter()
    try:
        r = requests.get(test_url, proxies=proxies, timeout=timeout,
                         headers={"User-Agent": "proxy-checker (apify)"})
        row["latency_ms"] = int((time.perf_counter() - t0) * 1000)
        r.raise_for_status()
        data = r.json()
        row["alive"] = True
        row["exit_ip"] = (data.get("origin") or "").split(",")[0].strip()
        headers = {k.lower(): v for k, v in (data.get("headers") or {}).items()}
        blob = " ".join(str(v) for v in data.values())
        has_proxy_hdr = any(k.lower() in headers for k in PROXY_HEADER_KEYS)
        if baseline_ip and baseline_ip in blob:
            row["anonymity"] = "transparent"
        elif has_proxy_hdr:
            row["anonymity"] = "anonymous"
        else:
            row["anonymity"] = "elite"
    except Exception as e:  # noqa: BLE001
        row["error"] = type(e).__name__
        return row

    if check_geo and row["exit_ip"]:
        try:
            geo = requests.get(f"https://ipwho.is/{row['exit_ip']}", timeout=timeout).json()
            if geo.get("success"):
                row["country"] = geo.get("country_code")
                row["city"] = geo.get("city")
        except Exception:  # noqa: BLE001
            pass
    return row


def load_lines(url: str, timeout: float) -> list[str]:
    req = urllib.request.Request(url, headers={"User-Agent": "proxy-checker (apify)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace").splitlines()
