"""이 장비의 사양 - 부하 시험이 '이 부하가 서버 전체에서 얼마만큼인가' 를 말하게 (Qt 없음).

2026-12-09 사용자: "우리 서버의 전체 사양을 체크해서 그것도 피드백 코드에 같이 포함해 주면 이
부하가 어느 정도의 부하인지도 감이 오게 할 수 있겠지?"

`우리 CPU 190%` 만으로는 크기를 모른다 - 논리 CPU 8개 장비면 절반 가까이, 80개 장비면 2% 남짓이다.
NFS 왕복도 마운트가 v3 인지 v4.1 인지, nconnect 가 몇인지, 링크가 1Gb 인지 25Gb 인지에 따라 같은
숫자의 뜻이 다르다. 그래서 시험 때 사양을 한 번 읽어 결과와 피드백 코드(`H…` · `F…`)에 함께 남긴다.

읽기만 한다 - 모두 누구나 읽을 수 있는 곳이다:
`/proc/cpuinfo` · `/proc/meminfo` · `/proc/sys/kernel/osrelease` · `/etc/os-release` ·
`/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq` · `/sys/class/dmi/id/sys_vendor` ·
`/proc/mounts` (계정이 올라탄 NFS 의 옵션) · `/sys/class/net/*/{operstate,speed}`.
리눅스가 아니면(개발 PC) 아는 것만 채운다. `root` 를 주면 그 아래에서 읽는다 (시험).
"""

from __future__ import annotations

import os
import platform
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Iterable, List, Optional

# CPU 이름에서 뺄 말 - 남는 것이 짧은 모델 이름이다 ("Xeon Gold 6248R", "EPYC 7763").
_CPU_NOISE = re.compile(
    r"\((?:R|TM|tm|r)\)|\bIntel\b|\bAMD\b|\bCPU\b|\bProcessor\b|@\s*[\d.]+\s*GHz|\b\d+-Core\b",
    re.IGNORECASE)
MODEL_CODE_MAX = 24


@dataclass
class ServerSpec:
    model: str = ""                  # CPU 이름 그대로 ("Intel(R) Xeon(R) Gold 6248R CPU @ 3.00GHz")
    sockets: Optional[int] = None
    cores: Optional[int] = None      # 물리 코어 (소켓 합)
    threads: Optional[int] = None    # 논리 CPU - top 의 100% 하나가 이것 하나
    ghz: Optional[float] = None      # 최고 클럭 (없으면 이름의 @ 값)
    memory_gb: Optional[float] = None
    swap_gb: Optional[float] = None
    os_name: str = ""                # "rhel8.1"
    kernel: str = ""                 # "4.18.0-147.el8.x86_64"
    virtual: Optional[bool] = None   # cpuinfo 의 hypervisor 깃발
    vendor: str = ""                 # "VMware, Inc." · "Dell Inc." …
    nfs_mounts: int = 0              # 켠 계정이 올라탄 NFS 마운트 수
    nfs_versions: List[str] = field(default_factory=list)
    nfs_protos: List[str] = field(default_factory=list)
    rsize_kb: Optional[int] = None   # 가장 작은 것
    nconnect: Optional[int] = None   # 가장 큰 것 (적지 않았으면 1)
    links: int = 0                   # 켜진 네트워크 장치 (lo 빼고)
    link_mbps: Optional[int] = None  # 그중 가장 빠른 것

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> Optional["ServerSpec"]:
        if not isinstance(data, dict):
            return None
        known = {item.name for item in fields(cls)}
        try:
            return cls(**{key: value for key, value in data.items() if key in known})
        except (TypeError, ValueError):
            return None


# ---------------------------------------------------------------------------
# 읽기
# ---------------------------------------------------------------------------

