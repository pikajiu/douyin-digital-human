"""Public tunnel helpers for Google Colab (cpolar for China direct access, cloudflared fallback)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

CPOLAR_DOWNLOAD_URL = (
    "https://www.cpolar.com/static/downloads/releases/3.3.12/cpolar-stable-linux-amd64.zip"
)
CPOLAR_BIN_PATH = Path("/usr/local/bin/cpolar")
CPOLAR_API_URL = "http://127.0.0.1:4040/api/tunnels"


def ensure_cpolar_installed(bin_path: Path = CPOLAR_BIN_PATH) -> Path:
    """Download and install the cpolar Linux amd64 binary if not already present."""
    if bin_path.exists() and os.access(bin_path, os.X_OK):
        return bin_path

    tmp_zip = Path("/tmp/cpolar-stable-linux-amd64.zip")
    subprocess.run(
        ["curl", "-fLsS", "--max-time", "60", CPOLAR_DOWNLOAD_URL, "-o", str(tmp_zip)],
        check=True,
    )
    with zipfile.ZipFile(tmp_zip, "r") as zf:
        member = next((n for n in zf.namelist() if n.endswith("cpolar")), None)
        if not member:
            raise RuntimeError("cpolar 压缩包中未找到 cpolar 可执行文件")
        with zf.open(member) as src, open(bin_path, "wb") as dst:
            shutil.copyfileobj(src, dst)
    os.chmod(bin_path, 0o755)
    tmp_zip.unlink(missing_ok=True)
    return bin_path


def build_cpolar_config(
    authtoken: str,
    tunnels: dict[str, int],
    region: str = "cn_top",
) -> str:
    """Build a cpolar.yml configuration string for one or more local HTTP ports."""
    token = authtoken.strip()
    if not token:
        raise ValueError("CPOLAR_AUTHTOKEN 不能为空")
    lines = [
        f"authtoken: {token}",
        f"region: {region.strip() or 'cn_top'}",
        "tunnels:",
    ]
    for name, port in tunnels.items():
        lines.append(f"  {name}:")
        lines.append("    proto: http")
        lines.append(f"    addr: {int(port)}")
    return "\n".join(lines) + "\n"


def parse_cpolar_tunnels_api(
    payload: dict[str, Any],
    tunnels: dict[str, int],
) -> dict[str, str]:
    """Extract preferred public URLs (https preferred over http) from cpolar's 4040 API JSON."""
    results: dict[str, str] = {}
    items = payload.get("tunnels") or []
    if not isinstance(items, list):
        return results

    for name, port in tunnels.items():
        port_str = str(int(port))
        best_url = ""
        for item in items:
            if not isinstance(item, dict):
                continue
            t_name = str(item.get("name", ""))
            cfg = item.get("config") or {}
            addr = str(cfg.get("addr", "")) if isinstance(cfg, dict) else ""
            pub_url = str(item.get("public_url", "")).strip().rstrip("/")
            if not pub_url.startswith(("http://", "https://")):
                continue

            matched = (
                t_name == name
                or t_name.startswith(f"{name} ")
                or t_name.startswith(f"{name}(")
                or addr == port_str
                or addr.endswith(f":{port_str}")
            )
            if not matched:
                continue

            if pub_url.startswith("https://"):
                best_url = pub_url
                break
            if not best_url:
                best_url = pub_url
        if best_url:
            results[name] = best_url
    return results


def parse_cpolar_log_urls(log_text: str, tunnels: dict[str, int]) -> dict[str, str]:
    """Fallback parser that extracts cpolar tunnel URLs from stdout log lines."""
    results: dict[str, str] = {}
    # Example log line: t=... lvl=info msg="started tunnel" obj=tunnels name=controller addr=http://localhost:8090 url=https://xxxx.r1.cpolar.top
    line_re = re.compile(
        r"name=(?P<name>[^\s]+).*?url=(?P<url>https?://[^\s\"']+)",
    )
    for line in log_text.splitlines():
        m = line_re.search(line)
        if not m:
            continue
        raw_name = m.group("name").strip("\"'")
        url = m.group("url").strip("\"'").rstrip("/")
        for name in tunnels:
            if raw_name == name or raw_name.startswith(f"{name}(") or raw_name.startswith(f"{name} "):
                if url.startswith("https://") or name not in results:
                    results[name] = url
    return results


