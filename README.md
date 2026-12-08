# Linux Server Health Monitor

A small, entry-level monitoring script for Linux servers. It checks CPU, memory, disk, uptime, and systemd services, writes structured logs, prints clear terminal output, and optionally sends alerts to Discord via a webhook URL stored in environment variables only.

Designed as a portfolio piece for **NOC**, **Linux Support**, and **Junior System Administrator** roles—demonstrating shell/Python basics, threshold-based alerting, logging, and safe handling of secrets.

---

## Features

- **System health checks**: CPU, memory, root filesystem disk usage, system uptime
- **Service monitoring**: Configurable list of services checked with `systemctl` when available
- **Structured logging**: Timestamp, status, metric, and message appended to a local log file
- **Terminal alerts**: Warning and critical items printed to stderr
- **Optional Discord alerts**: Sends a summary when `DISCORD_WEBHOOK_URL` is set (no hardcoded secrets)
- **Configurable thresholds**: Warning and critical levels for CPU, memory, and disk
- **Summary status**: Overall **OK**, **WARNING**, or **CRITICAL**
- **Cron-friendly**: Documented example schedule; exit codes `0` / `1` / `2` for automation
- **Cross-platform development**: Runs on macOS for local testing; service checks are skipped with a clear message (full service checks need Linux + systemd)

---

## Tech Stack

| Component | Purpose |
|-----------|---------|
| Python 3 | Main monitor logic |
| Bash (`scripts/run_check.sh`) | Convenient wrapper with venv and `.env` loading |
| Linux CLI | `/proc`, `systemctl`, `df`-style checks via standard library |
| `python-dotenv` | Load optional `.env` for webhook URL |
| Discord webhook (optional) | Out-of-band alerts |

No Docker, Kubernetes, Prometheus, or Grafana—kept realistic for junior roles.

---

## Project Structure

```
linux-server-health-monitor/
├── health_monitor.py      # Main monitor script
├── config.example.json    # Example thresholds and services
├── .env.example           # Example environment variables
├── requirements.txt
├── scripts/
│   └── run_check.sh       # Run from project root
├── logs/
│   └── .gitkeep
└── README.md
```

Copy `config.example.json` to `config.json` (gitignored) for your environment.

---

## Setup

### 1. Clone and enter the project

```bash
git clone <your-repo-url> linux-server-health-monitor
cd linux-server-health-monitor
```

### 2. Python virtual environment (recommended)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Configuration

```bash
cp config.example.json config.json
```

Edit `config.json`:

- **`thresholds`**: Percent values for warning and critical (CPU, memory, disk)
- **`services`**: Systemd unit names to check (e.g. `sshd`, `nginx`, `cron`)
- **`log_file`**: Path to the log file (default: `logs/health_monitor.log`)

### 4. Optional Discord webhook

```bash
cp .env.example .env
```

Edit `.env` and set your webhook URL (create one in Discord: Server Settings → Integrations → Webhooks):

```
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
```

Never commit `.env`. It is listed in `.gitignore`.

### 5. Make the helper script executable

```bash
chmod +x scripts/run_check.sh
```

---

## Configure Thresholds and Services

Example `config.json` (after copying from `config.example.json`):

```json
{
  "thresholds": {
    "cpu_warning": 80,
    "cpu_critical": 95,
    "memory_warning": 80,
    "memory_critical": 95,
    "disk_warning": 80,
    "disk_critical": 95
  },
  "services": ["sshd", "nginx", "cron"],
  "log_file": "logs/health_monitor.log"
}
```

| Key | Default | Meaning |
|-----|---------|---------|
| `cpu_warning` / `cpu_critical` | 80 / 95 | CPU utilization % |
| `memory_warning` / `memory_critical` | 80 / 95 | Memory utilization % |
| `disk_warning` / `disk_critical` | 80 / 95 | Root (`/`) disk utilization % |
| `services` | (see example) | `systemctl is-active` for each name |

Inactive services are reported as **CRITICAL**.

---

## How to Run Manually

From the project root:

```bash
# Direct Python
python3 health_monitor.py

# Custom config path
python3 health_monitor.py --config /path/to/config.json

# Skip log file or Discord
python3 health_monitor.py --no-log
python3 health_monitor.py --no-discord

# Quiet mode (summary only)
python3 health_monitor.py --quiet
```

Using the Bash wrapper (loads `.venv` and `.env` if present):

```bash
./scripts/run_check.sh
```

Exit codes (useful for cron or monitoring hooks):

| Code | Meaning |
|------|---------|
| `0` | OK |
| `1` | WARNING |
| `2` | CRITICAL |

---

## Example Output

