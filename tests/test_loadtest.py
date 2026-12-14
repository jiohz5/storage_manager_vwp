"""부하 시험 (`smvwp.loadtest`) - 2026-12-09 "우리가 제공하는 세기를 실기에서 걸어 보고 얼마나
부하가 가는지, 낮과 밤을 어느 세기로, 점유율에 어떤 문제가 생기는지 - 피드백 코드로도".

시계 · 재기 · 갈래는 가짜로 넣어 흐름(약한 것부터, 과부하면 더 센 것은 건너뜀, 멈춤, 상세 스캔이
시작되면 멈춤, 추천, 코드)을 본다. 순회는 임시 폴더를 실제로 걸어 본다 (스레드 · 자식 프로세스).
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import feedback, loadtest, server_spec, walker


def settings(**values):
    base = config_module.Settings()
    for name, value in values.items():
        setattr(base, name, value)
    return base


class PlanTests(unittest.TestCase):
    def test_the_strengths_we_offer_weakest_first_and_each_once(self):
        steps = loadtest.plan_steps(settings(), volumes=2)
        self.assertEqual([step.key for step in steps],
                         ["base", "1x2", "1x4", "1x8", "1x16", "2x8", "1x32"])
        night = next(step for step in steps if step.key == "2x8")
        self.assertEqual(night.names, ("night", "weekend"))
        self.assertEqual(next(step for step in steps if step.key == "1x2").names, ("day",))

    def test_volume_lanes_never_exceed_the_real_volumes(self):
        steps = loadtest.plan_steps(settings(nightly_parallel_accounts=8), volumes=1)
        self.assertNotIn("8x8", [step.key for step in steps])
        one = next(step for step in steps if step.key == "1x8")
        self.assertEqual(one.names, ("preset", "night", "weekend"))

    def test_the_estimate_counts_base_rest_and_steps(self):
        steps = loadtest.plan_steps(settings(), volumes=1)
        loaded = len(steps) - 1
        self.assertEqual(loadtest.estimate_seconds(steps, 40), 20 + loaded * (40 + loadtest.REST_SECONDS))


class RootTests(unittest.TestCase):
    def test_few_top_folders_go_one_level_down(self):
        tree = {"/a": ["/a/x", "/a/y"], "/a/x": ["/a/x/1", "/a/x/2"], "/a/y": []}
        roots = loadtest.account_roots("/a", lambda path: tree.get(path, []), minimum=16)
        self.assertEqual(roots, ["/a/x/1", "/a/x/2", "/a/y"])
        self.assertEqual(loadtest.account_roots("/empty", lambda path: []), ["/empty"])

    def test_accounts_take_turns_and_walked_folders_are_not_walked_again(self):
        tree = {"/a": [f"/a/{n}" for n in range(3)], "/b": [f"/b/{n}" for n in range(2)]}
        queue = loadtest.RootQueue(["/a", "/b"], lambda path: tree.get(path, []))
        queue_roots = queue.roots
        self.assertEqual(queue_roots, ["/a/0", "/b/0", "/a/1", "/b/1", "/a/2"])
        self.assertEqual(queue.batch(2), ["/a/0", "/b/0"])
        self.assertFalse(queue.advance(2))
        self.assertEqual(queue.batch(2), ["/a/1", "/b/1"])
        self.assertEqual(queue.batch(7)[:4], ["/a/1", "/b/1", "/a/2", "/a/0"])
        self.assertTrue(queue.advance(4), "끝을 넘어 처음 것을 다시 걸었다 - 캐시")
        self.assertTrue(queue.advance(1), "한 번 돌았으면 그 뒤로는 모두 되풀이")


def sample(**values):
    body = {"seconds": 3.0, "cpu_count": 32, "busy": 10.0, "others": 8.0, "ours": 0.0, "rank": 5,
            "share": 10.0, "rtt": 1.0, "blocked_others": 0, "memory": 40.0}
    body.update(values)
    return body


class SummaryTests(unittest.TestCase):
    def test_averages_peaks_rate_and_verdicts(self):
        step = loadtest.Step("1x8", 1, 8, ("preset",))
        lanes = [loadtest.LaneResult(items=8000, roots_used=3, seconds=4.0)]
        base = loadtest.summarize_step(loadtest.BASE_STEP, [sample(rtt=1.0)], [], settings())
        result = loadtest.summarize_step(step, [sample(ours=80, rtt=3.0), sample(ours=120, rtt=5.0)], lanes,
                                         settings(), baseline=base)
        self.assertEqual(result.rate, 2000)
        self.assertEqual(result.ours, 100)
        self.assertEqual(result.ours_peak, 120)
        self.assertEqual(result.rtt, 4.0)
        self.assertEqual((result.day, result.night), ("ok", "ok"))
        self.assertIn("r", result.problems)          # 바탕 1ms 의 2배 넘게
        self.assertNotIn("c", result.problems)       # 평균이 꼭 한 코어

    def test_files_and_size_read_are_summed_over_the_lanes(self):
        step = loadtest.Step("2x8", 2, 8, ("night",))
        lanes = [loadtest.LaneResult(items=90, seconds=3.0, files=70, kb=4096),
                 loadtest.LaneResult(items=30, seconds=3.0, files=20, kb=1024)]
        result = loadtest.summarize_step(step, [sample()], lanes, settings())
        self.assertEqual((result.items, result.files, result.kb), (120, 90, 5120))
        again = loadtest.StepResult.from_dict(result.__dict__)
        self.assertEqual((again.files, again.kb), (90, 5120))

    def test_one_sample_is_judged_for_day_and_night_without_waiting_for_the_step(self):
        day, night, reasons = loadtest.judge_sample(settings(), sample(rtt=30.0))
        self.assertEqual(night, "busy")
        self.assertTrue(any("NFS" in reason for reason in reasons))
        self.assertEqual(loadtest.judge_sample(settings(), sample())[:2], ("ok", "ok"))

    def test_the_terminal_line_tells_files_folders_size_and_speed(self):
        self.assertEqual(loadtest.seen_text((12345, 1234, 1024 * 1024), 10.0),
                         "파일 12,345 · 폴더 1,234 · 1.0 GB · 초당 1,358")
        self.assertIn("load 7.5", loadtest.sample_text(sample(load1=7.5)))

    def test_problem_letters(self):
        base = loadtest.summarize_step(loadtest.BASE_STEP, [sample(rtt=2.0, blocked_others=0, queue=0.05)], [],
                                       settings())
        step = loadtest.Step("1x32", 1, 32, ("preset",))
        result = loadtest.summarize_step(
            step, [sample(ours=900, rank=1, share=70, rtt=30.0, blocked_others=6, memory=95, queue=3.0,
                          load1=40.0)],
            [loadtest.LaneResult(items=100, seconds=1.0, hung=True)], settings(), baseline=base,
            best_rate=100.0)
        # 2026-12-13 - 'c'(코어 하나) 대신 'u'(서버의 25%), 'q'(이 장비 안 NFS 줄), 'l'(load > 논리 CPU)
        self.assertEqual(result.problems, "rqdutsmlx")
        self.assertEqual(result.night, "busy")
        self.assertTrue(result.cut)
        self.assertTrue(any("NFS" in reason for reason in result.reasons))


class SlowOpTests(unittest.TestCase):
    """2026-12-10 실기 `1x16-17.1-118-1-36-1032-0.9` - 1x8 에서 1.7ms 이던 NFS 왕복이 1032ms. 초당 1만 7천
    항목을 16 스레드로 읽으면서 op 하나당 1초일 수는 없다 (리틀의 법칙). 서버의 아무 마운트에서나
    '가장 느린 것' 을 3초마다 골라 표본마다 같은 무게로 평균했다 - op 몇 개뿐인 3초에 하나가 30초면
    90초 단계가 1초가 되고, 과부하로 판정해 센 단계 셋을 건너뛰었다."""

    def test_one_slow_op_among_many_does_not_make_the_step_overloaded(self):
        base = loadtest.summarize_step(loadtest.BASE_STEP, [sample(rtt=2.4, rtt_ops=300)] * 6, [], settings())
        step = loadtest.Step("1x16", 1, 16, ("preset",))
        quiet = [sample(rtt=1.7, rtt_ops=40000)] * 29 + [sample(rtt=31000.0, rtt_ops=2)]
        result = loadtest.summarize_step(step, quiet, [loadtest.LaneResult(items=9000, seconds=90.0)],
                                         settings(), baseline=base)
        self.assertLess(result.rtt, 3.0)
        self.assertEqual(result.rtt_peak, 31000.0, "가장 높을 때는 그대로 보인다")
        self.assertNotIn("r", result.problems)
        self.assertEqual((result.day, result.night), ("ok", "ok"))

    def test_slow_ops_that_are_most_of_the_work_still_count(self):
        step = loadtest.Step("1x16", 1, 16, ("preset",))
        busy = [sample(rtt=45.0, rtt_ops=30000)] * 20 + [sample(rtt=1.5, rtt_ops=30000)] * 10
        result = loadtest.summarize_step(step, busy, [loadtest.LaneResult(items=9000, seconds=90.0)], settings())
        self.assertGreater(result.rtt, 25.0)
        self.assertEqual(result.night, "busy")

    def test_old_samples_without_a_weight_are_averaged_as_before(self):
        step = loadtest.Step("1x8", 1, 8, ("preset",))
        result = loadtest.summarize_step(step, [sample(rtt=3.0), sample(rtt=5.0)],
                                         [loadtest.LaneResult(items=10, seconds=1.0)], settings())
        self.assertEqual(result.rtt, 4.0)

    def meter_sample(self, deltas, accounts):
        from smvwp import nfsstat, paths, procstat, scan_now

        meter = loadtest.Meter(account_paths=accounts)
        counters = SimpleNamespace(cpu_count=32)
        with patch.object(procstat, "available", return_value=True), \
                patch.object(meter, "_read", return_value=(0.0, counters, [], {"x": 1})), \
                patch.object(procstat, "cpu_usage",
                             return_value=SimpleNamespace(busy_percent=10.0, iowait_percent=0.0)), \
                patch.object(procstat, "diff", return_value=[]), \
                patch.object(procstat, "our_pids", return_value=[]), \
                patch.object(procstat, "read_loadavg", return_value=procstat.LoadAverage()), \
                patch.object(procstat, "read_memory", return_value=procstat.Memory()), \
                patch.object(scan_now, "rank_loads",
                             return_value={"ours": 30.0, "rank": 1, "share": 20.0, "used": 1.0, "top": []}), \
                patch.object(nfsstat, "available", return_value=True), \
                patch.object(nfsstat, "delta", return_value=deltas), \
                patch.object(paths, "account_mount_points", return_value={"/proj/abc"}) as picked:
            meter.prime()
            meter._before = (-3.0,) + meter._before[1:]
            return meter.sample(), picked

    def test_the_meter_only_times_the_mounts_our_accounts_sit_on(self):
        from tests.test_server_samples import mount

        deltas = {"/proj/abc": mount("/proj/abc", ops=40000, rtt=1.7),
                  "/home/bob": mount("/home/bob", ops=1, rtt=31000.0)}
        found, picked = self.meter_sample(deltas, ["/proj/abc/u1"])
        self.assertAlmostEqual(found["rtt"], 1.7)
        self.assertEqual(found["rtt_ops"], 40000)
        self.assertAlmostEqual(found["nfs_ops"], 4000.0)          # 남 마운트의 op 는 빼고
        self.assertEqual(picked.call_args.args[0], ["/proj/abc/u1"])

    def test_big_reads_and_writes_of_others_do_not_swell_the_round_trip(self):
        """2026-12-14 실기 T1213.8 - 첫 바탕 0.8ms 인데 4x32 의 '바로 앞 바탕' 이 8.3ms 라, 우리 순회가
        낸 8.2ms 를 '안 늘었다' 로 보고 낮 베스트로 골랐다. 쉬는 동안의 op 는 남의 것이라 64K READ ·
        WRITE 가 섞이고, 거는 동안은 우리 메타데이터 op 가 거의 전부다 - 왕복은 메타데이터 op 만으로."""

        from smvwp import nfsstat
        from tests.test_server_samples import mount

        resting = mount("/proj/abc", ops=200, rtt=0.8)
        resting.ops["WRITE"] = nfsstat.OpDelta(name="WRITE", ops=500, avg_rtt_ms=25.0, avg_queue_ms=0.1)
        resting.total_ops = 700
        writing_only = mount("/proj/efg", ops=0, rtt=0.0)
        writing_only.ops = {"READ": nfsstat.OpDelta(name="READ", ops=300, avg_rtt_ms=40.0, avg_queue_ms=0.1)}
        writing_only.total_ops = 300
        found, _picked = self.meter_sample({"/proj/abc": resting}, ["/proj/abc/u1"])
        self.assertAlmostEqual(found["rtt"], 0.8)        # 예전: (200 x 0.8 + 500 x 25) / 700 = 18.1
        self.assertEqual(found["rtt_ops"], 200)
        self.assertEqual(nfsstat.meta_rtt(writing_only), (None, 0), "READ 만 오간 마운트는 왕복을 내지 않는다")

    def test_without_accounts_every_mount_is_timed_as_before(self):
        from tests.test_server_samples import mount

        deltas = {"/proj/abc": mount("/proj/abc", ops=40000, rtt=1.7),
                  "/home/bob": mount("/home/bob", ops=1, rtt=31000.0)}
        found, picked = self.meter_sample(deltas, None)
        self.assertAlmostEqual(found["rtt"], 31000.0)
        picked.assert_not_called()

    def test_the_run_gives_the_meter_its_accounts(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        world = World()
        told = []
        with patch.object(FakeMeter, "use_accounts", create=True, side_effect=told.append):
            run_test(world, Path(folder.name))
        self.assertEqual(told, [["/a", "/b", "/c"]])


def step_result(key, rate, ours, night="ok", cut=False, problems="", names=()):
    lanes, workers = (int(part) for part in key.split("x"))
    return loadtest.StepResult(key=key, lanes=lanes, workers=workers, rate=rate, ours=ours, night=night, cut=cut,
                               problems=problems, names=list(names), cpu_count=32)


class RecommendTests(unittest.TestCase):
    def test_the_weakest_that_is_nearly_as_fast_for_night_and_for_day_what_others_do_not_feel(self):
        steps = [step_result("1x2", 2000, 14), step_result("1x4", 4000, 28), step_result("1x8", 8000, 56),
                 step_result("1x16", 8200, 112), step_result("2x8", 16000, 112, problems="r"),
                 step_result("1x32", 8100, 224, night="watch")]
        base = loadtest.StepResult(key="base", lanes=0, workers=0, night="ok")
        day, night = loadtest.recommend(steps, base)
        self.assertEqual(day.key, "1x8")      # 2x8 은 NFS 왕복이 늘었다 (r)
        self.assertEqual(night.key, "2x8")

    def test_daytime_is_no_longer_held_to_one_core(self):
        """2026-12-13 사용자 "top 에서 우리 PID 가 CPU 100% 라도 서버가 느려지지는 않더라". 실기 T1211.2
        (논리 CPU 32, 바탕 왕복 0.6ms): 4x8 은 2.6코어 · 왕복 1.5ms 로 남에게 드러난 것이 없는데 '코어
        하나' 기준 탓에 낮 추천은 1x8 이었다 (예전 코드는 여기서 1x8)."""

        steps = [step_result("1x4", 6200, 39), step_result("1x8", 13900, 80), step_result("1x16", 26300, 149),
                 step_result("1x32", 21800, 168, problems="s"), step_result("4x8", 47900, 255),
                 step_result("7x16", 104000, 673, problems="r"), step_result("2x16", 33400, 201, problems="r"),
                 step_result("4x16", 83500, 534, problems="r")]
        base = loadtest.StepResult(key="base", lanes=0, workers=0, night="ok", rtt=0.6)
        day, night = loadtest.recommend(steps, base)
        self.assertEqual(day.key, "4x8")
        self.assertEqual(night.key, "7x16")

    def test_what_others_feel_or_a_quarter_of_the_server_keeps_a_strength_out_of_the_day(self):
        for letter in "rqdu":
            steps = [step_result("1x8", 8000, 80), step_result("4x8", 32000, 260, problems=letter)]
            day, night = loadtest.recommend(steps, None)
            self.assertEqual((day.key, night.key), ("1x8", "4x8"), letter)
        # 's' · 't' · 'l' · 'k' 는 남이 느끼는 것이 아니다 - 낮에서 빼지 않는다
        steps = [step_result("1x8", 8000, 80), step_result("4x8", 32000, 260, problems="tlk")]
        self.assertEqual(loadtest.recommend(steps, None)[0].key, "4x8")

    def test_a_limit_probe_is_never_picked(self):
        steps = [step_result("4x16", 80000, 500), step_result("14x16", 150000, 1500, names=("limit",))]
        day, night = loadtest.recommend(steps, None)
        self.assertEqual((day.key, night.key), ("4x16", "4x16"))

    def test_a_quarter_of_the_servers_logical_cpus(self):
        self.assertFalse(loadtest.heavy_for_day(673, 32))     # 6.7코어 = 21%
        self.assertTrue(loadtest.heavy_for_day(869, 32))      # 8.7코어 = 27%
        self.assertFalse(loadtest.heavy_for_day(869, 80))
        self.assertFalse(loadtest.heavy_for_day(None, 32))
        self.assertFalse(loadtest.heavy_for_day(900, 0))       # 논리 CPU 를 모르면 가리지 않는다

    def test_busy_and_cut_steps_are_never_picked(self):
        steps = [step_result("1x2", 2000, 14), step_result("1x8", 9000, 50, night="busy"),
                 step_result("1x4", 8000, 30, cut=True)]
        day, night = loadtest.recommend(steps, None)
        self.assertEqual((day.key, night.key), ("1x2", "1x2"))
        self.assertEqual(loadtest.recommend([], None), (None, None))

    def test_a_watch_baseline_lets_daytime_stay_at_watch(self):
        steps = [step_result("1x4", 4000, 30, night="watch")]
        base = loadtest.StepResult(key="base", lanes=0, workers=0, night="watch")
        self.assertEqual(loadtest.recommend(steps, base)[0].key, "1x4")
        self.assertIsNone(loadtest.recommend(steps, None)[0])