def _text(root: Path, relative: str) -> str:
    try:
        return (root / relative).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _read_cpu(spec: ServerSpec, root: Path) -> None:
    text = _text(root, "proc/cpuinfo")
    processors = 0
    sockets, pairs = set(), set()
    physical_id = core_id = None
    flags = ""
    mhz: List[float] = []
    for line in text.splitlines() + [""]:
        if ":" not in line:
            if physical_id is not None and core_id is not None:
                pairs.add((physical_id, core_id))
            physical_id = core_id = None
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if key == "processor":
            processors += 1
        elif key == "physical id":
            physical_id = value
            sockets.add(value)
        elif key == "core id":
            core_id = value
        elif key == "model name" and not spec.model:
            spec.model = value
        elif key == "flags" and not flags:
            flags = value
        elif key == "cpu MHz":
            try:
                mhz.append(float(value))
            except ValueError:
                pass
    spec.threads = processors or os.cpu_count()
    spec.sockets = len(sockets) or None
    spec.cores = len(pairs) or None
    if flags:
        spec.virtual = "hypervisor" in flags.split()
    if not spec.model:
        spec.model = platform.processor() or ""
    max_khz = _text(root, "sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq").strip()
    named = re.search(r"@\s*([\d.]+)\s*GHz", spec.model, re.IGNORECASE)
    if max_khz.isdigit() and int(max_khz) > 0:
        spec.ghz = round(int(max_khz) / 1_000_000, 1)
    elif named:
        try:
            spec.ghz = round(float(named.group(1)), 1)
        except ValueError:
            pass
    elif mhz:
        spec.ghz = round(max(mhz) / 1000, 1)


def _read_memory(spec: ServerSpec, root: Path) -> None:
    for line in _text(root, "proc/meminfo").splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[1].isdigit():
            continue
        gb = round(int(parts[1]) / 1048576, 1)
        if parts[0] == "MemTotal:":
            spec.memory_gb = gb
        elif parts[0] == "SwapTotal:":
            spec.swap_gb = gb


def _read_os(spec: ServerSpec, root: Path) -> None:
    values = {}
    for line in _text(root, "etc/os-release").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip().strip('"').strip("'")
    if values.get("ID"):
        spec.os_name = values["ID"] + values.get("VERSION_ID", "")
    else:
        release = _text(root, "etc/redhat-release")
        found = re.search(r"release\s+([\d.]+)", release)
        if found:
            spec.os_name = "rhel" + found.group(1)
        elif root == Path("/"):
            spec.os_name = (platform.system() + platform.release()).lower()
    spec.kernel = _text(root, "proc/sys/kernel/osrelease").strip()
    if not spec.kernel and root == Path("/"):
        spec.kernel = platform.release()
    spec.vendor = _text(root, "sys/class/dmi/id/sys_vendor").strip()


def _option(options: List[str], name: str) -> Optional[str]:
    for option in options:
        key, sep, value = option.partition("=")
        if sep and key == name:
            return value
    return None


def _comparable(path: str, root: Path) -> str:
    if root == Path("/"):
        from . import paths

        return paths._mount_comparable(Path(path))
    return path.replace("\\", "/").rstrip("/") or "/"