```
============================================================
 Linux Server Health Monitor
============================================================
 Host: web01  |  OS: Linux 6.1.0-18-amd64
------------------------------------------------------------
 [OK]     cpu              CPU usage at 23.4%
 [OK]     memory           Memory usage at 61.2% (4921 MB used of 8048 MB)
 [WARN]   disk             Root disk usage at 82.1% (41.0 GB used of 50.0 GB on /)
 [OK]     uptime           System uptime: 14d 3h 22m
 [OK]     service:sshd     Service 'sshd' is active (active)
 [CRIT]   service:nginx    Service 'nginx' is not active (inactive)
------------------------------------------------------------
 SUMMARY: CRITICAL — immediate attention required
============================================================

*** ALERTS ***
  [WARNING] disk: Root disk usage at 82.1% (...)
  [CRITICAL] service:nginx: Service 'nginx' is not active (inactive)
```

Log file line format:

```
2026-05-18T14:30:00Z | WARNING | disk | Root disk usage at 82.1% (...) value=82.1%
```

---

## Example Cron Schedule

Do **not** install this automatically—add it manually on the server you want to monitor.

Edit crontab (`crontab -e`). Example: run every 5 minutes, log stdout/stderr to a separate cron log:

```cron
*/5 * * * * cd /opt/linux-server-health-monitor && ./scripts/run_check.sh >> /var/log/health_monitor_cron.log 2>&1
```

Every 15 minutes with explicit Python path:

```cron
*/15 * * * * cd /home/monitor/linux-server-health-monitor && /home/monitor/linux-server-health-monitor/.venv/bin/python3 health_monitor.py >> /var/log/health_monitor_cron.log 2>&1
```

Ensure the monitor user can read `/proc`, run `systemctl` (often requires membership in appropriate groups or root for all units), and write to `logs/`.

---

## Sample Commands for Ubuntu / AlmaLinux Testing

Use these on a lab VM to validate behavior before relying on cron.

### Ubuntu / Debian

```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip
cd linux-server-health-monitor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json

# Inspect live metrics
grep -E '^(cpu |MemTotal|MemAvailable)' /proc/stat /proc/meminfo 2>/dev/null | head
df -h /
uptime

# Service examples
systemctl is-active ssh
systemctl is-active nginx || true

./scripts/run_check.sh
tail -5 logs/health_monitor.log
```

### AlmaLinux / RHEL family

```bash
sudo dnf install -y python3
cd linux-server-health-monitor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json

# AlmaLinux often uses sshd unit name
systemctl is-active sshd
systemctl is-active crond

# Simulate load (optional, in a test VM only)
# stress-ng --cpu 2 --timeout 30s &

./scripts/run_check.sh
echo "Exit code: $?"
```

### Simulate a failed service check (lab only)

```bash
sudo systemctl stop nginx   # if installed and listed in config.json
./scripts/run_check.sh
sudo systemctl start nginx
```

---

## Troubleshooting

| Issue | What to try |
|-------|-------------|
| `Config file not found` | Run `cp config.example.json config.json` from project root |
| Service checks **SKIPPED** on Mac | Expected—use a Linux VM with systemd for full checks |
| CPU on macOS looks different than `top` | Dev mode uses load average vs core count; Linux uses `/proc/stat` for accurate CPU % |
| `systemctl not found` | Install on a systemd-based distro; non-systemd Linux skips services |
| Permission denied on `systemctl` | Run as a user that can query units, or adjust `services` list / sudoers (carefully) |
| Discord alert fails | Verify URL in `.env`, network egress, and that the webhook was not deleted |
| CPU reads `0%` constantly | Ensure `/proc/stat` is readable; avoid running in restricted containers without `/proc` |
| High disk **WARNING** on small root volumes | Lower `disk_warning` in `config.json` or expand the volume |
| Cron does not run | Check `crontab -l`, paths, and permissions on `scripts/run_check.sh` |
| `.env` not loaded | `pip install -r requirements.txt`; wrapper also sources `.env` for shell env |

---

## Security Notes

- Webhook URLs and tokens belong in **`.env` only**—never in source code or `config.json`
- `.env` and log contents are **gitignored** (except `logs/.gitkeep`)
- Discord webhooks are effectively secrets; rotate if exposed
- Run with least privilege; only grant `systemctl` access needed for your service list

---

## Portfolio Relevance

This project shows skills hiring managers look for in **entry-level NOC / Linux Support / Junior SysAdmin** candidates:

- Reading system metrics from standard Linux interfaces (`/proc`, disk usage, uptime)
- Using **systemd**/`systemctl` for service state
- **Threshold-based** operational alerting (OK / WARN / CRIT)
- **Logging** with timestamps for audit and trend review
- Safe **secret handling** (environment variables, `.gitignore`)
- **Automation readiness** (cron example, exit codes, wrapper script)
- Clear **operator-facing output** for tickets and handoffs

In an interview, you can walk through: how CPU % is calculated, why inactive `nginx` is CRITICAL, how you would tune thresholds per server role, and how you would extend the project (email alerts, multiple mount points) without over-engineering day one.

---

## License

MIT — use freely for learning and portfolio purposes.