class World:
    """가짜 서버 - 거는 세기에 따라 재는 값이 바뀐다."""

    def __init__(self, busy_at=None, rate_cap=8):
        self.now = 0.0
        self.lanes = 0
        self.workers = 0
        self.busy_at = busy_at
        self.rate_cap = rate_cap
        self.scan = False

    def clock(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds


class FakeMeter:
    def __init__(self, world):
        self.world = world

    def prime(self):
        pass

    def sample(self):
        world = self.world
        requests = world.lanes * world.workers
        rtt = 1.0 + requests * 0.05
        if world.busy_at and requests >= world.busy_at:
            rtt = 25.0
        return sample(ours=2.0 + requests * 7, rank=1 if requests >= 16 else 4,
                      share=60.0 if requests >= 16 else 20.0, rtt=rtt)


class FakeLanes:
    def __init__(self, world):
        self.world = world
        self.started = None
        self.stopped = False
        self.closed = False
        self.warmed = 0
        self.jobs = []

    def warm(self, count):
        self.warmed = count

    def start(self, jobs):
        self.jobs = jobs
        self.started = self.world.now
        self.world.lanes, self.world.workers = len(jobs), jobs[0].workers

    def done(self):
        return self.stopped or self.world.now - self.started >= self.jobs[0].seconds

    def results(self, timeout):
        seconds = self.world.now - self.started
        per_lane = min(self.world.workers, self.world.rate_cap) * 1000
        out = [loadtest.LaneResult(items=int(per_lane * seconds), roots_used=2, seconds=seconds)
               for _ in self.jobs]
        self.world.lanes = self.world.workers = 0
        return out

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


def run_test(world, data_dir, on_event=None, groups=None, meter=None, **kwargs):
    config = config_module.AppConfig(settings=settings(), accounts=[])
    made = []

    def lanes_factory(count):
        lanes = FakeLanes(world)
        made.append(lanes)
        return lanes

    test = loadtest.LoadTest(
        data_dir, config, step_seconds=20, on_event=on_event, meter=meter or FakeMeter(world),
        lanes_factory=lanes_factory, scan_running=lambda: world.scan,
        lister=lambda path: [f"{path}/{n}" for n in range(20)] if path.count("/") < 2 else [],
        clock=world.clock, wait=world.wait,
        groups=[["/a", "/b"], ["/c"]] if groups is None else groups, **kwargs)
    return test, test.run(), made


class RunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name)

    def test_every_strength_weakest_first_then_picks_code_and_a_file(self):
        world = World()
        events = []
        test, result, made = run_test(world, self.data_dir, on_event=lambda kind, payload: events.append(
            (kind, payload.get("key") or getattr(payload.get("step"), "key", None))))
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertEqual([step.key for step in result.steps], ["1x2", "1x4", "1x8", "1x16", "2x8", "1x32"])
        self.assertIsNotNone(result.baseline)
        self.assertEqual(result.baseline.lanes, 0)
        self.assertEqual(made[0].warmed, 2)
        self.assertTrue(made[0].closed)
        # 낮도 남이 느끼는 것으로 - 2x8 은 왕복 1.8ms(바탕 1ms) 라 그대로, 1x32 는 2.6ms 라 'r'
        self.assertEqual((result.day, result.night), ("2x8", "2x8"))
        by_key = {step.key: step for step in result.steps}
        self.assertIn("s", by_key["1x16"].problems)    # 8 보다 15% 안 빨라짐
        self.assertNotIn("c", by_key["1x16"].problems)  # 코어 하나 넘음은 이제 문제가 아니다
        self.assertNotIn("u", by_key["1x16"].problems)  # 114% = 논리 32 의 3.6%
        self.assertIn("t", by_key["1x16"].problems)    # top 1위, 절반 넘게
        self.assertIn("r", by_key["1x32"].problems)
        self.assertEqual(by_key["2x8"].ref, "base")     # 쉬는 동안 op 무게가 없는 표본 - 첫 바탕과 견줌
        self.assertEqual(events[0][0], "plan")
        self.assertEqual(events[-1][0], "done")
        self.assertIn(("step", "base"), events)
        saved = loadtest.load_last(self.data_dir)
        self.assertEqual(saved.night, "2x8")
        self.assertIsNotNone(saved.server())                 # 이 장비 사양도 함께 남는다
        self.assertEqual(saved.code_lines(version_code="1209.9"), result.code_lines(version_code="1209.9"))

    def test_samples_carry_what_the_lanes_have_read_so_far(self):
        """'지금' 카드가 3초마다 파일 · 폴더 · 용량을 그린다 - 걸 때만 (바탕은 갈래가 없다)."""

        world = World()
        seen_by_key = {}

        def note(kind, payload):
            if kind == "sample":
                seen_by_key.setdefault(payload["key"], payload.get("seen"))

        with patch.object(FakeLanes, "seen", lambda self: (100, 10, 2048), create=True):
            _test, result, _made = run_test(world, self.data_dir, on_event=note)
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertIsNone(seen_by_key["base"])
        self.assertEqual(seen_by_key["1x8"], (100, 10, 2048))

    def test_the_servers_spec_is_read_once_for_the_accounts_walked(self):
        asked = []

        def reader(paths):
            asked.append(list(paths))
            return big_server()

        _test, result, _made = run_test(World(), self.data_dir, spec_reader=reader)
        self.assertEqual(asked, [["/a", "/b", "/c"]])
        self.assertEqual(result.server().threads, 80)
        self.assertEqual(len(result.code_lines(version_code="1209.9")), 3)

        def broken(paths):
            raise OSError("no /proc")

        _test, result, _made = run_test(World(), self.data_dir, spec_reader=broken)
        self.assertEqual(result.end, loadtest.END_DONE)       # 사양을 못 읽어도 시험은 건다
        self.assertIsNone(result.spec)

    def test_an_overload_skips_the_stronger_steps(self):
        world = World(busy_at=16)
        _test, result, _made = run_test(world, self.data_dir)
        self.assertEqual(result.end, loadtest.END_BUSY)
        self.assertEqual(result.steps[-1].key, "1x16")
        self.assertEqual(result.steps[-1].night, "busy")
        self.assertEqual(result.skipped, ["2x8", "1x32"])
        self.assertEqual(result.night, "1x8")

    def test_volumes_are_raised_with_the_best_threads_for_night_and_weekend(self):
        # 2026-12-09 "낮과 밤(주말 포함)에 어느 것이 적절한지 베스트 수치도"
        world = World(busy_at=40)
        events = []
        config_settings = settings(checkpoint_workers=16, nightly_parallel_accounts=4,
                                   weekend_parallel_accounts=4)
        config = config_module.AppConfig(settings=config_settings, accounts=[])
        made = []

        def lanes_factory(count):
            made.append(FakeLanes(world))
            return made[-1]

        test = loadtest.LoadTest(
            self.data_dir, config, step_seconds=20,
            on_event=lambda kind, payload: events.append((kind, getattr(payload.get("step"), "key", None))),
            meter=FakeMeter(world), lanes_factory=lanes_factory, scan_running=lambda: False,
            lister=lambda path: [f"{path}/{n}" for n in range(20)] if path.count("/") < 2 else [],
            clock=world.clock, wait=world.wait, groups=[["/a"], ["/b"], ["/c"], ["/d"]])
        result = test.run()
        # 밤 설정 4x16 은 과부하 - 한 갈래에서 알맞은 8 스레드로 갈래를 2 · 4 로 늘려 본다
        self.assertEqual([step.key for step in result.steps],
                         ["1x2", "1x4", "1x8", "1x16", "1x32", "4x16", "2x8", "4x8"])
        self.assertEqual(result.steps[-1].names, ["lanes"])
        self.assertIn(("added", "2x8"), events)
        self.assertEqual(result.planned[-2:], ["2x8", "4x8"])
        self.assertEqual(made[0].warmed, 4)
        self.assertEqual(result.end, loadtest.END_BUSY)
        self.assertEqual(result.current, {"day": "1x2", "night": "4x16", "weekend": "4x16"})
        self.assertEqual((result.day, result.night), ("2x8", "4x8"))
        day, night, weekend = loadtest.best_values(result)
        self.assertEqual((day.step.key, day.current_key, day.gain), ("2x8", "1x2", 8.0))
        self.assertEqual((night.step.key, night.current_key, round(night.gain, 2)), ("4x8", "4x16", 1.0))
        self.assertEqual(weekend.step.key, "4x8")
        self.assertEqual(loadtest.setting_values(result), {
            "daytime_parallel_volumes": 2, "daytime_walk_workers": 8, "nightly_parallel_accounts": 4,
            "weekend_parallel_accounts": 4, "checkpoint_workers": 8})
        first = result.code_lines(version_code="1209.9")[0]
        self.assertIn(" S1x2-4x16-4x16-8-1-1 ", first)
        said = "\n".join(loadtest.decode_code(first))
        self.assertIn("S 지금 설정: 낮 1x2 (베스트 속도는 이것의 8배) · 밤 4x16 (베스트 속도는 이것의 1배)", said)
        self.assertIn("주말 · 공휴일 베스트는 밤 베스트와 같은 세기", said)

    def test_not_faster_is_judged_against_weaker_steps_not_whatever_ran_before(self):
        """2026-12-11 실기 T1210.5 `2x16-33.3-…-oocsk` - 7x16 · 4x8 뒤에 건 2x16 에 's'(세게 걸어도 15% 안
        빨라짐)가 붙었다. 2x16 은 앞서 건 4x8(43.5천)보다 세지 않다. 더 약한 1x16(22.4천)보다는 49% 빨랐다."""

        world = World(busy_at=40)
        config_settings = settings(checkpoint_workers=16, nightly_parallel_accounts=4,
                                   weekend_parallel_accounts=4)
        config = config_module.AppConfig(settings=config_settings, accounts=[])
        test = loadtest.LoadTest(
            self.data_dir, config, step_seconds=20, meter=FakeMeter(world),
            lanes_factory=lambda count: FakeLanes(world), scan_running=lambda: False,
            lister=lambda path: [f"{path}/{n}" for n in range(20)] if path.count("/") < 2 else [],
            clock=world.clock, wait=world.wait, groups=[["/a"], ["/b"], ["/c"], ["/d"]])
        result = test.run()
        by_key = {step.key: step for step in result.steps}
        self.assertEqual([step.key for step in result.steps][-3:], ["4x16", "2x8", "4x8"])
        self.assertGreater(by_key["4x16"].rate, by_key["2x8"].rate)   # 앞서 건 더 센 단계가 더 빠름
        self.assertNotIn("s", by_key["2x8"].problems)                  # 1x8 의 두 배 - 얹기만 한 것이 아니다
        self.assertNotIn("s", by_key["4x8"].problems)
        self.assertIn("s", by_key["1x16"].problems)                    # 1x8 과 같은 빠르기 - 그대로
        self.assertIn("s", by_key["1x32"].problems)

    def test_best_rate_below_takes_only_weaker_measured_steps(self):
        def step(key, rate, cut=False):
            lanes, workers = (int(part) for part in key.split("x"))
            return loadtest.StepResult(key, lanes, workers, rate=rate, cut=cut)

        steps = [step("1x8", 12.5), step("1x16", 22.4), step("1x32", None, cut=True), step("4x8", 43.5),
                 step("7x16", 69.3, cut=True)]
        self.assertEqual(loadtest.best_rate_below(steps, 2 * 16), 22.4)   # 4x8 은 같은 세기 - 견주지 않음
        self.assertEqual(loadtest.best_rate_below(steps, 4 * 16), 43.5)   # 끊긴 7x16 은 빼고
        self.assertIsNone(loadtest.best_rate_below(steps, 4))
        self.assertIsNone(loadtest.best_rate_below([loadtest.StepResult("base", 0, 0, rate=9.0)], 8))

    def test_one_volume_has_nothing_to_raise(self):
        _test, result, _made = run_test(World(), self.data_dir, groups=[["/a", "/b"]])
        self.assertFalse(any("lanes" in step.names for step in result.steps))
        self.assertEqual(loadtest.lane_counts(1), [])
        self.assertEqual(loadtest.lane_counts(3), [2, 3])
        self.assertEqual(loadtest.lane_counts(12), [2, 4, 8, 12])
        self.assertEqual(loadtest.lane_counts(40), [2, 4, 8, 16])

    def test_stop_ends_after_the_step_and_closes_the_lanes(self):
        world = World()
        holder = {}

        def on_event(kind, payload):
            if kind == "step" and payload["step"].key == "1x4":
                holder["test"].request_stop()

        config = config_module.AppConfig(settings=settings(), accounts=[])
        lanes = FakeLanes(world)
        test = loadtest.LoadTest(self.data_dir, config, step_seconds=20, on_event=on_event,
                                 meter=FakeMeter(world), lanes_factory=lambda count: lanes,
                                 scan_running=lambda: False, lister=lambda path: [], clock=world.clock,
                                 wait=world.wait, groups=[["/a"]], save_result=False)
        holder["test"] = test
        result = test.run()
        self.assertEqual(result.end, loadtest.END_STOPPED)
        self.assertEqual([step.key for step in result.steps], ["1x2", "1x4"])
        self.assertIn("1x8", result.skipped)
        self.assertTrue(lanes.closed)

    def test_a_detail_scan_starting_stops_the_test(self):
        world = World()

        def on_event(kind, payload):
            if kind == "sample" and payload["key"] == "1x4":
                world.scan = True

        _test, result, made = run_test(world, self.data_dir, on_event=on_event)
        self.assertEqual(result.end, loadtest.END_SCAN)
        self.assertEqual(result.steps[-1].key, "1x4")
        self.assertTrue(result.steps[-1].cut)
        self.assertTrue(made[0].stopped)

    def test_lanes_still_in_a_big_folder_at_the_end_are_stopped_and_measured_at_the_end(self):
        """2026-12-14 실기 T1214.1 - 7갈래 · 32스레드 단계가 모두 '끊김(x)' 이라 베스트에서 빠졌다. 갈래는
        끝을 스스로 알아 읽던 폴더를 마치고 돌아오는데, 큰 폴더 하나에 30초를 넘기면 단계가 끊김이
        되었다. 이제 단계 끝에 갈래 판에서 읽은 수로 재고 갈래를 바로 멈춘다 - 늦게 와도 끊김이 아니다."""

        world = World()

        class BigFolderLanes(FakeLanes):
            """스스로는 끝나지 않는다 - 멈춰야 나오고, 나올 때는 늦다 (읽던 큰 폴더). 판에는 갈래마다
            초당 1000, 갈래 결과는 늦게 온 만큼 덜 쳐 준다."""

            def start(self, jobs):
                super().start(jobs)
                self.stopped = False
                self.stops = getattr(self, "stops", 0)

            def done(self):
                return self.stopped

            def seen(self):
                return int((self.world.now - self.started) * 1000 * len(self.jobs)), 0, 0

            def results(self, timeout):
                seconds = self.world.now - self.started + 40.0
                out = [loadtest.LaneResult(items=int(300 * seconds), roots_used=2, seconds=seconds,
                                           stopped=self.stopped) for _ in self.jobs]
                self.world.lanes = self.world.workers = 0
                return out

            def stop(self):
                self.stopped = True
                self.stops += 1

        made = []

        def lanes_factory(count):
            made.append(BigFolderLanes(world))
            return made[-1]

        config = config_module.AppConfig(settings=settings(), accounts=[])
        test = loadtest.LoadTest(
            self.data_dir, config, step_seconds=20, meter=FakeMeter(world), lanes_factory=lanes_factory,
            scan_running=lambda: False,
            lister=lambda path: [f"{path}/{n}" for n in range(20)] if path.count("/") < 2 else [],
            clock=world.clock, wait=world.wait, groups=[["/a", "/b"], ["/c"]], save_result=False)
        result = test.run()
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertTrue(result.steps)
        for step in result.steps:
            self.assertFalse(step.cut, step.key)
            self.assertNotIn("x", step.problems, step.key)
            # 판에서 읽은 갈래마다 초당 1000 - 늦게 온 갈래 결과(초당 300 남짓)가 아니다
            self.assertAlmostEqual(step.rate, 1000.0 * step.lanes, delta=1.0)
        self.assertEqual(made[0].stops, len(result.steps), "단계마다 끝에 멈췄다")
        self.assertIsNotNone(result.night)

    def test_nothing_runs_while_a_scan_holds_the_lock_or_without_accounts(self):
        world = World()
        world.scan = True
        _test, result, made = run_test(world, self.data_dir)
        self.assertEqual(result.end, loadtest.END_SCAN)
        self.assertEqual((result.steps, made), ([], []))
        _test, result, made = run_test(World(), self.data_dir, groups=[])
        self.assertEqual(result.end, loadtest.END_NO_ACCOUNTS)
        self.assertEqual(made, [])


