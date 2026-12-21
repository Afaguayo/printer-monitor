"""Collect printer status over SNMP (Host Resources + Printer MIB), with a TCP fallback."""
import socket
import time
from dataclasses import dataclass, field

import snmp

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
HR_DEVICE_STATUS = "1.3.6.1.2.1.25.3.2.1.5"
HR_PRINTER_STATUS = "1.3.6.1.2.1.25.3.5.1.1"
HR_ERROR_STATE = "1.3.6.1.2.1.25.3.5.1.2"
SUPPLY_DESCR = "1.3.6.1.2.1.43.11.1.1.6.1"
SUPPLY_MAX = "1.3.6.1.2.1.43.11.1.1.8.1"
SUPPLY_LEVEL = "1.3.6.1.2.1.43.11.1.1.9.1"
CONSOLE_TEXT = "1.3.6.1.2.1.43.16.5.1.2.1.1"

PRINTER_STATUS = {1: "Other", 2: "Unknown", 3: "Idle", 4: "Printing", 5: "Warming up"}
DEVICE_STATUS = {1: "unknown", 2: "running", 3: "warning", 4: "testing", 5: "down"}

# hrPrinterDetectedErrorState bits (RFC 3805), most significant bit first.
ERROR_BITS = [
    ("Low paper", "warn"), ("No paper", "error"), ("Low toner", "warn"), ("No toner", "error"),
    ("Door open", "error"), ("Paper jam", "error"), ("Offline", "error"), ("Service requested", "warn"),
    ("Input tray missing", "error"), ("Output tray missing", "error"),
    ("Supply missing", "error"), ("Output nearly full", "warn"), ("Output full", "error"),
    ("Input tray empty", "warn"), ("Maintenance overdue", "warn"),
]

SEVERITY = {"ok": 0, "info": 1, "warn": 2, "error": 3, "offline": 4}


@dataclass
class Status:
    name: str
    ip: str
    state: str = "offline"            # ok | info | warn | error | offline
    headline: str = "Waiting…"
    model: str = ""
    errors: list = field(default_factory=list)
    supplies: list = field(default_factory=list)   # [(description, percent or None)]
    display: str = ""
    uptime: str = ""
    latency_ms: int = 0
    updated: float = 0.0


def _text(v):
    if isinstance(v, bytes):
        return v.replace(b"\x00", b"").decode("utf-8", "replace").strip()
    return "" if v is None else str(v)


def _uptime(ticks):
    if not isinstance(ticks, int):
        return ""
    s = ticks // 100
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    return f"{d}d {h}h {s // 60}m" if d else f"{h}h {s // 60}m"


def _tcp_alive(ip, port=9100, timeout=1.0):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def _worse(a, b):
    return a if SEVERITY[a] >= SEVERITY[b] else b


class Poller:
    def __init__(self, community="public", low_supply_pct=10):
        self.community = community
        self.low_supply_pct = low_supply_pct
        self._cache = {}   # ip -> static info (model, hr index, supply names)

    def _discover(self, ip):
        kw = {"community": self.community}
        info = {"model": _text(snmp.get(ip, [SYS_DESCR], **kw).get(SYS_DESCR))}
        found = snmp.walk(ip, HR_PRINTER_STATUS, limit=1, **kw)
        info["idx"] = found[0][0].rsplit(".", 1)[1] if found else "1"
        info["supplies"] = [(oid.rsplit(".", 1)[1], _text(v))
                            for oid, v in snmp.walk(ip, SUPPLY_DESCR, limit=16, **kw)]
        return info

    def poll(self, printer):
        st = Status(printer["name"], printer["ip"])
        ip, t0 = st.ip, time.perf_counter()
        try:
            info = self._cache.get(ip) or self._discover(ip)
            self._cache[ip] = info
            idx = info["idx"]
            oids = [SYS_UPTIME, f"{HR_DEVICE_STATUS}.{idx}", f"{HR_PRINTER_STATUS}.{idx}",
                    f"{HR_ERROR_STATE}.{idx}", CONSOLE_TEXT]
            for i, _ in info["supplies"]:
                oids += [f"{SUPPLY_LEVEL}.{i}", f"{SUPPLY_MAX}.{i}"]
            vals = snmp.get(ip, oids, community=self.community)
        except (TimeoutError, OSError, snmp.SnmpError, ValueError, IndexError):
            self._cache.pop(ip, None)
            st.latency_ms = int((time.perf_counter() - t0) * 1000)
            st.updated = time.time()
            if _tcp_alive(ip):
                st.state, st.headline = "info", "Online (no SNMP data)"
            else:
                st.state, st.headline = "offline", "Unreachable"
            return st

        st.latency_ms = int((time.perf_counter() - t0) * 1000)
        st.updated = time.time()
        st.model = info["model"]
        st.uptime = _uptime(vals.get(SYS_UPTIME))
        st.display = _text(vals.get(CONSOLE_TEXT))

        pstat = vals.get(f"{HR_PRINTER_STATUS}.{idx}")
        dstat = vals.get(f"{HR_DEVICE_STATUS}.{idx}")
        st.headline = PRINTER_STATUS.get(pstat, "Online")
        state = {3: "warn", 5: "error"}.get(dstat, "ok")

        bits = vals.get(f"{HR_ERROR_STATE}.{idx}")
        if isinstance(bits, bytes):
            mask = int.from_bytes(bits, "big") << (8 * (2 - len(bits))) if len(bits) <= 2 else 0
            for n, (label, sev) in enumerate(ERROR_BITS):
                if mask & (1 << (15 - n)):
                    st.errors.append(label)
                    state = _worse(sev, state)

        for i, desc in info["supplies"]:
            level, cap = vals.get(f"{SUPPLY_LEVEL}.{i}"), vals.get(f"{SUPPLY_MAX}.{i}")
            pct = None
            if isinstance(level, int) and isinstance(cap, int) and cap > 0 and level >= 0:
                pct = max(0, min(100, round(level * 100 / cap)))
            elif level == -3:
                pct = -3   # "some remaining", exact level unknown
            st.supplies.append((desc or f"Supply {i}", pct))
            if pct is not None and 0 <= pct < self.low_supply_pct:
                st.errors.append(f"Low: {desc or 'supply ' + i} ({pct}%)")
                state = _worse("warn", state)

        if dstat == 5 and not st.errors:
            st.errors.append("Device reports DOWN")
        st.state = state
        return st
