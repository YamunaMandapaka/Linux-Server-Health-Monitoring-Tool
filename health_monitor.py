#!/usr/bin/env python3
"""
Linux Server Health Monitor — checks CPU, memory, disk, uptime, and services.
Suitable for cron or manual runs on Linux VMs; degrades gracefully on macOS.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore[misc, assignment]


class Status(str, Enum):
    OK = "OK"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    INFO = "INFO"
    SKIPPED = "SKIPPED"

    @classmethod
    def worst(cls, *statuses: "Status") -> "Status":
        order = {
            Status.CRITICAL: 4,
            Status.WARNING: 3,
            Status.OK: 2,
            Status.INFO: 1,
            Status.SKIPPED: 0,
        }
        if not statuses:
            return cls.OK
        return max(statuses, key=lambda s: order.get(s, 0))


@dataclass
class CheckResult:
    metric: str
    status: Status
    message: str
    value: str | None = None

    def log_line(self, timestamp: str) -> str:
        value_part = f" value={self.value}" if self.value else ""
        return f"{timestamp} | {self.status.value} | {self.metric} | {self.message}{value_part}"


@dataclass
class MonitorConfig:
    thresholds: dict[str, float]
    services: list[str]
    log_file: Path

    @classmethod
    def from_dict(cls, data: dict[str, Any], base_dir: Path) -> MonitorConfig:
        log_path = Path(data.get("log_file", "logs/health_monitor.log"))
        if not log_path.is_absolute():
            log_path = base_dir / log_path
        return cls(
            thresholds=data.get("thresholds", {}),
            services=list(data.get("services", [])),
            log_file=log_path,
        )


DEFAULT_THRESHOLDS = {
    "cpu_warning": 80.0,
    "cpu_critical": 95.0,
    "memory_warning": 80.0,
    "memory_critical": 95.0,
    "disk_warning": 80.0,
    "disk_critical": 95.0,
}


def load_config(path: Path) -> MonitorConfig:
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    cfg = MonitorConfig.from_dict(data, path.parent.resolve())
    merged = {**DEFAULT_THRESHOLDS, **cfg.thresholds}
    cfg.thresholds = merged
    return cfg


def threshold_status(
    percent: float,
    warning_key: str,
    critical_key: str,
    thresholds: dict[str, float],
) -> Status:
    critical = thresholds.get(critical_key, DEFAULT_THRESHOLDS[critical_key])
    warning = thresholds.get(warning_key, DEFAULT_THRESHOLDS[warning_key])
    if percent >= critical:
        return Status.CRITICAL
    if percent >= warning:
        return Status.WARNING
    return Status.OK


def is_linux() -> bool:
    return platform.system().lower() == "linux"


def has_systemctl() -> bool:
    return shutil.which("systemctl") is not None


def read_proc_stat() -> tuple[int, int]:
    """Return (idle_jiffies, total_jiffies) from first cpu line in /proc/stat."""
    with open("/proc/stat", encoding="utf-8") as fh:
        parts = fh.readline().split()
    # cpu user nice system idle iowait irq softirq steal guest guest_nice
    values = [int(x) for x in parts[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    return idle, total


def get_cpu_usage_percent() -> float:
    if is_linux() and Path("/proc/stat").exists():
        idle1, total1 = read_proc_stat()
        time.sleep(0.2)
        idle2, total2 = read_proc_stat()
        idle_delta = idle2 - idle1
        total_delta = total2 - total1
        if total_delta <= 0:
            return 0.0
        usage = (1.0 - idle_delta / total_delta) * 100.0
        return round(max(0.0, min(100.0, usage)), 1)

    # macOS / non-Linux: load average vs CPU count (approximate; fine for local dev)
    try:
        load1, _, _ = os.getloadavg()
        cpus = os.cpu_count() or 1
        return round(min(100.0, max(0.0, (load1 / cpus) * 100.0)), 1)
    except (OSError, ValueError):
        pass
    raise RuntimeError(
        "Unable to determine CPU usage on this system (use Linux for accurate /proc-based metrics)"
    )


def get_memory_usage_percent() -> tuple[float, str]:
    if is_linux() and Path("/proc/meminfo").exists():
        info: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                info[key.strip()] = int(rest.strip().split()[0])  # kB

        total = info.get("MemTotal", 0)
        available = info.get("MemAvailable", info.get("MemFree", 0))
        if total <= 0:
            raise RuntimeError("Invalid MemTotal in /proc/meminfo")
        used_pct = round((1.0 - available / total) * 100.0, 1)
        used_mb = (total - available) // 1024
        total_mb = total // 1024
        detail = f"{used_mb} MB used of {total_mb} MB"
        return used_pct, detail

    # macOS: vm_stat + sysctl
    try:
        total_bytes = int(
            subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
        )
        vm_out = subprocess.check_output(["vm_stat"], text=True)
        page_size = 4096
        pages: dict[str, int] = {}
        for line in vm_out.splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            num = val.strip().rstrip(".").replace(".", "")
            if num.isdigit():
                pages[key.strip()] = int(num)

        free = pages.get("Pages free", 0) * page_size
        inactive = pages.get("Pages inactive", 0) * page_size
        speculative = pages.get("Pages speculative", 0) * page_size
        available = free + inactive + speculative
        used_pct = round((1.0 - available / total_bytes) * 100.0, 1)
        total_mb = total_bytes // (1024 * 1024)
        used_mb = int((total_bytes - available) / (1024 * 1024))
        return used_pct, f"{used_mb} MB used of {total_mb} MB (approx)"
    except (subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError("Unable to determine memory usage") from exc


def get_disk_usage_percent(path: str = "/") -> tuple[float, str]:
    usage = shutil.disk_usage(path)
    pct = round(usage.used / usage.total * 100.0, 1) if usage.total else 0.0
    used_gb = usage.used / (1024**3)
    total_gb = usage.total / (1024**3)
    detail = f"{used_gb:.1f} GB used of {total_gb:.1f} GB on {path}"
    return pct, detail


def get_uptime() -> tuple[str, str]:
    if is_linux() and Path("/proc/uptime").exists():
        seconds = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    else:
        out = subprocess.check_output(["uptime"], text=True, timeout=5).strip()
        return out, "from uptime command"

    days, rem = divmod(int(seconds), 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    human = " ".join(parts)
    return human, f"{int(seconds)} seconds"


def check_cpu(thresholds: dict[str, float]) -> CheckResult:
    try:
        pct = get_cpu_usage_percent()
    except RuntimeError as exc:
        return CheckResult("cpu", Status.WARNING, str(exc))
    status = threshold_status(pct, "cpu_warning", "cpu_critical", thresholds)
    return CheckResult(
        "cpu",
        status,
        f"CPU usage at {pct}%",
        value=f"{pct}%",
    )


def check_memory(thresholds: dict[str, float]) -> CheckResult:
    try:
        pct, detail = get_memory_usage_percent()
    except RuntimeError as exc:
        return CheckResult("memory", Status.WARNING, str(exc))
    status = threshold_status(pct, "memory_warning", "memory_critical", thresholds)
    return CheckResult(
        "memory",
        status,
        f"Memory usage at {pct}% ({detail})",
        value=f"{pct}%",
    )


def check_disk(thresholds: dict[str, float]) -> CheckResult:
    try:
        pct, detail = get_disk_usage_percent("/")
    except OSError as exc:
        return CheckResult("disk", Status.WARNING, f"Disk check failed: {exc}")
    status = threshold_status(pct, "disk_warning", "disk_critical", thresholds)
    return CheckResult(
        "disk",
        status,
        f"Root disk usage at {pct}% ({detail})",
        value=f"{pct}%",
    )


def check_uptime() -> CheckResult:
    try:
        human, raw = get_uptime()
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult("uptime", Status.WARNING, f"Uptime check failed: {exc}")
    return CheckResult(
        "uptime",
        Status.OK,
        f"System uptime: {human}",
        value=raw,
    )


def service_is_active(name: str) -> tuple[bool, str]:
    result = subprocess.run(
        ["systemctl", "is-active", name],
        capture_output=True,
        text=True,
        timeout=10,
    )
    state = result.stdout.strip() or result.stderr.strip() or "unknown"
    return result.returncode == 0, state


def check_services(services: list[str]) -> list[CheckResult]:
    results: list[CheckResult] = []
    if not services:
        return results

    if not is_linux():
        results.append(
            CheckResult(
                "services",
                Status.SKIPPED,
                "Service checks require Linux with systemd (systemctl). "
                "Run this monitor on a Linux VM for full service monitoring.",
            )
        )
        return results

    if not has_systemctl():
        results.append(
            CheckResult(
                "services",
                Status.SKIPPED,
                "systemctl not found; service checks skipped.",
            )
        )
        return results

    for name in services:
        try:
            active, state = service_is_active(name)
        except subprocess.SubprocessError as exc:
            results.append(
                CheckResult(
                    f"service:{name}",
                    Status.WARNING,
                    f"Could not query service: {exc}",
                )
            )
            continue

        if active:
            results.append(
                CheckResult(
                    f"service:{name}",
                    Status.OK,
                    f"Service '{name}' is active ({state})",
                    value=state,
                )
            )
        else:
            results.append(
                CheckResult(
                    f"service:{name}",
                    Status.CRITICAL,
                    f"Service '{name}' is not active ({state})",
                    value=state,
                )
            )
    return results


def write_log(results: list[CheckResult], log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [r.log_line(timestamp) for r in results]
    with log_file.open("a", encoding="utf-8") as fh:
        for line in lines:
            fh.write(line + "\n")


def send_discord_alert(webhook_url: str, summary: Status, results: list[CheckResult]) -> None:
    alert_lines = [
        r for r in results if r.status in (Status.WARNING, Status.CRITICAL)
    ]
    if summary == Status.OK and not alert_lines:
        return

    hostname = platform.node()
    body_lines = [f"**Health Monitor — {hostname}**", f"Overall: **{summary.value}**", ""]
    if alert_lines:
        body_lines.append("Issues:")
        for r in alert_lines:
            body_lines.append(f"- [{r.status.value}] {r.metric}: {r.message}")
    else:
        body_lines.append("All checks passed within thresholds.")

    payload = json.dumps({"content": "\n".join(body_lines)[:2000]}).encode("utf-8")
    req = urllib_request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib_request.urlopen(req, timeout=15) as resp:
        if resp.status >= 400:
            raise urllib_error.HTTPError(
                webhook_url, resp.status, "Discord webhook failed", resp.headers, None
            )


def print_banner() -> None:
    print("=" * 60)
    print(" Linux Server Health Monitor")
    print("=" * 60)
    print(f" Host: {platform.node()}  |  OS: {platform.system()} {platform.release()}")
    print("-" * 60)


def print_results(results: list[CheckResult]) -> None:
    for r in results:
        icon = {
            Status.OK: "[OK]",
            Status.WARNING: "[WARN]",
            Status.CRITICAL: "[CRIT]",
            Status.INFO: "[INFO]",
            Status.SKIPPED: "[SKIP]",
        }.get(r.status, "[?]")
        print(f" {icon:8} {r.metric:16} {r.message}")
    print("-" * 60)


def print_summary(summary: Status) -> None:
    label = {
        Status.OK: "OK — all checks within thresholds",
        Status.WARNING: "WARNING — review items above",
        Status.CRITICAL: "CRITICAL — immediate attention required",
    }.get(summary, summary.value)
    print(f" SUMMARY: {label}")
    print("=" * 60)


def run_checks(cfg: MonitorConfig) -> tuple[Status, list[CheckResult]]:
    results: list[CheckResult] = [
        check_cpu(cfg.thresholds),
        check_memory(cfg.thresholds),
        check_disk(cfg.thresholds),
        check_uptime(),
    ]
    results.extend(check_services(cfg.services))

    # Overall summary ignores SKIPPED and INFO for severity
    actionable = [r.status for r in results if r.status not in (Status.SKIPPED, Status.INFO)]
    summary = Status.worst(*actionable) if actionable else Status.OK
    return summary, results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Monitor Linux server health (CPU, memory, disk, uptime, services)."
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="Path to JSON config file (default: config.json)",
    )
    parser.add_argument(
        "--no-log",
        action="store_true",
        help="Do not append results to the log file",
    )
    parser.add_argument(
        "--no-discord",
        action="store_true",
        help="Skip Discord webhook even if DISCORD_WEBHOOK_URL is set",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Only print summary line (still logs and alerts)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    base_dir = Path(__file__).resolve().parent

    if load_dotenv is not None:
        load_dotenv(base_dir / ".env")
    else:
        env_path = base_dir / ".env"
        if env_path.exists():
            print(
                "Note: install python-dotenv for .env support (pip install -r requirements.txt)",
                file=sys.stderr,
            )

    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = base_dir / config_path
    if not config_path.exists():
        print(f"Error: config file not found: {config_path}", file=sys.stderr)
        print("Copy config.example.json to config.json and customize.", file=sys.stderr)
        return 2

    cfg = load_config(config_path)
    summary, results = run_checks(cfg)

    if not args.no_log:
        write_log(results, cfg.log_file)

    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if webhook and not args.no_discord:
        try:
            send_discord_alert(webhook, summary, results)
        except (urllib_error.URLError, OSError) as exc:
            print(f"Discord alert failed: {exc}", file=sys.stderr)

    alerts = [r for r in results if r.status in (Status.WARNING, Status.CRITICAL)]
    if alerts:
        print("\n*** ALERTS ***", file=sys.stderr)
        for r in alerts:
            print(f"  [{r.status.value}] {r.metric}: {r.message}", file=sys.stderr)
        print(file=sys.stderr)

    if not args.quiet:
        print_banner()
        print_results(results)
        print_summary(summary)
    else:
        print(f"SUMMARY: {summary.value}")

    # Exit code for cron / scripting: 0 OK, 1 warning, 2 critical
    if summary == Status.CRITICAL:
        return 2
    if summary == Status.WARNING:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
