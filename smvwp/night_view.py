"""지난밤 · 최근 이레 · 지금 도는 스캔의 이야기를 파일 한 장으로 (Qt 없음) - 스캔 DB 를 열 수 없는 창이 읽는다.

창은 이 이야기들을 스캔 DB 에서 읽는다 (`night_story`). 그런데 SQLite 는 읽기만 해도 저널을 만들어, 자료 폴더에 쓸 수
없는 사람의 창(보기 전용)은 DB 를 열지 못한다 - 그 창의 '최근 7일' 이 비지 않게 수집(15분)과 스캔이 `view/nights.json`
을 써 둔다. 예전 '최근 7밤' 은 상태 파일(`view/scan.json`)에 들어 있었다. 이야기는 계정마다 한 줄이라 훨씬 커서, 모든
창이 몇 초마다 읽는 그 파일에는 넣지 않고 따로 둔다 - DB 를 못 연 창만 읽는다."""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from . import atomic, night_story, read_speed, scan_lock

logger = logging.getLogger(__name__)

FORMAT = 1
_TIMES = {"started", "ended", "now"}


def view_path(data_dir: Path) -> Path:
    return Path(data_dir) / "view" / "nights.json"


# -- 담고 풀기 ------------------------------------------------------------------

def _plain(value):
    """JSON 에 담을 수 있게 - 데이터 클래스는 기본값과 다른 칸만 (계정 줄은 대부분 비어 있다)."""

    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        out = {}
        for spec in dataclasses.fields(value):
            item = getattr(value, spec.name)
            default = spec.default_factory() if spec.default_factory is not dataclasses.MISSING else spec.default
            if item != default:
                out[spec.name] = _plain(item)
        return out
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _fields(kind, body: dict) -> dict:
    names = {spec.name for spec in dataclasses.fields(kind)}
    return {key: datetime.fromisoformat(value) if key in _TIMES and value else value
            for key, value in body.items() if key in names}


def _story(body: Optional[dict]) -> Optional["night_story.Story"]:
    from . import loadguard

    if body is None:
        return None
    values = _fields(night_story.Story, body)
    blocks = []
    for item in values.get("blocks") or []:
        block = _fields(night_story.Block, item)
        for key in ("hours", "hour_files"):
            block[key] = [(datetime.fromisoformat(hour), count, kb) for hour, count, kb in block.get(key) or []]
        block["hour_kept"] = [(datetime.fromisoformat(hour), kept) for hour, kept in block.get("hour_kept") or []]
        if block.get("speed") is not None:
            block["speed"] = read_speed.Speed(**_fields(read_speed.Speed, block["speed"]))
        block["why"] = (block["why"][0], dict(block["why"][1])) if block.get("why") else ("", {})
        if block.get("pass_dirs"):
            block["pass_dirs"] = tuple(block["pass_dirs"])
        blocks.append(night_story.Block(**block))
    values["blocks"] = blocks
    values["holds"] = [datetime.fromisoformat(item) for item in values.get("holds") or []]
    for key in ("usage", "week"):
        if values.get(key) is not None:
            values[key] = loadguard.Usage(**_fields(loadguard.Usage, values[key]))
    return night_story.Story(**values)


# -- 쓰기 · 읽기 ---------------------------------------------------------------

def tell(data_dir: Path) -> Tuple[Optional["night_story.Story"], List["night_story.Story"],
                                  Optional["night_story.Story"]]:
    """`(지난밤, 최근 이레의 실행들, 지금 도는 낮 · 손으로 연 실행)` 을 DB 에서 (안전장치 기록은 한 번만 읽는다)."""

    from . import loadguard

    holder = scan_lock.read_lock(data_dir) if scan_lock.is_locked(data_dir) else None
    live_id = holder.run_id if holder is not None else ""
    try:
        events = loadguard.read_events(Path(data_dir), days=night_story.HISTORY_DAYS + 1.0)
    except Exception:  # 안전장치 기록을 못 읽어도 이야기는 선다
        events = []
    night = night_story.load(data_dir, events, live_run_id=live_id)
    history = night_story.history(data_dir, guard_events=events, live_run_id=live_id)
    night_story.share_passes(night, history)
    live = night_story.live(data_dir, live_id) if other_run(night, live_id) else None
    read_speed.compare([live], history)
    return night, history, live


def other_run(night, live_id: str) -> bool:
    """도는 실행을 맨 위 '지금 도는 스캔' 에 따로 보일 것인가 - cron 의 밤 실행이면 '지난밤 - 계정마다' 가 이미 그것이다.
    낮 실행과 사람이 연 것은 (밤 · 휴일에 골라 돌린 것도 - 고르면 '맨 위에서 봅니다' 라고 말한다) 보인다."""

    return bool(live_id) and (night is None or night.run_id != live_id or night.mode == night_story.MODE_DAY
                              or night.triggered_by != "cron")


def write(data_dir: Path) -> Path:
    night, history, live = tell(data_dir)
    path = view_path(data_dir)
    atomic.write_text(path, json.dumps({
        "format": FORMAT, "written_at": datetime.now(timezone.utc).isoformat(), "night": _plain(night),
        "history": [_plain(story) for story in history], "live": _plain(live)}, ensure_ascii=False))
    return path


def write_quietly(data_dir: Path) -> None:
    """못 써도 부르는 일(스캔 · 수집)은 계속한다 - DB 를 여는 창은 이 파일이 없어도 된다."""

    try:
        write(data_dir)
    except Exception:
        logger.warning("최근 이레의 실행을 파일로 쓰지 못했습니다 (보기 전용 창의 '최근 7일' 이 묵습니다)", exc_info=True)


def read(data_dir: Path) -> Tuple[Optional["night_story.Story"], Optional[List["night_story.Story"]],
                                  Optional["night_story.Story"]]:
    """파일의 이야기들. 없거나 깨졌으면 `(None, None, None)`. 도는 실행은 지금도 잠금이 있을 때만."""

    try:
        payload = json.loads(view_path(data_dir).read_text(encoding="utf-8"))
        if payload.get("format") != FORMAT:
            return None, None, None
        night, live = _story(payload.get("night")), _story(payload.get("live"))
        history = [_story(item) for item in payload.get("history") or []]
    except FileNotFoundError:
        return None, None, None
    except Exception:
        logger.warning("최근 이레의 실행 파일을 읽지 못했습니다", exc_info=True)
        return None, None, None
    return night, history, live if scan_lock.is_locked(data_dir) else None
