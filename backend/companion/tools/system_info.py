"""Read-only system diagnostics ("why is my PC slow?", "how much disk space is left?")."""

from __future__ import annotations

import os
import platform
import time
from pathlib import Path

import psutil

from ..platform_utils import os_display_name
from . import ToolContext, tool


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


@tool("system_info", "Show CPU, memory, disk, battery, uptime and the busiest processes.", group="system")
def system_info(ctx: ToolContext) -> str:
    vm = psutil.virtual_memory()
    cpu = psutil.cpu_percent(interval=0.5)
    home = str(Path.home().anchor or "/")
    disk = psutil.disk_usage(home)
    boot = psutil.boot_time()
    up_h = (time.time() - boot) / 3600
    lines = [
        f"OS: {os_display_name()} ({platform.machine()})",
        f"CPU: {psutil.cpu_count(logical=False) or '?'} cores / {psutil.cpu_count()} threads, {cpu:.0f}% busy",
        f"Memory: {_fmt_bytes(vm.used)} of {_fmt_bytes(vm.total)} used ({vm.percent:.0f}%)",
        f"Disk ({home}): {_fmt_bytes(disk.free)} free of {_fmt_bytes(disk.total)} ({disk.percent:.0f}% used)",
        f"Uptime: {up_h:.1f} hours",
    ]
    batt = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if batt is not None:
        lines.append(f"Battery: {batt.percent:.0f}%{' (charging)' if batt.power_plugged else ''}")
    procs = []
    for p in psutil.process_iter(["name"]):
        try:
            p.cpu_percent(None)
            procs.append(p)
        except psutil.Error:
            pass
    time.sleep(0.5)
    usage = []
    for p in procs:
        try:
            usage.append((p.cpu_percent(None), p.memory_info().rss, p.info["name"]))
        except psutil.Error:
            pass
    usage.sort(reverse=True)
    lines.append("Top CPU: " + ", ".join(f"{n} {c:.0f}%" for c, _, n in usage[:5] if n))
    usage.sort(key=lambda t: -t[1])
    lines.append("Top memory: " + ", ".join(f"{n} {_fmt_bytes(m)}" for _, m, n in usage[:5] if n))
    load = os.getloadavg() if hasattr(os, "getloadavg") else None
    if load:
        lines.append(f"Load average: {load[0]:.2f} {load[1]:.2f} {load[2]:.2f}")
    return "\n".join(lines)
