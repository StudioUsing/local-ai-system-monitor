"""GPU stats without nvidia-smi (AMD, Intel): Windows' own GPU counters plus LibreHardwareMonitor.

Usage and memory come from the performance counters Task Manager uses (no admin needed). Temperature
and power come from LibreHardwareMonitor's local feed when the admin helper runs it.
"""
import ctypes
import json
import re
import time
import urllib.request
import winreg

FMT = 0x200 | 0x8000  # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
PDH_MORE_DATA = 0x800007D2
MICROSOFT = 0x1414    # vendor id of the software "Basic Render Driver"
NVIDIA = 0x10DE
SMALL_VRAM = 2 * 2**30  # chips with built-in graphics set aside this much or less, and borrow normal RAM
LHM_URL = "http://127.0.0.1:8085/data.json"


class _Value(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]


class _Item(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _Value)]


class WildcardCounters:
    """Counters read for every instance at once; programs starting or stopping are picked up by themselves."""

    def __init__(self, paths):
        self.pdh = ctypes.WinDLL("pdh")
        self.query = ctypes.c_void_p()
        self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query))
        self.handles = {}
        for key, path in paths.items():
            h = ctypes.c_void_p()
            if self.pdh.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(h)) == 0:
                self.handles[key] = h
        self.pdh.PdhCollectQueryData(self.query)

    def read(self):
        """{key: [(instance name, value), ...]}"""
        self.pdh.PdhCollectQueryData(self.query)
        return {key: self._array(h) for key, h in self.handles.items()}

    def _array(self, handle):
        size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
        buf = None
        for _ in range(3):  # the list can grow between asking for its size and reading it
            rc = self.pdh.PdhGetFormattedCounterArrayW(handle, FMT, ctypes.byref(size), ctypes.byref(count), buf)
            if rc & 0xFFFFFFFF != PDH_MORE_DATA:
                break
            buf = ctypes.create_string_buffer(size.value)
        if rc != 0 or buf is None:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_Item))
        return [(items[i].szName, items[i].FmtValue.doubleValue) for i in range(count.value)
                if items[i].FmtValue.CStatus in (0, 1)]


def luid_of(instance):
    m = re.search(r"luid_0x([0-9a-f]+)_0x([0-9a-f]+)", instance, re.I)
    return (int(m.group(1), 16) << 32) | int(m.group(2), 16) if m else None


def adapters():
    """{luid: {name, vendor, dedicated, shared}} as Windows lists them."""
    found = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\DirectX") as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        def get(name):
                            return winreg.QueryValueEx(k, name)[0]
                        found[get("AdapterLuid")] = {
                            "name": get("Description"), "vendor": get("VendorId"),
                            "dedicated": get("DedicatedVideoMemory"), "shared": get("SharedSystemMemory")}
                except OSError:
                    continue
    except OSError:
        pass
    return found


def short_name(name):
    name = re.sub(r"\((R|TM)\)", "", name, flags=re.I)
    return re.sub(r"\s+", " ", re.sub(r"^(AMD|Intel)\s+", "", name.strip())).strip() or "GPU"


def lhm_sensors(name):
    """Temperature and power of the named GPU, and the processor's temperature, from LibreHardwareMonitor."""
    with urllib.request.urlopen(LHM_URL, timeout=1) as r:
        tree = json.loads(r.read())
    gpus, cpu = {}, []

    def number(node):
        m = re.match(r"\s*(-?[\d.,]+)", str(node.get("Value", "")))
        try:
            return float(m.group(1).replace(",", ".")) if m else None
        except ValueError:
            return None

    def walk(node, owner):
        owner = node.get("Text", "") if node.get("HardwareId") else owner
        sid, value = node.get("SensorId") or "", number(node)
        if value is not None and value > 0:
            if sid.startswith("/gpu-"):
                gpus.setdefault(owner, []).append((sid, node.get("Text", ""), value))
            elif re.match(r"/(amd|intel)cpu/\d+/temperature/", sid):
                cpu.append((node.get("Text", ""), value))
        for child in node.get("Children", []):
            walk(child, owner)

    walk(tree, "")

    def pick(sensors, kind, order):
        options = [(t, v) for sid, t, v in sensors if f"/{kind}/" in sid]
        for pattern in order:
            for text, v in options:
                if re.search(pattern, text, re.I):
                    return v
        return None

    sensors = gpus.get(name) or (next(iter(gpus.values())) if len(gpus) == 1 else [])
    cpu_temp = next((v for p in (r"tctl", r"package") for t, v in cpu if re.search(p, t, re.I)), None)
    return {"temp": pick(sensors, "temperature", (r"core", r"soc", r"hot ?spot")),
            "watts": pick(sensors, "power", (r"package|total|board", r"power", r"core")),
            "chip_temp": cpu_temp}


class AnyGpu:
    """read() -> dict(name, util %, used, total, temp, chip_temp, watts), or None if Windows lists no GPU."""

    def __init__(self):
        self.counters = WildcardCounters({
            "engine": r"\GPU Engine(*)\Utilization Percentage",
            "dedicated": r"\GPU Adapter Memory(*)\Dedicated Usage",
            "shared": r"\GPU Adapter Memory(*)\Shared Usage"})
        self.sensors, self.next_sensors = {}, 0.0

    def read(self):
        raw = self.counters.read()
        used = {key: {} for key in ("dedicated", "shared")}
        for key in used:
            for inst, v in raw.get(key, []):
                luid = luid_of(inst)
                used[key][luid] = used[key].get(luid, 0) + v
        # The driver may have restarted (new luid), so look the adapter up each time; it's a cheap registry read.
        cards = {luid: a for luid, a in adapters().items()
                 if a["vendor"] != MICROSOFT and luid in used["dedicated"]}
        if not cards:
            return None
        luid = max(cards, key=lambda x: cards[x]["dedicated"])
        card = cards[luid]
        # Like Task Manager: add up the programs on each engine, then show the busiest engine.
        engines = {}
        for inst, v in raw.get("engine", []):
            if luid_of(inst) == luid:
                eng = re.sub(r"^pid_\d+_", "", inst)
                engines[eng] = engines.get(eng, 0) + v
        built_in = card["dedicated"] <= SMALL_VRAM
        now = time.monotonic()
        if now >= self.next_sensors:
            try:
                self.sensors, self.next_sensors = lhm_sensors(card["name"]), now + 2
            except (OSError, ValueError):
                self.sensors, self.next_sensors = {}, now + 10
        mem, total = used["dedicated"].get(luid, 0), card["dedicated"]
        if built_in:  # built-in graphics use normal RAM too once their own share is full
            mem, total = mem + used["shared"].get(luid, 0), total + card["shared"]
        return {"name": short_name(card["name"]), "util": min(100.0, max(engines.values(), default=0.0)),
                "used": mem, "total": total, "built_in": built_in, "vendor": card["vendor"],
                "watts": self.sensors.get("watts"),
                "temp": self.sensors.get("temp"),
                "chip_temp": self.sensors.get("chip_temp") if built_in else None}
