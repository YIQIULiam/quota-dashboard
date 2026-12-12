"""Mihomo /traffic stream with TUN and default-route counter fallbacks."""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event

import psutil
import yaml

from .pipe import Pipe, valid_pipe

_CORES = re.compile(r"(?:(?:verge-|flclash-)?mihomo|clash(?:-meta|-win64)?|flclashcore)"
                    r"(?:-alpha|-amd64|-windows-amd64)?(?:\.exe)?$", re.I)
_TUN = re.compile(r"^(?:meta|mihomo|clash|flclash|wintun|sing[- ]?box|tun\d+)(?:$|[\s_-])", re.I)
_PIPE_ROOT = r"\\.\pipe"
_UNAVAILABLE = (OSError, ValueError, http.client.HTTPException, psutil.Error)


@dataclass(frozen=True)
class Traffic:
    down: float | None = None
    up: float | None = None
    source: str = "正在识别流量来源"


@dataclass(frozen=True)
class Endpoint:
    pipe: str = field(default="", repr=False)
    port: int = 0
    secret: str = field(default="", repr=False)


def _configs():
    home = Path.home()
    roaming = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
    for folder in (roaming / "io.github.clash-verge-rev.clash-verge-rev",
                   roaming / "io.github.zzzgydi.clash-verge", roaming / "com.follow.clash",
                   roaming / "com.follow.clash/FlClash", roaming / "FlClash",
                   home / ".config/mihomo", home / ".config/clash"):
        for name in ("clash-verge.yaml", "config.yaml", "config.yml"):
            if (folder / name).is_file():
                yield folder / name
                # A generated runtime config takes precedence over inactive defaults.
                break


def _settings(path: Path) -> dict[str, str]:
    """Only parse the three controller scalars. Ignore profiles and node details."""
    fields = {}
    with path.open("rb") as file:
        raw = file.read(1024 * 1024).decode("utf-8-sig", errors="ignore")
    for line in raw.splitlines():
        if re.match(r"^(external-controller(?:-pipe)?|secret)\s*:", line) and len(line) <= 2048:
            try:
                row = yaml.load(line, Loader=yaml.BaseLoader)
            except (yaml.YAMLError, RecursionError):
                continue
            if isinstance(row, dict):
                fields.update({k: v for k, v in row.items() if isinstance(v, str)})
    return fields


def _endpoints():
    pipes, tcp = [], []
    for path in _configs():
        try:
            config = _settings(path)
        except OSError:
            continue
        pipe = config.get("external-controller-pipe", "")
        if valid_pipe(pipe):
            pipes.append(pipe)
        addr = config.get("external-controller", "")
        match = re.fullmatch(r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0)?:(\d{1,5})", addr, re.I)
        if match and 0 < int(match[1]) < 65536:
            tcp.append(Endpoint(port=int(match[1]), secret=config.get("secret", "")))
    if os.name == "nt":
        try:
            # Verge service mode can replace the sidecar name from the YAML at launch.
            live = [_PIPE_ROOT + "\\" + n for n in os.listdir(_PIPE_ROOT)
                    if n.lower().startswith(("verge-mihomo", "mihomo", "clash", "flclash"))]
            pipes = [p for p in pipes if p in live] + [p for p in live if valid_pipe(p)]
        except OSError:
            pass
        for pipe in dict.fromkeys(pipes):
            yield Endpoint(pipe=pipe)
    yield from tcp


def _local_socket(port: int, allowed: set[int]):
    # Validate the *connected* server process before sending a controller secret.
    sock = socket.create_connection(("127.0.0.1", port), timeout=2.6)
    try:
        peer, client = sock.getpeername(), sock.getsockname()
        if not any(c.pid in allowed and c.laddr == peer and c.raddr == client
                   for c in psutil.net_connections(kind="tcp4")):
            raise OSError("Unverified controller")
        return sock
    except Exception:
        sock.close()
        raise


