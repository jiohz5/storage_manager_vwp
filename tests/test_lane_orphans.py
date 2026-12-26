"""부모가 갑자기 죽은 갈래 프로세스는 남지 않는다 (2026-12-26 점검).

풀의 자식은 부모가 사라진 줄 모르고 다음 일을 영영 기다린다 (CPython). 메모리가 모자라 커널이 부모를 죽인 밤마다 갈래
수만큼의 프로세스가 메모리를 쥔 채 남았고, 그만큼 다음 밤이 또 죽기 쉬웠다. 진짜 프로세스로 본다."""

import concurrent.futures
import json
import multiprocessing
import multiprocessing.connection
import os
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from smvwp import config as config_module
from smvwp import nightly_scan, scan_lock

REPO = Path(__file__).resolve().parent.parent
KEY = b"lane"
_KEPT = []


def parent(port: int, data_dir: str, busy: str) -> None:
    """갈래 하나를 띄우고 기다리는 부모 - 시험이 죽인다."""

    context = multiprocessing.get_context("spawn")
    pool = concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=context)
    job = nightly_scan._LaneJob(data_dir=data_dir, account=config_module.Account(name="proj", path=data_dir),
                                settings=config_module.Settings(), run_id="r1", deadline_at=None,
                                parent_pid=os.getpid())
    pool.submit(lane, port, job, busy).result()
    threading.Event().wait()


def lane(port: int, job, busy: str) -> None:
    """갈래 - 시험에 이어 둔 줄은 이 프로세스가 끝나야 끊긴다."""

    line = multiprocessing.connection.Client(("127.0.0.1", port), authkey=KEY)
    _KEPT.append(line)
    line.send(os.getpid())
    if busy:
        nightly_scan.ORPHAN_SECONDS = 1.0          # 진짜는 10분
        nightly_scan._process_account_safely = lambda *_args: (line.send("재는 중"), threading.Event().wait())
    nightly_scan._run_lane_job(job)
    line.send("끝")


class LeftBehindTests(unittest.TestCase):
    def left(self, busy: str, says: str) -> None:
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        if busy:      # 잠금이 그 실행의 것이라야 재기 시작한다
            scan_lock.lock_file(Path(temp.name)).write_text(json.dumps({
                "run_id": "r1", "pid": os.getpid(), "triggered_by": "cron",
                "started_at": "2026-12-26T13:00:00+00:00", "host": scan_lock.this_host()}), encoding="utf-8")
        with multiprocessing.connection.Listener(("127.0.0.1", 0), authkey=KEY) as listener:
            code = (f"from tests.test_lane_orphans import parent; "
                    f"parent({listener.address[1]}, {temp.name!r}, {busy!r})")
            process = subprocess.Popen([sys.executable, "-c", code], cwd=str(REPO), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            line = listener.accept()
        self.addCleanup(line.close)
        number = line.recv()
        self.assertEqual(line.recv(), says)
        process.kill()                             # 커널이 부모를 죽인 것처럼
        if not line.poll(15):
            os.kill(number, signal.SIGTERM)        # 우리가 띄운 갈래다 - 남겨 두지 않는다
            self.fail("부모가 죽었는데 갈래 프로세스가 남아 있다")
        with self.assertRaises((EOFError, ConnectionResetError)):
            line.recv()

    def test_a_lane_that_waits_for_work_leaves(self):
        self.left("", "끝")

    def test_a_lane_that_cannot_let_go_leaves(self):
        """재던 것을 접지 못하면 (답 없는 저장소) 정한 만큼만 기다린다."""

        self.left("busy", "재는 중")


if __name__ == "__main__":
    unittest.main()
