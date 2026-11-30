"""Light resource snapshot for the dashboard (RAM, swap, load, temperature). Linux only; fails soft."""
from __future__ import annotations

import glob
import os


def snapshot() -> dict:
    out: dict = {}
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                mem[k] = int(v.strip().split()[0])  # kB
        out["ram_total_mb"] = mem["MemTotal"] // 1024
        out["ram_available_mb"] = mem.get("MemAvailable", 0) // 1024
        out["swap_used_mb"] = (mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) // 1024
    except (OSError, KeyError, ValueError):
        pass
    try:
        out["load_1m"] = os.getloadavg()[0]
    except (OSError, AttributeError):
        pass
    temps = []
    for p in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            with open(p) as f:
                temps.append(int(f.read().strip()) / 1000.0)
        except (OSError, ValueError):
            continue
    if temps:
        out["max_temp_c"] = round(max(temps), 1)
    return out