def finished_result():
    """끝난 시험 하나 - 낮 1x8, 밤 2x16, 1x32 는 과부하라 건너뜀."""

    base = loadtest.StepResult(key="base", lanes=0, workers=0, others=3.2, rtt=1.24, blocked=0.0, ours=1.0)
    day = loadtest.StepResult(key="1x8", lanes=1, workers=8, rate=2345.0, ours=85.4, rank=2, share=40.2,
                              rtt=3.14, blocked=0.0, day="ok", night="ok", problems="r")
    night = loadtest.StepResult(key="2x16", lanes=2, workers=16, rate=12500.0, ours=230.0, rank=1,
                                share=71.0, rtt=12.0, blocked=1.5, day="watch", night="watch",
                                problems="rct")
    return loadtest.TestResult(cores=32, volumes=3, step_seconds=40, engine="python", processes=True,
                               planned=["1x8", "2x16", "1x32"], baseline=base, steps=[day, night],
                               end=loadtest.END_BUSY, day="1x8", night="2x16", skipped=["1x32"])


def big_server():
    return server_spec.ServerSpec(
        model="Intel(R) Xeon(R) Gold 6248R CPU @ 3.00GHz", sockets=2, cores=40, threads=80, ghz=3.0,
        memory_gb=384.0, swap_gb=16.0, os_name="rhel8.1", kernel="4.18.0-147.el8.x86_64", virtual=False,
        nfs_mounts=3, nfs_versions=["3"], nfs_protos=["tcp"], rsize_kb=1024, nconnect=1, links=2,
        link_mbps=10000)