def start_cpolar_tunnels(
    authtoken: str,
    tunnels: dict[str, int],
    region: str = "cn_top",
    config_path: Path = Path("/content/cpolar.yml"),
    log_path: Path = Path("/content/cpolar.log"),
    timeout_sec: int = 35,
) -> dict[str, str]:
    """Start a single cpolar client exposing all configured HTTP tunnels and return their public URLs."""
    bin_path = ensure_cpolar_installed()
    subprocess.run(["pkill", "-f", "cpolar start-all"], stderr=subprocess.DEVNULL)
    time.sleep(0.5)

    cfg_text = build_cpolar_config(authtoken=authtoken, tunnels=tunnels, region=region)
    config_path.write_text(cfg_text, encoding="utf-8")

    log_f = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(bin_path), "start-all", f"-config={config_path}", "-log=stdout"],
        stdout=log_f,
        stderr=subprocess.STDOUT,
    )

    deadline = time.time() + timeout_sec
    found: dict[str, str] = {}
    while time.time() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="ignore")[-1500:]
            raise RuntimeError(
                f"cpolar 启动失败 (code={proc.returncode})，请检查 CPOLAR_AUTHTOKEN 是否正确。\n{tail}"
            )

        try:
            with urllib.request.urlopen(CPOLAR_API_URL, timeout=1.5) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    found.update(parse_cpolar_tunnels_api(payload, tunnels))
        except Exception:
            pass

        if len(found) < len(tunnels):
            log_text = log_path.read_text(encoding="utf-8", errors="ignore")
            for k, v in parse_cpolar_log_urls(log_text, tunnels).items():
                if k not in found or v.startswith("https://"):
                    found[k] = v

        if len(found) == len(tunnels) and all(v.startswith("https://") for v in found.values()):
            return found

        time.sleep(0.8)

    if found:
        return found

    tail = log_path.read_text(encoding="utf-8", errors="ignore")[-1500:]
    raise TimeoutError(
        f"等待 cpolar 公网地址超时（{timeout_sec}s），请检查 CPOLAR_AUTHTOKEN 或网络。\n{tail}"
    )


def start_cf_tunnel(port: int, log_file: str, timeout_sec: int = 30) -> str | None:
    """Start a Cloudflare Quick Tunnel (trycloudflare.com) for a single local port."""
    p = Path(log_file)
    f = open(p, "w", encoding="utf-8")
    subprocess.Popen(
        ["cloudflared", "tunnel", "--protocol", "http2", "--url", f"http://127.0.0.1:{port}"],
        stdin=subprocess.DEVNULL,
        stdout=f,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", p.read_text(errors="ignore"))
        if m:
            return m.group(0)
        time.sleep(0.5)
    return None


LOCALHOST_RUN_URL_RE = re.compile(r"https://[a-zA-Z0-9.-]+\.lhr\.life")
PINGGY_URL_RE = re.compile(r"https://[a-zA-Z0-9.-]+\.(?:pinggy-free\.link|pinggy\.link|pinggy\.net)")


def parse_ssh_tunnel_url(text: str, provider: str) -> str | None:
    """Extract the public HTTPS tunnel URL from localhost.run or pinggy SSH output."""
    pattern = LOCALHOST_RUN_URL_RE if provider == "localhost.run" else PINGGY_URL_RE
    m = pattern.search(text)
    return m.group(0).rstrip("/") if m else None


def build_ssh_tunnel_cmd(port: int, provider: str) -> list[str]:
    """Build a non-interactive SSH reverse tunnel command for localhost.run or pinggy."""
    base = [
        "ssh",
        "-T",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "ConnectTimeout=15",
    ]
    if provider == "localhost.run":
        return base + ["-R", f"80:127.0.0.1:{int(port)}", "nokey@localhost.run"]
    if provider == "pinggy":
        return base + ["-p", "443", f"-R0:127.0.0.1:{int(port)}", "a.pinggy.io"]
    raise ValueError(f"不支持的 SSH 隧道服务商: {provider}")


def start_ssh_tunnel(
    port: int,
    provider: str = "localhost.run",
    log_file: str | None = None,
    timeout_sec: int = 25,
) -> str | None:
    """Start a zero-registration SSH tunnel (localhost.run or pinggy) and return its HTTPS URL."""
    log_path = Path(log_file or f"/content/ssh_{provider.replace('.', '_')}_{port}.log")
    cmd = build_ssh_tunnel_cmd(port=port, provider=provider)
    f = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=f,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        text = log_path.read_text(encoding="utf-8", errors="ignore")
        url = parse_ssh_tunnel_url(text, provider)
        if url:
            return url
        if proc.poll() is not None:
            return None
        time.sleep(0.5)
    proc.terminate()
    return None


def start_ssh_tunnel_with_fallback(
    port: int,
    primary: str = "localhost.run",
    timeout_sec: int = 25,
) -> tuple[str | None, str]:
    """Try primary SSH tunnel provider, automatically falling back to the other if unavailable."""
    secondary = "pinggy" if primary == "localhost.run" else "localhost.run"
    url = start_ssh_tunnel(port=port, provider=primary, timeout_sec=timeout_sec)
    if url:
        return url, primary
    url = start_ssh_tunnel(port=port, provider=secondary, timeout_sec=timeout_sec)
    if url:
        return url, secondary
    return None, primary