def _rates(line: bytes, source: str) -> Traffic:
    if not line.endswith(b"\n") or len(line) > 4096:
        raise ValueError("Invalid controller response")
    try:
        obj = json.loads(line)
    except RecursionError:
        raise ValueError("Invalid traffic record") from None
    if not isinstance(obj, dict):
        raise ValueError("Invalid traffic record")
    values = [obj.get(key) for key in ("down", "up")]
    if any(type(v) not in (int, float) or not 0 <= v < 2**63 for v in values):
        raise ValueError("Invalid traffic counters")
    return Traffic(*values, source)


def _stream(endpoint: Endpoint, owners: set[int], stop: Event, client: str):
    pipe = endpoint.pipe
    source = client + (" · 命名管道 /traffic" if pipe else " · 本机 /traffic")
    channel = Pipe(pipe, owners, stop) if pipe else _local_socket(endpoint.port, owners)
    with closing(channel):
        request = b"GET /traffic HTTP/1.1\r\nHost: localhost\r\nAccept: application/json\r\n"
        if not pipe and endpoint.secret:
            if not all(32 <= ord(c) < 127 for c in endpoint.secret):
                raise ValueError("Invalid controller configuration")
            request += b"Authorization: Bearer " + endpoint.secret.encode("ascii") + b"\r\n"
        channel.sendall(request + b"Connection: close\r\n\r\n")
        with http.client.HTTPResponse(channel) as response:
            response.begin()
            if response.status != 200:
                raise OSError("Local controller unavailable")
            while not stop.is_set():
                start = time.monotonic()
                yield _rates(response.readline(4097), source)
                # /traffic normally pushes one sample per second.
                stop.wait(max(0, 1 - (time.monotonic() - start)))


def _primary(active: list[str]) -> str | None:
    # UDP connect selects a local source address without sending any packets.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 443))
            local = s.getsockname()[0]
        for name, addresses in psutil.net_if_addrs().items():
            if name in active and any(a.address == local for a in addresses):
                return name
    except (OSError, psutil.Error):
        pass
    return next((n for n in active if not n.lower().startswith(("vethernet", "vmware", "virtualbox"))), None)


class InterfaceRates:
    def __init__(self):
        self.previous = None

    def sample(self) -> Traffic:
        stats = psutil.net_if_stats()
        counts = psutil.net_io_counters(pernic=True, nowrap=False)
        active = [n for n, s in stats.items() if s.isup and n in counts
                  and not n.lower().startswith(("loopback", "lo ", "回环")) and n != "lo"]
        tun = next((n for n in active if _TUN.match(n)), None)
        name = tun or _primary(active)
        if not name:
            self.previous = None
            return Traffic(source="未找到活动网卡")
        source = f"TUN · {name}" if tun else f"主网卡 · {name}（全部流量）"
        c = counts[name]
        previous, self.previous = self.previous, (name, time.monotonic(), c.bytes_recv, c.bytes_sent)
        if previous and previous[0] == name:
            dt = self.previous[1] - previous[1]
            down, up = c.bytes_recv - previous[2], c.bytes_sent - previous[3]
            if dt > 0 and down >= 0 and up >= 0:
                return Traffic(down / dt, up / dt, source)
        return Traffic(source=source)


def samples(stop: Event):
    """Keep one stream open while expanded. Retry discovery during fallback."""
    fallback = InterfaceRates()
    while not stop.is_set():
        try:
            names = {p.pid: p.info["name"] or "" for p in psutil.process_iter(["name"])}
            owners = {pid for pid, name in names.items() if _CORES.fullmatch(name)}
            if owners:
                client = "Mihomo" if any("mihomo" in names[pid].lower() for pid in owners) else "Clash"
                if "clash-verge.exe" in names.values():
                    client = "Clash Verge · " + client
                elif any("flclash" in n.lower() for n in names.values()):
                    client = "FlClash · " + client
                for endpoint in _endpoints():
                    if stop.is_set():
                        return
                    try:
                        yield from _stream(endpoint, owners, stop, client)
                    except _UNAVAILABLE:
                        continue
        except _UNAVAILABLE:
            pass
        for _ in range(20):
            if stop.is_set():
                return
            try:
                sample = fallback.sample()
            except _UNAVAILABLE:
                sample = Traffic(source="网卡统计暂不可用")
            yield sample
            stop.wait(1.5)