class CodeTests(unittest.TestCase):
    def result(self):
        return finished_result()

    def test_two_lines_summary_first(self):
        first, second = self.result().code_lines(version_code="1209.9")
        self.assertEqual(first, "SM T1209.9 A32-3-40-p1 B3-1.2-0-1 D1x8-2.3-85-2-40-3.1-0 "
                                "N2x16-12.5-230-1-71-12-1.5 Rb-2-3")
        self.assertEqual(second, "SM T1209.9 1x8-2.3-85-2-40-3.1-0-oor 2x16-12.5-230-1-71-12-1.5-wwrct")

    def test_fb_reads_the_code_back(self):
        lines = self.result().code_lines(version_code="1209.9")
        said = "\n".join(feedback.decode(" ".join(lines), {}))
        for words in ("부하 시험 코드", "코어 32", "볼륨 3", "단계마다 40초", "낮 베스트: 1갈래 x 8스레드",
                      "밤 · 주말 베스트: 2갈래 x 16스레드", "우리 CPU 230%", "top 1위", "과부하라 더 센 단계는 건너뜀 (2/3",
                      "낮 주의 · 밤 주의", "우리 CPU 가 코어 하나", "NFS 왕복 1.2ms"):
            self.assertIn(words, said)
        self.assertNotIn(": ?", said)

    def test_this_servers_spec_is_the_middle_line(self):
        result = self.result()
        result.spec = big_server().to_dict()
        lines = result.code_lines(version_code="1209.9")
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[1], "SM T1209.9 H2-40-80-Xeon_Gold_6248R-3-384-16-rhel8.1-4.18.0_147-m "
                                   "F3-3-tcp-1024-1-10-2")
        self.assertEqual(lines[2], "SM T1209.9 1x8-2.3-85-2-40-3.1-0-oor 2x16-12.5-230-1-71-12-1.5-wwrct")
        # 옛 결과 파일(사양 없음)은 예전 두 줄 그대로
        self.assertEqual(len(finished_result().code_lines(version_code="1209.9")), 2)

    def test_fb_tells_our_cpu_as_a_share_of_the_whole_server(self):
        result = self.result()
        result.spec = big_server().to_dict()
        lines = result.code_lines(version_code="1209.9")
        said = "\n".join(feedback.decode("\n".join(lines), {}))
        for words in ("H 서버: CPU Xeon Gold 6248R · 2소켓 · 물리 40코어 · 논리 80개", "메모리 384GB",
                      "실 장비", "NFS 마운트 3개 · vers 3", "가장 빠른 링크 10Gb",
                      # 단계 줄(셋째)도 둘째 줄의 논리 80 으로 - 230% 는 2.3코어, 서버의 2.9%
                      "우리 CPU 230% (= 2.3코어, 서버 논리 CPU 80개의 2.9%)"):
            self.assertIn(words, said)
        self.assertNotIn(": ?", said)
        # 단계 줄 하나만 와도 코어 수를 알면
        alone = "\n".join(loadtest.decode_code(lines[2], cpus=80))
        self.assertIn("우리 CPU 85% (= 0.8코어, 서버 논리 CPU 80개의 1.1%)", alone)

    def test_lowercase_typing_still_reads(self):
        said = "\n".join(loadtest.decode_code("sm t1209.9 a32-3-40-p1 d0 n1x4-0.5-20-3-10-1-0 rc-5-5"))
        self.assertIn("낮 베스트: 없음", said)
        self.assertIn("밤 · 주말 베스트: 1갈래 x 4스레드", said)
        self.assertIn("다 걸었음 (5/5", said)

    def test_a_diagnosis_code_is_not_taken_for_a_load_test(self):
        self.assertFalse(loadtest.is_code("SM D1206.6 S0 C3.2-15-1"))
        self.assertTrue(loadtest.is_code("[SM T1209.9 A32-3-40-p1]"))


