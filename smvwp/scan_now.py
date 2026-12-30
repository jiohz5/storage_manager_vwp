"""지금 도는 상세 스캔 - 몇으로, 어디를, 우리가 얼마나 쓰나 (Qt 없음).

## 왜

진행 보기는 계정 하나의 체크포인트 목록뿐이었다. 사람이 묻는 것은 "지금 무슨 스캔이
**몇으로** 돌고 있고 **어디를** 재고 있나" 와 "그래서 우리가 서버에 얼마나 더 얹었나" 인데
(2026-12-08 실기), 병렬로 돌면 '지금 이 경로' 는 아예 안 남겼다 (`set_current_target` 은
작업자 하나일 때만 - 여럿이면 마지막 하나만 남아 뜻을 잃고, 체크포인트마다 NFS 위 DB 에
commit 하는 값이 든다).

## 어떻게

스캔하는 프로세스마다 메모리에 '지금 맡은 곳' 판(`Board`)을 두고, 그 프로세스의 작은 스레드가
몇 초에 한 번 `<데이터>/view/now/<장비>-<pid>.json` 으로 내려 적는다. 작업자는 메모리 dict 만
고친다 - 체크포인트마다 파일을 쓰지 않는다. DB 는 건드리지 않는다.

- 부모(`role=run`) 파일: 어떤 스캔인가(밤·낮·창·터미널), 시작, 장비, 세기(동시 볼륨 · 지금 허용 ·
  계정 안 동시), 그리고 **몇 초마다 잰 우리 몫**(`LiveMeter` - 우리 프로세스 그룹의 CPU,
  서버 전체 CPU, NFS ops/s)과 마지막 서버 표본 요약.
- 볼륨 묶음 자식(`role=group`) 파일: 그 프로세스의 작업자들이 지금 재는 계정·폴더.
- 둘 다: 그 프로세스가 재는 계정마다 **여기까지 읽은 파일과 읽은 시간** (`detail_scan.reading`, 2026-12-31) - 끝 줄은 계정을
  끝내야 생기므로, 도는 동안의 '분당 몇 개' 는 여기서만 안다 (`night_story`).

창(진행 보기 · 상세 스캔 머리 · 서버 부하)은 `read` 로 이 파일들만 읽는다. 오래된 파일
(`STALE_SECONDS` 넘게 안 고쳐진 것 - 죽은 프로세스)은 버린다. 스캔이 끝나면 자기 파일을
지운다 (데이터 폴더의 우리 파일이다 - 사용자 파일이 아니다).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

from . import atomic

logger = logging.getLogger(__name__)

FORMAT = 1
# 바뀐 것을 내려 적는 간격 - 작업자가 폴더를 옮기면 이만큼 뒤에 보인다.
FLUSH_SECONDS = 5.0
# 바뀐 것이 없어도 이만큼마다 다시 적는다 (살아 있다는 표시).
HEARTBEAT_SECONDS = 30.0
# 이보다 오래 안 고쳐진 파일은 죽은 프로세스의 것으로 보고 버린다.
STALE_SECONDS = 120.0

# 파일 하나를 못 읽었을 때 다시 볼 때까지 (초) - 갈아 끼우는 순간은 1/1000 초쯤이다.
READ_WAITS = (0.02, 0.05, 0.1)

ROLE_RUN = "run"
ROLE_GROUP = "group"


def now_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "view" / "now"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _host() -> str:
    import socket

    return socket.gethostname()


# ---------------------------------------------------------------------------
# 우리 몫을 몇 초마다 - 우리 프로세스 그룹의 CPU, 서버 전체 CPU, NFS ops/s
# ---------------------------------------------------------------------------

class LiveMeter:
    """두 번 읽은 사이의 차이로 낸다 (`servermon.ServerMonitor` 와 같은 꼴, 훨씬 가볍게).

    프로세스는 **우리 그룹 것만** 읽는다 (`procstat.our_pids` - `du` 자식·볼륨 프로세스까지).
    서버 표본(2분)처럼 모든 프로세스를 읽지 않는다 - 몇 초마다 하므로."""

    def __init__(self):
        self._before = None

    def sample(self) -> Optional[dict]:
        from . import nfsstat, procstat

        if not procstat.available():
            return None
        moment = time.monotonic()
        system = procstat.read_system_counters()
        pids = procstat.our_pids()
        # 모든 프로세스 - top 에서 우리가 몇 위인지, 쓰이는 CPU 중 몇 %인지 내려면 남의 것도
        # 알아야 한다. `our_pids` 가 이미 /proc 를 한 바퀴 돌므로 그 곱절 남짓이다 (2026-12-08
        # "top 기준 상위라던지, 다른 프로세스 중에 얼마나 지분인지").
        procs = procstat.snapshot()
        mounts = nfsstat.read_mountstats() if nfsstat.available() else {}
        before, self._before = self._before, (moment, system, procs, mounts)
        if before is None:
            return None
        seconds = moment - before[0]
        if seconds <= 0:
            return None
        usage = procstat.cpu_usage(before[1], system)
        loads = procstat.diff(before[2], procs, seconds, our_pids=pids)
        ranking = rank_loads(loads)
        deltas = nfsstat.delta(before[3], mounts, seconds) if mounts else {}
        return summarize_live(
            cpu_count=system.cpu_count, busy=usage.busy_percent, iowait=usage.iowait_percent,
            ours=ranking["ours"], processes=len(pids),
            nfs_ops=sum(item.ops_per_second for item in deltas.values()) if mounts else None,
            seconds=seconds, ranking=ranking)


# 상위 목록에 싣는 남의 프로세스 수 (우리 묶음 하나는 따로 늘 싣는다).
TOP_SHOWN = 5


def rank_loads(loads, limit: int = TOP_SHOWN) -> dict:
    """우리 스캔 묶음을 작업 하나로 쳤을 때 top 에서 몇 위인가, 쓰이는 CPU 중 몇 %인가.

    top 은 프로세스마다 한 줄이지만 우리 스캔은 du 자식 · 볼륨 프로세스로 나뉘어 하나하나는
    작아 보인다 - 묶어서 본다. `used` 는 모든 프로세스 CPU 의 합(top 기준, 코어 하나 = 100),
    `share` 는 그 가운데 우리 몫 (아무도 안 쓰면 None). `top` 은 큰 것부터 남의 것 `limit` 개와
    우리 묶음 `{name, user, cpu, ours, count}`."""

    from . import procstat

    ours = [item for item in loads if item.is_ours]
    others = sorted((item for item in loads if not item.is_ours),
                    key=lambda item: (-item.cpu_percent, item.pid))
    ours_cpu = sum(item.cpu_percent for item in ours)
    used = ours_cpu + sum(item.cpu_percent for item in others)
    biggest = max(ours, key=lambda item: item.cpu_percent, default=None)
    entries = [
        {"name": item.comm, "user": procstat.user_name(item.uid), "cpu": round(item.cpu_percent, 1),
         "ours": False, "count": 1}
        for item in others[:limit] if item.cpu_percent > 0
    ]
    if ours:
        main = min(ours, key=lambda item: item.pid)   # 맨 처음 뜬 것 - 스캔 프로세스 자신
        entries.append({"name": main.comm, "user": procstat.user_name(main.uid),
                        "cpu": round(ours_cpu, 1), "ours": True, "count": len(ours),
                        "biggest": round(biggest.cpu_percent, 1) if biggest else 0.0})
    entries.sort(key=lambda entry: (-entry["cpu"], not entry["ours"]))
    return {
        "ours": ours_cpu,
        "rank": 1 + sum(1 for item in others if item.cpu_percent > ours_cpu),
        "share": (ours_cpu / used * 100.0) if used > 0 else None,
        "used": used,
        "top": entries,
    }


def summarize_live(cpu_count, busy, iowait, ours, processes, nfs_ops, seconds,
                   ranking: Optional[dict] = None) -> dict:
    """파일에 적는 몇 초 구간 한 벌. `ours` 는 top 기준(코어 하나 = 100).

    `ranking` (`rank_loads`) 이 있으면 top 순위 · 쓰이는 CPU 중 우리 몫 · 상위 목록도 싣는다."""

    others = None
    if busy is not None:
        share = (ours / cpu_count) if (ours is not None and cpu_count) else 0.0
        others = max(0.0, busy - share)
    body = {
        "at": _utc_now().isoformat(), "seconds": round(float(seconds), 1),
        "cpu_count": int(cpu_count or 0),
        "busy": None if busy is None else round(float(busy), 1),
        "iowait": None if iowait is None else round(float(iowait), 1),
        "ours": None if ours is None else round(float(ours), 1),
        "others": None if others is None else round(others, 1),
        "processes": int(processes or 0),
        "nfs_ops": None if nfs_ops is None else round(float(nfs_ops), 1),
    }
    if ranking:
        share = ranking.get("share")
        body.update({
            "rank": int(ranking.get("rank") or 0) or None,
            "share": None if share is None else round(float(share), 1),
            "used": round(float(ranking.get("used") or 0.0), 1),
            "top": list(ranking.get("top") or []),
        })
    return body


def summarize_sample(sample, verdict=None) -> dict:
    """서버 표본(`servermon.ServerSample`, 2분)의 요약 - 마운트별 NFS 와 판정까지."""

    mounts = sorted(getattr(sample, "mounts", None) or [], key=lambda m: -m.ops_per_second)
    rtts = [m.avg_rtt_ms for m in mounts if m.avg_rtt_ms is not None]
    return {
        "at": getattr(sample, "sampled_at", None),
        "cpu_count": getattr(sample, "cpu_count", 0) or 0,
        "busy": getattr(sample, "cpu_busy_percent", None),
        "ours": getattr(sample, "scan_cpu_percent", None),
        "others": getattr(sample, "others_cpu_percent", None),
        "load_1m": getattr(sample, "load_avg_1m", None),
        "blocked_ours": getattr(sample, "blocked_ours", 0),
        "blocked_others": getattr(sample, "blocked_others", 0),
        "nfs_ops": sum(m.ops_per_second for m in mounts) if mounts else None,
        "rtt_max": max(rtts) if rtts else None,
        "mounts": [[m.mount_point, round(m.ops_per_second, 1)] for m in mounts[:3]],
        "verdict": getattr(verdict, "level", None),
        "verdict_text": getattr(verdict, "text", None),
    }


# ---------------------------------------------------------------------------
# 쓰는 쪽 - 프로세스마다 하나
# ---------------------------------------------------------------------------

class Board:
    """이 프로세스의 '지금 맡은 곳' 판. 작업자는 `working`/`idle` 로 메모리만 고친다."""

    def __init__(self):
        self._lock = threading.Lock()
        self._data_dir: Optional[Path] = None
        self._doc: Dict[str, object] = {}
        self._working: Dict[int, dict] = {}
        self._dirty = False
        self._written_at = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._meter: Optional[LiveMeter] = None
        self._reading: Optional[Callable[[], Dict[str, dict]]] = None

    # -- 시작·끝 --
    def begin(self, data_dir: Path, run_id: str, role: str = ROLE_RUN, live: bool = False,
              reading: Optional[Callable[[], Dict[str, dict]]] = None, **info) -> None:
        """이 프로세스가 스캔을 맡았다 - 판을 열고 내려 적는 스레드를 띄운다. `reading` 은 계정마다 여기까지 읽은 것
        (`detail_scan.reading`) - 적을 때마다 부른다. 그것 때문에 더 자주 적지는 않는다."""

        self.end()
        with self._lock:
            self._data_dir = Path(data_dir)
            self._doc = {"format": FORMAT, "run_id": run_id, "role": role, "pid": os.getpid(),
                         "host": _host(), "begun_at": _utc_now().isoformat(), "info": dict(info)}
            self._working = {}
            self._dirty = True
            self._meter = LiveMeter() if live else None
            self._reading = reading
            self._stop = threading.Event()
        if role == ROLE_RUN:
            sweep(data_dir, keep_run=run_id)
        self.flush()
        thread = threading.Thread(target=self._loop, name="smvwp-now", daemon=True)
        self._thread = thread
        thread.start()

    def end(self) -> None:
        """끝났다 - 스레드를 세우고 자기 파일을 지운다."""

        thread, self._thread = self._thread, None
        self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=FLUSH_SECONDS * 2)
        with self._lock:
            path = self._path()
            self._data_dir = None
            self._working = {}
            self._meter = self._reading = None
        if path is not None:
            try:
                path.unlink()
            except OSError:
                pass

    @property
    def active(self) -> bool:
        return self._data_dir is not None

    @property
    def role(self) -> str:
        with self._lock:
            return str(self._doc.get("role") or "") if self._data_dir is not None else ""

    def info(self, key: str, default=None):
        with self._lock:
            if self._data_dir is None:
                return default
            return (self._doc.get("info") or {}).get(key, default)

    # -- 고치기 (메모리만) --
    def update(self, **info) -> None:
        with self._lock:
            self._doc.setdefault("info", {}).update(info)
            self._dirty = True

    def working(self, account_id: str, account: str, path: str) -> None:
        """이 스레드가 이 폴더를 재기 시작했다."""

        with self._lock:
            self._working[threading.get_ident()] = {
                "account_id": account_id, "account": account, "path": path,
                "since": _utc_now().isoformat()}
            self._dirty = True

    def idle(self) -> None:
        with self._lock:
            if self._working.pop(threading.get_ident(), None) is not None:
                self._dirty = True

    def server_sample(self, sample, verdict=None) -> None:
        """서버 표본(2분)이 났다 - 요약을 싣는다. 실패해도 스캔은 계속."""

        try:
            summary = summarize_sample(sample, verdict)
        except Exception:  # pragma: no cover - 방어적 처리
            logger.debug("서버 표본 요약을 못 만들었습니다", exc_info=True)
            return
        with self._lock:
            self._doc["sample"] = summary
            self._dirty = True

    # -- 내려 적기 --
    def _path(self) -> Optional[Path]:
        if self._data_dir is None:
            return None
        return now_dir(self._data_dir) / f"{self._doc.get('host')}-{self._doc.get('pid')}.json"

    def flush(self, force: bool = True) -> None:
        """판을 파일로. 바뀐 것이 없고 심장 박동 때도 아니면 넘어간다."""

        meter = self._meter
        live = None
        if meter is not None:
            try:
                live = meter.sample()
            except Exception:  # 재는 쪽 때문에 스캔이 멈추면 안 된다
                logger.debug("지금 부하를 재지 못했습니다", exc_info=True)
        with self._lock:
            path = self._path()
            if path is None:
                return
            if live is not None:
                self._doc["live"] = live
                self._dirty = True
            due = time.monotonic() - self._written_at >= HEARTBEAT_SECONDS
            if not (force or self._dirty or due):
                return
            doc = dict(self._doc)
            doc["working"] = list(self._working.values())
            doc["reading"] = self._read_so_far()
            doc["written_at"] = _utc_now().isoformat()
            self._dirty = False
            self._written_at = time.monotonic()
        try:
            atomic.write_json(path, doc)
        except OSError:
            logger.debug("지금 상태를 적지 못했습니다: %s", path, exc_info=True)
            with self._lock:
                self._dirty = True   # 다음 번에 다시 - 심장 박동(30초)까지 옛 판을 보이지 않는다

    def _read_so_far(self) -> Dict[str, dict]:
        if self._reading is None:
            return {}
        try:
            return self._reading()
        except Exception:  # 세는 쪽 때문에 스캔이 멈추면 안 된다
            logger.debug("여기까지 읽은 것을 세지 못했습니다", exc_info=True)
            return {}

    def _loop(self) -> None:
        stop = self._stop
        while not stop.wait(FLUSH_SECONDS):
            self.flush(force=False)


# 프로세스마다 하나 - spawn 자식은 새로 만든다.
BOARD = Board()


def sweep(data_dir: Path, keep_run: str = "") -> int:
    """다른 실행이 남긴 파일(죽은 프로세스)을 지운다. 지운 수."""

    removed = 0
    folder = now_dir(data_dir)
    try:
        names = os.listdir(str(folder))
    except OSError:
        return 0
    for name in names:
        if not name.endswith(".json"):
            continue
        path = folder / name
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            body = {}
        if keep_run and body.get("run_id") == keep_run:
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


# ---------------------------------------------------------------------------
# 읽는 쪽 - 창
# ---------------------------------------------------------------------------

@dataclass
class Working:
    account: str
    account_id: str
    path: str
    since: Optional[str] = None
    pid: int = 0
    group: str = ""

    def seconds(self, now: Optional[datetime] = None) -> Optional[float]:
        moment = _parse(self.since)
        if moment is None:
            return None
        return max(0.0, ((now or _utc_now()) - moment).total_seconds())


@dataclass
class Now:
    """지금 도는 스캔 한 벌 - 부모 파일이 없으면 `info` 는 비어 있다."""

    run_id: str = ""
    host: str = ""
    pid: int = 0
    info: dict = field(default_factory=dict)
    live: Optional[dict] = None
    sample: Optional[dict] = None
    working: List[Working] = field(default_factory=list)
    written_at: Optional[str] = None
    processes: int = 0   # 파일을 남긴 프로세스 수 (부모 + 볼륨 묶음)
    # 재는 중인 계정 -> 여기까지 `{files, items, kept, measured, walk, held}` (`detail_scan.reading`)
    reading: Dict[str, dict] = field(default_factory=dict)

    @property
    def triggered_by(self) -> str:
        return str(self.info.get("triggered_by") or "")

    @property
    def daytime(self) -> bool:
        return bool(self.info.get("daytime"))


def _parse(text) -> Optional[datetime]:
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _read_body(path: Path) -> Optional[dict]:
    """파일 하나의 내용. 없어졌거나 끝내 못 읽으면 None.

    쓰는 쪽이 갈아 끼우는 순간에 열면 한 번 실패한다 (윈도우는 '권한 없음', 다른 장비가 쓰는 NFS 는 'Stale file
    handle'). 그 한 번을 '도는 스캔 없음' 으로 답하면 창의 '도는 중' 이 깜박인다 - 조금 뒤 다시 읽는다 (2026-12-30)."""

    for wait in READ_WAITS + (None,):
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
            return body if isinstance(body, dict) else None
        except FileNotFoundError:
            return None
        except ValueError:
            return None          # 통째로 갈아 끼우므로 반쯤 쓴 것은 없다 - 깨진 파일이다
        except OSError:
            if wait is None:
                return None
            time.sleep(wait)
    return None


def read(data_dir: Path, now: Optional[datetime] = None) -> Optional[Now]:
    """지금 도는 스캔. 아무것도 안 돌면(또는 파일이 다 낡았으면) None."""

    now = now or _utc_now()
    folder = now_dir(data_dir)
    try:
        names = sorted(os.listdir(str(folder)))
    except OSError:
        return None
    bodies = []
    for name in names:
        if not name.endswith(".json"):
            continue
        body = _read_body(folder / name)
        if body is None:
            continue
        written = _parse(body.get("written_at"))
        if written is None or (now - written).total_seconds() > STALE_SECONDS:
            continue
        bodies.append(body)
    if not bodies:
        return None
    parents = [body for body in bodies if body.get("role") == ROLE_RUN]
    parent = max(parents, key=lambda body: str(body.get("begun_at") or "")) if parents else None
    run_id = parent.get("run_id") if parent else bodies[0].get("run_id")
    mine = [body for body in bodies if body.get("run_id") == run_id]
    result = Now(run_id=str(run_id or ""), processes=len(mine))
    if parent is not None:
        result.host = str(parent.get("host") or "")
        result.pid = int(parent.get("pid") or 0)
        result.info = dict(parent.get("info") or {})
        result.live = parent.get("live")
        result.sample = parent.get("sample")
        result.written_at = parent.get("written_at")
    for body in mine:
        result.reading.update(body.get("reading") or {})
        group = str((body.get("info") or {}).get("group") or "")
        for item in body.get("working") or ():
            result.working.append(Working(
                account=str(item.get("account") or ""), account_id=str(item.get("account_id") or ""),
                path=str(item.get("path") or ""), since=item.get("since"),
                pid=int(body.get("pid") or 0), group=group))
    result.working.sort(key=lambda item: (item.account, item.path))
    return result