def _read_nfs(spec: ServerSpec, root: Path, account_paths: Iterable[str]) -> None:
    mounts = []
    for line in _text(root, "proc/mounts").splitlines():
        parts = line.split()
        if len(parts) >= 4:
            mounts.append((parts[1].replace("\\040", " "), parts[2], parts[3].split(",")))
    if not mounts:
        return
    chosen = {}
    for path in account_paths:
        target = _comparable(str(path), root)
        best = None
        for point, kind, options in mounts:
            if target == point or target.startswith(point.rstrip("/") + "/"):
                if best is None or len(point) >= len(best[0]):
                    best = (point, kind, options)
        if best is not None and best[1].startswith("nfs"):
            chosen[best[0]] = best
    versions, protos, rsizes, nconnects = set(), set(), [], []
    for _point, kind, options in chosen.values():
        version = _option(options, "vers") or _option(options, "nfsvers") or ("4" if kind == "nfs4" else "")
        if version:
            versions.add(version)
        proto = _option(options, "proto")
        if proto:
            protos.add(proto)
        rsize = _option(options, "rsize")
        if rsize and rsize.isdigit():
            rsizes.append(int(rsize) // 1024)
        nconnect = _option(options, "nconnect")
        nconnects.append(int(nconnect) if nconnect and nconnect.isdigit() else 1)
    spec.nfs_mounts = len(chosen)
    spec.nfs_versions = sorted(versions, key=lambda text: [int(part) if part.isdigit() else 0
                                                          for part in text.split(".")])
    spec.nfs_protos = sorted(protos)
    spec.rsize_kb = min(rsizes) if rsizes else None
    spec.nconnect = max(nconnects) if nconnects else None


def _read_links(spec: ServerSpec, root: Path) -> None:
    folder = root / "sys" / "class" / "net"
    try:
        names = sorted(entry.name for entry in os.scandir(folder))
    except OSError:
        return
    speeds = []
    for name in names:
        if name == "lo":
            continue
        if _text(root, f"sys/class/net/{name}/operstate").strip() != "up":
            continue
        spec.links += 1
        speed = _text(root, f"sys/class/net/{name}/speed").strip()
        if speed.lstrip("-").isdigit() and int(speed) > 0:
            speeds.append(int(speed))
    spec.link_mbps = max(speeds) if speeds else None


def read(account_paths: Iterable[str] = (), root: Path = Path("/")) -> ServerSpec:
    """지금 장비의 사양. 무엇 하나 못 읽어도 나머지는 채운다."""

    spec = ServerSpec()
    root = Path(root)
    for reader in (_read_cpu, _read_memory, _read_os, _read_links):
        try:
            reader(spec, root)
        except Exception:  # 사양 하나 못 읽었다고 시험을 막지 않는다
            pass
    try:
        _read_nfs(spec, root, list(account_paths))
    except Exception:
        pass
    return spec


# ---------------------------------------------------------------------------
# 피드백 코드 (`H…` · `F…`) - `loadtest.TestResult.code_lines` 둘째 줄
# ---------------------------------------------------------------------------

def model_code(model: str) -> str:
    """"Intel(R) Xeon(R) Gold 6248R CPU @ 3.00GHz" -> "Xeon_Gold_6248R" (칸을 가르는 - 는 _ 로)."""

    words = _CPU_NOISE.sub(" ", model or "").replace("-", " ").split()
    text = "_".join(re.sub(r"[^A-Za-z0-9.]", "", word) for word in words)
    text = re.sub(r"_+", "_", text).strip("_")
    return text[:MODEL_CODE_MAX] or "x"


def _n(value, digits: int = 0) -> str:
    if value is None:
        return "x"
    if digits == 0:
        return str(int(round(value)))
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return text or "0"


def _kernel_code(kernel: str) -> str:
    """"4.18.0-147.el8.x86_64" -> "4.18.0_147" (배포판 꼬리는 os 칸이 말한다)."""

    if not kernel:
        return "x"
    head, _, build = kernel.partition("-")
    build = build.split(".")[0]
    return re.sub(r"[^A-Za-z0-9._]", "", head + ("_" + build if build else "")) or "x"


def _gb(mbps: Optional[int]) -> str:
    if mbps is None:
        return "x"
    return _n(mbps / 1000, 1)


def code_fields(spec: ServerSpec) -> List[str]:
    virtual = "x" if spec.virtual is None else ("v" if spec.virtual else "m")
    hardware = "H" + "-".join([
        _n(spec.sockets), _n(spec.cores), _n(spec.threads), model_code(spec.model), _n(spec.ghz, 1),
        _n(spec.memory_gb), _n(spec.swap_gb), re.sub(r"[^A-Za-z0-9.]", "", spec.os_name) or "x",
        _kernel_code(spec.kernel), virtual])
    storage = "F" + "-".join([
        str(spec.nfs_mounts), "/".join(spec.nfs_versions) or "x", "/".join(spec.nfs_protos) or "x",
        _n(spec.rsize_kb), _n(spec.nconnect), _gb(spec.link_mbps), str(spec.links)])
    return [hardware, storage]


_H = re.compile(r"([\dx]+)-([\dx]+)-([\dx]+)-([A-Za-z0-9._]+)-([\dx.]+)-([\dx.]+)-([\dx.]+)-"
                r"([A-Za-z0-9.]+)-([A-Za-z0-9._]+)-([vmx])", re.IGNORECASE)
_F = re.compile(r"(\d+)-([\dx./]+)-([A-Za-z0-9/]+)-([\dx]+)-([\dx]+)-([\dx.]+)-(\d+)", re.IGNORECASE)


def _known(text: str, unit: str = "") -> str:
    return "모름" if text.lower() == "x" else f"{text}{unit}"


def threads_in(rest: str) -> Optional[int]:
    """`H…` 칸(맨 앞 H 뺀 것)에서 논리 CPU 수."""

    match = _H.fullmatch(rest)
    if match and match.group(3).isdigit():
        return int(match.group(3))
    return None


def decode_field(letter: str, rest: str) -> Optional[List[str]]:
    """`H…` / `F…` 를 말로. 꼴이 아니면 None."""

    if letter == "H":
        match = _H.fullmatch(rest)
        if not match:
            return None
        sockets, cores, threads, model, ghz, memory, swap, os_name, kernel, virtual = match.groups()
        kind = {"v": "가상 머신", "m": "실 장비"}.get(virtual.lower(), "가상인지 모름")
        kernel_text = kernel.replace("_", "-", 1) if kernel.lower() != "x" else "모름"
        return [f"H 서버: CPU {_known(model).replace('_', ' ')} · {_known(sockets, '소켓')} · "
                f"물리 {_known(cores, '코어')} · 논리 {_known(threads, '개')} · {_known(ghz, 'GHz')}",
                f"    메모리 {_known(memory, 'GB')} · 스왑 {_known(swap, 'GB')} · {_known(os_name)} · "
                f"커널 {kernel_text} · {kind}"]
    if letter == "F":
        match = _F.fullmatch(rest)
        if not match:
            return None
        mounts, versions, protos, rsize, nconnect, link, links = match.groups()
        return [f"F 저장 · 네트워크: 계정이 올라탄 NFS 마운트 {mounts}개 · vers {_known(versions)} · "
                f"{_known(protos)} · rsize {_known(rsize, 'K')} · nconnect {_known(nconnect)} · "
                f"가장 빠른 링크 {_known(link, 'Gb')} (켜진 장치 {links})"]
    return None


# ---------------------------------------------------------------------------
# 사람이 읽는 말 (터미널 · 창 툴팁)
# ---------------------------------------------------------------------------

def cpu_text(spec: ServerSpec) -> str:
    parts = []
    if spec.sockets:
        parts.append(f"{spec.sockets}소켓")
    if spec.cores:
        parts.append(f"물리 {spec.cores}코어")
    if spec.threads:
        parts.append(f"논리 {spec.threads}")
    return " · ".join(parts) or "모름"


def text(spec: ServerSpec) -> str:
    """터미널 한 줄."""

    parts = [f"CPU {model_code(spec.model).replace('_', ' ')} {cpu_text(spec)}"]
    if spec.ghz:
        parts.append(f"{_n(spec.ghz, 1)}GHz")
    if spec.memory_gb is not None:
        parts.append(f"메모리 {_n(spec.memory_gb)}GB")
    if spec.os_name:
        parts.append(spec.os_name)
    if spec.virtual is not None:
        parts.append("가상 머신" if spec.virtual else "실 장비")
    if spec.nfs_mounts:
        nfs = f"NFS {spec.nfs_mounts}마운트 v{'/'.join(spec.nfs_versions) or '?'}"
        if spec.nconnect:
            nfs += f" nconnect {spec.nconnect}"
        parts.append(nfs)
    if spec.link_mbps:
        parts.append(f"링크 {_gb(spec.link_mbps)}Gb")
    return " · ".join(parts)


def machine_share(ours_percent: Optional[float], threads: Optional[int]) -> Optional[float]:
    """top 기준 우리 CPU(코어 하나 = 100%)가 서버 전체(논리 CPU 모두)의 몇 % 인가."""

    if ours_percent is None or not threads:
        return None
    return ours_percent / threads