def make_tree(root: Path, dirs=6, files=5):
    for index in range(dirs):
        folder = root / f"d{index}" / "inner"
        folder.mkdir(parents=True)
        for number in range(files):
            (folder / f"f{number}.txt").write_text("x" * 10, encoding="utf-8")
    (root / ".snapshot").mkdir()
    (root / ".snapshot" / "skip.txt").write_text("x", encoding="utf-8")


class WalkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        make_tree(self.root)

    def test_a_stopped_walker_reads_nothing_more(self):
        walk = walker.ParallelWalker(str(self.root), max_depth=0, workers=2)
        walk.stop()
        outcome = walk.run()
        self.assertEqual(outcome.dir_count + outcome.file_count, 0)

    def test_a_lane_walks_the_folders_given_and_skips_snapshots(self):
        roots = loadtest.account_roots(str(self.root))
        self.assertNotIn(".snapshot", " ".join(roots))
        result = loadtest.walk_lane(loadtest.LaneJob(roots, 2, 30.0))
        self.assertEqual(result.roots_used, len(roots))
        self.assertGreaterEqual(result.items, 6 * 5)
        self.assertEqual(result.error, "")

    def test_a_set_stop_event_ends_the_lane_at_once(self):
        stop = loadtest.threading.Event()
        stop.set()
        result = loadtest.walk_lane(loadtest.LaneJob([str(self.root)], 2, 30.0), stop)
        self.assertEqual((result.roots_used, result.items), (0, 0))

    def test_the_walker_counts_what_it_has_read_while_it_runs(self):
        walk = walker.ParallelWalker(str(self.root), max_depth=0, workers=2)
        self.assertEqual(walk.seen(), (0, 0, 0))
        outcome = walk.run()
        files, dirs, kb = walk.seen()
        self.assertEqual((files, dirs), (outcome.file_count, outcome.dir_count))
        self.assertGreaterEqual(files, 6 * 5)
        self.assertGreater(kb, 0)

    def test_a_lane_posts_what_it_has_read_on_its_own_slots(self):
        board = loadtest.seen_board(2)
        roots = loadtest.account_roots(str(self.root))
        result = loadtest.walk_lane(loadtest.LaneJob(roots, 2, 30.0, index=1), board=board)
        self.assertEqual(board[:3], [0.0, 0.0, 0.0])
        files, dirs, kb = loadtest.board_sums(board)
        self.assertEqual((files, kb), (result.files, result.kb))
        self.assertEqual(files + dirs, result.items)
        self.assertGreaterEqual(result.files, 6 * 5)
        self.assertGreater(result.kb, 0)

    def test_thread_lanes_add_up_what_their_lanes_have_read(self):
        lanes = loadtest.ThreadLanes(2)
        roots = loadtest.account_roots(str(self.root))
        lanes.start([loadtest.LaneJob(roots, 2, 30.0, 0), loadtest.LaneJob(roots[:1], 1, 30.0, 1)])
        results = lanes.results(30)
        files, _dirs, kb = lanes.seen()
        self.assertEqual(files, sum(item.files for item in results))
        self.assertEqual(kb, sum(item.kb for item in results))
        lanes.start([loadtest.LaneJob([], 1, 30.0, 0)])
        lanes.results(30)
        self.assertEqual(lanes.seen(), (0, 0, 0), "단계마다 새로 센다")

    def test_thread_lanes_return_each_lane(self):
        lanes = loadtest.ThreadLanes(2)
        roots = loadtest.account_roots(str(self.root))
        lanes.start([loadtest.LaneJob(roots, 2, 30.0), loadtest.LaneJob(roots[:1], 1, 30.0)])
        results = lanes.results(30)
        self.assertTrue(lanes.done())
        self.assertEqual([item.roots_used for item in results], [len(roots), 1])

    def test_process_lanes_walk_in_a_child(self):
        """spawn 으로 띄운 자식이 모듈 맨 위 함수(`_lane_entry`)를 찾아 걷는다 - 창이 굳지 않게."""

        lanes = loadtest.ProcessLanes(1)
        try:
            lanes.warm(1)
            roots = loadtest.account_roots(str(self.root))
            lanes.start([loadtest.LaneJob(roots, 2, 30.0)])
            results = lanes.results(60)
            seen = lanes.seen()
        finally:
            lanes.close()
        self.assertEqual(results[0].roots_used, len(roots))
        self.assertGreaterEqual(results[0].items, 30)
        # 자식이 공유 판에 적은 것을 창 프로세스가 읽는다
        self.assertEqual((seen[0], seen[2]), (results[0].files, results[0].kb))

    def test_thread_lanes_walk_again_after_a_cut_step(self):
        """2026-12-10 실기 T1210.3 - 1x32 가 시간 넘김으로 끊기며 건 멈춤이 지워지지 않아, 뒤의 4x8 · 7x16 ·
        2x16 갈래가 시작하자마자 나와 '초당 0천' 이 되었다. 다음 단계는 멈춤 없이 새로 걷는다."""

        lanes = loadtest.ThreadLanes(1)
        roots = loadtest.account_roots(str(self.root))
        lanes.stop()                       # 앞 단계가 시간 넘김으로 끊겼다
        lanes.start([loadtest.LaneJob(roots, 2, 30.0)])
        results = lanes.results(30)
        self.assertEqual(results[0].roots_used, len(roots))
        self.assertGreaterEqual(results[0].items, 30)
        self.assertFalse(results[0].stopped)

    def test_process_lanes_walk_again_after_a_cut_step(self):
        lanes = loadtest.ProcessLanes(1)
        try:
            lanes.warm(1)
            roots = loadtest.account_roots(str(self.root))
            lanes.stop()
            lanes.start([loadtest.LaneJob(roots, 2, 30.0)])
            results = lanes.results(60)
        finally:
            lanes.close()
        self.assertEqual(results[0].roots_used, len(roots))
        self.assertGreaterEqual(results[0].items, 30)

    def test_a_lane_told_to_stop_says_so_and_its_step_counts_as_cut(self):
        """멈춤으로 나온 갈래의 0 은 잰 값이 아니다 - 단계는 '끊김(x)' 으로, 베스트 · 볼륨 늘리기에서 빠진다."""

        stop = loadtest.threading.Event()
        stop.set()
        lane = loadtest.walk_lane(loadtest.LaneJob([str(self.root)], 2, 30.0), stop)
        self.assertTrue(lane.stopped)
        step = loadtest.summarize_step(loadtest.Step("4x8", 4, 8, ("day",)), [sample()], [lane] * 4, settings())
        self.assertTrue(step.cut)
        self.assertIn("x", step.problems)
        self.assertEqual(loadtest.recommend([step], None), (None, None))

    def test_a_run_after_a_cut_step_still_reads_in_every_later_step(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        config = config_module.AppConfig(settings=settings(), accounts=[
            config_module.Account(name="a", path=str(self.root))])
        steps = [loadtest.BASE_STEP, loadtest.Step("1x2", 1, 2, ("day",)), loadtest.Step("2x2", 2, 2, ("night",))]
        meter = SimpleNamespace(prime=lambda: None, sample=lambda: sample(ours=20.0))

        def lanes_factory(count):
            lanes = loadtest.ThreadLanes(count)
            lanes.stop()                   # 앞 단계의 시간 넘김이 남긴 멈춤
            return lanes

        with patch.object(loadtest, "plan_steps", lambda *a, **k: steps), \
                patch.object(loadtest, "lane_counts", lambda volumes: []), \
                patch.object(loadtest, "BASE_MIN_SECONDS", 0):
            test = loadtest.LoadTest(Path(folder.name), config, step_seconds=1, meter=meter,
                                     lanes_factory=lanes_factory, scan_running=lambda: False,
                                     rest_seconds=0, sample_seconds=0.2, save_result=False)
            result = test.run()
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertEqual([step.key for step in result.steps], ["1x2", "2x2"])
        for step in result.steps:
            self.assertGreater(step.items, 0, step.key)
            self.assertNotIn("x", step.problems, step.key)

    def test_a_stop_asked_while_a_step_starts_still_reaches_its_lanes(self):
        """다음 단계를 걸 때 멈춤을 지우므로, 그 틈에 사람이 누른 멈춤은 건 뒤에 다시 건다."""

        calls = []

        class Lanes:
            def warm(self, count):
                pass

            def start(self, jobs):
                calls.append("start")

            def done(self):
                return False

            def results(self, timeout):
                return [loadtest.LaneResult(seconds=1.0) for _ in range(1)]

            def stop(self):
                calls.append("stop")

            def close(self):
                pass

        config = config_module.AppConfig(settings=settings(), accounts=[])
        steps = [loadtest.BASE_STEP, loadtest.Step("1x2", 1, 2, ("day",))]
        meter = SimpleNamespace(prime=lambda: None, sample=lambda: sample(ours=20.0))
        test = loadtest.LoadTest(Path(self.root), config, step_seconds=1, meter=meter,
                                 lanes_factory=lambda count: Lanes(), scan_running=lambda: False,
                                 rest_seconds=0, sample_seconds=0.05, save_result=False,
                                 groups=[[str(self.root)]], lister=lambda path: [path + "/x"])
        original = loadtest.RootQueue.batch

        def batch(queue, *args, **kwargs):
            test.request_stop()            # 쉼이 끝나고 걸기 바로 앞
            return original(queue, *args, **kwargs)

        with patch.object(loadtest, "plan_steps", lambda *a, **k: steps), \
                patch.object(loadtest, "lane_counts", lambda volumes: []), \
                patch.object(loadtest.RootQueue, "batch", batch), \
                patch.object(loadtest, "BASE_MIN_SECONDS", 0):
            result = test.run()
        self.assertEqual(result.end, loadtest.END_STOPPED)
        self.assertIn("start", calls)
        self.assertIn("stop", calls[calls.index("start"):], "건 뒤에도 멈춤이 갈래에 닿는다")

    def test_a_real_short_run_with_thread_lanes(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        config = config_module.AppConfig(settings=settings(), accounts=[
            config_module.Account(name="a", path=str(self.root))])
        steps = [loadtest.BASE_STEP, loadtest.Step("1x2", 1, 2, ("day",))]
        meter = SimpleNamespace(prime=lambda: None, sample=lambda: sample(ours=20.0))
        with patch.object(loadtest, "plan_steps", lambda *a, **k: steps):
            test = loadtest.LoadTest(Path(folder.name), config, step_seconds=1, meter=meter,
                                     lanes_factory=loadtest.ThreadLanes, scan_running=lambda: False,
                                     rest_seconds=0, sample_seconds=0.2)
            result = test.run()
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertEqual(result.steps[0].key, "1x2")
        self.assertGreater(result.steps[0].items, 0)
        self.assertTrue(loadtest.result_path(Path(folder.name)).is_file())


class FeedbackBandTests(unittest.TestCase):
    def setUp(self):
        feedback.uninstall()
        feedback.forget_noted()
        self.addCleanup(feedback.uninstall)
        self.addCleanup(feedback.forget_noted)

    def test_the_code_is_a_band_now_again_at_the_end_and_in_the_report_file(self):
        stream = io.StringIO()
        feedback.install(stream=stream, tty=True, env={})
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        log = feedback.attach_log(Path(folder.name) / "feedback.log")
        self.addCleanup(feedback.detach_log)
        feedback.note_codes("★ 부하 시험 코드 ★", ["SM T1209.9 A32-3-40-p1", "SM T1209.9 1x8-2-3-4-5-6-7-oo"])
        self.assertIn("▶▶  SM T1209.9 A32-3-40-p1  ◀◀", stream.getvalue())
        feedback._goodbye()
        self.assertEqual(stream.getvalue().count("▶▶  SM T1209.9 A32-3-40-p1  ◀◀"), 2)
        log.close()
        self.assertIn("SM T1209.9 1x8", (Path(folder.name) / "feedback.log").read_text(encoding="utf-8"))


class CommandTests(unittest.TestCase):
    def test_only_the_admin_runs_a_load_test(self):
        import smvwp_cli

        args = SimpleNamespace(command="loadtest")
        self.assertEqual(smvwp_cli._admin_only_what(args), "부하 시험을 걸")

    def test_the_terminal_command_prints_picks_and_the_band(self):
        import smvwp_cli

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        data_dir = Path(folder.name)
        config_module.save_config(data_dir, config_module.AppConfig(settings=settings(), accounts=[]))
        result = finished_result()
        result.spec = big_server().to_dict()

        class Fake:
            def __init__(self, *args, on_event=None, **kwargs):
                self.on_event = on_event

            def run(self):
                self.on_event("plan", {"steps": loadtest.plan_steps(settings(), 1), "seconds": 300,
                                       "result": result})
                return result

            def request_stop(self):
                pass

        out = io.StringIO()
        with patch.object(loadtest, "LoadTest", Fake), patch.object(feedback, "active", lambda: False), \
                contextlib.redirect_stdout(out):
            code = smvwp_cli.command_loadtest(SimpleNamespace(data_dir=str(data_dir), seconds=40))
        said = out.getvalue()
        self.assertEqual(code, 0, said)
        self.assertIn("낮: 1x8 - 낮 동시 볼륨 1 · 낮 계정 안 스레드 8 · 초당 2.3천 항목", said)
        self.assertIn("밤: 2x16 - 평일 밤 동시 볼륨 2 · 계정 안 동시 작업 16", said)
        self.assertIn("주말 · 공휴일: 2x16 (밤과 같은 기준) - 주말 밤 동시 볼륨 2 · 계정 안 동시 작업 16", said)
        self.assertIn("우리 CPU 230% (서버 논리 CPU 80개의 2.9%)", said)
        self.assertIn("▶▶  SM T", said)
        self.assertIn("과부하라 더 센 단계는 건너뜀", said)
        self.assertIn("이 장비: CPU Xeon Gold 6248R 2소켓 · 물리 40코어 · 논리 80", said)
        self.assertIn("H2-40-80-Xeon_Gold_6248R", said)


if __name__ == "__main__":
    unittest.main()
