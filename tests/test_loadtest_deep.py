"""깊은 시험과 그 김에 바꾼 판정 (`smvwp.loadtest`) - 2026-12-13 사용자 "낮에 더 세게 돌릴 수 있도록
부하 세기에서 면밀히 검토해 줘. 오래 걸려도 좋으니 스캔 세기를 다양하게, 부하도 훨씬 세게 줘 보고".

- 깊은 시험: 볼륨 갈래 x 스레드 8 · 16 · 32 격자, 두 번 재서 합치기, 끝에 한계 찾기(설정 밖).
- 쉬는 동안 잰 '바로 앞 바탕' 과 견주기 (긴 시험 동안 남의 일이 바뀌어도).
- 비상 멈춤 - 표본 둘이 잇달아 과부하면 단계 끝을 기다리지 않는다.
- 이 장비 안 NFS 줄(q), 서버의 25%(u), load > 논리 CPU(l).
"""

import contextlib
import io
import tempfile
from datetime import datetime
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import feedback, loadtest
from tests.test_loadtest import (FakeLanes, FakeMeter, World, big_server, finished_result, run_test, sample,
                                 settings)


class OpsMeter(FakeMeter):
    """op 무게(`rtt_ops`)도 내는 가짜 - 쉬는 동안(갈래 없음)에도 남의 op 가 오간다."""

    def __init__(self, world, ops=500, quiet_rtt=None, queue=None):
        super().__init__(world)
        self.ops = ops
        self.quiet_rtt = quiet_rtt
        self.queue = queue

    def sample(self):
        body = super().sample()
        body["rtt_ops"] = self.ops
        if self.world.lanes == 0 and self.quiet_rtt is not None:
            body["rtt"] = self.quiet_rtt
        if self.queue is not None:
            body["queue"] = self.queue(self.world)
            body["queue_ops"] = self.ops
        return body


def deep_test(world, data_dir, meter=None, on_event=None, groups=None, **kwargs):
    config = config_module.AppConfig(settings=settings(), accounts=[])
    made = []

    def lanes_factory(count):
        made.append(FakeLanes(world))
        return made[-1]

    test = loadtest.LoadTest(
        data_dir, config, step_seconds=20, on_event=on_event, meter=meter or FakeMeter(world),
        lanes_factory=lanes_factory, scan_running=lambda: world.scan,
        lister=lambda path: [f"{path}/{n}" for n in range(20)] if path.count("/") < 2 else [],
        clock=world.clock, wait=world.wait, deep=True,
        groups=[["/a"], ["/b"], ["/c"]] if groups is None else groups, **kwargs)
    return test, test.run(), made


class PlanTests(unittest.TestCase):
    def test_the_deep_plan_adds_every_volume_lane_with_8_16_32_threads(self):
        quick = [step.key for step in loadtest.plan_steps(settings(), volumes=7)]
        deep = loadtest.plan_steps(settings(), volumes=7, deep=True)
        keys = [step.key for step in deep]
        for lanes in (2, 4, 7):
            for workers in (8, 16, 32):
                self.assertIn(f"{lanes}x{workers}", keys)
        self.assertTrue(set(quick) <= set(keys))                   # 빠른 시험의 세기는 모두 그대로
        self.assertNotIn("8x8", keys)                              # 볼륨 수(7)를 넘는 갈래는 격자에 없다
        requests = [step.requests for step in deep]
        self.assertEqual(requests, sorted(requests))               # 약한 것부터
        self.assertIn("grid", next(step for step in deep if step.key == "7x32").names)

    def test_the_limit_probe_goes_two_three_four_times_the_volumes_up_to_32_processes(self):
        self.assertEqual(loadtest.limit_counts(7), [14, 21, 28])
        self.assertEqual(loadtest.limit_counts(16), [32])
        self.assertEqual(loadtest.limit_counts(32), [])
        self.assertEqual(loadtest.limit_counts(1), [2, 3, 4])

    def test_the_estimate_counts_both_rounds_and_the_longer_rest(self):
        steps = loadtest.plan_steps(settings(), volumes=1)
        loaded = len(steps) - 1
        self.assertEqual(loadtest.estimate_seconds(steps, 90, extra=3, rest_seconds=30, rounds=2),
                         45 + (loaded * 2 + 3) * (90 + 30))


class QuietTests(unittest.TestCase):
    """r · q · d 는 시험 첫 바탕이 아니라 그 단계 바로 앞 쉼과 견준다 - 한 시간짜리 시험 동안 남의 일이
    늘면 첫 바탕과 견준 왕복은 우리 탓이 아닌 것까지 'r' 로 친다."""

    def summarize(self, quiet_rtt, quiet_ops, step_rtt=4.0):
        base = loadtest.summarize_step(loadtest.BASE_STEP, [sample(rtt=1.0, rtt_ops=400)], [], settings())
        quiet = loadtest.summarize_step(loadtest.BASE_STEP, [sample(rtt=quiet_rtt, rtt_ops=quiet_ops)] * 3, [],
                                        settings())
        step = loadtest.Step("4x8", 4, 8, ("grid",))
        return loadtest.summarize_step(step, [sample(rtt=step_rtt, rtt_ops=5000)],
                                       [loadtest.LaneResult(items=1000, seconds=1.0)], settings(),
                                       baseline=base, quiet=quiet)

    def test_a_busier_rest_right_before_is_what_the_step_is_held_to(self):
        result = self.summarize(quiet_rtt=3.0, quiet_ops=300)
        self.assertEqual((result.ref, result.ref_rtt), ("quiet", 3.0))
        self.assertNotIn("r", result.problems)          # 4ms 는 바로 앞 3ms 의 2배 · +1ms 안
        self.assertTrue(loadtest.day_fits(result))

    def test_a_rest_with_too_few_ops_falls_back_to_the_first_baseline(self):
        result = self.summarize(quiet_rtt=3.0, quiet_ops=10)
        self.assertEqual((result.ref, result.ref_rtt), ("base", 1.0))
        self.assertIn("r", result.problems)              # 첫 바탕 1ms 의 2배 넘게

    def test_the_run_measures_the_rest_and_holds_each_step_to_it(self):
        world = World()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        _test, result, _made = run_test(world, Path(folder.name), meter=OpsMeter(world, quiet_rtt=1.2))
        by_key = {step.key: step for step in result.steps}
        self.assertEqual(by_key["1x8"].ref, "quiet")
        self.assertEqual(by_key["1x8"].ref_rtt, 1.2)
        self.assertGreater(by_key["1x8"].ops, 0)


class QueueAndLoadTests(unittest.TestCase):
    def test_requests_queueing_inside_this_machine_keep_a_strength_out_of_the_day(self):
        base = loadtest.summarize_step(loadtest.BASE_STEP, [sample(queue=0.02, queue_ops=400)], [], settings())
        step = loadtest.Step("7x32", 7, 32, ("grid",))
        result = loadtest.summarize_step(
            step, [sample(queue=2.5, queue_ops=9000, load1=40.0), sample(queue=1.5, queue_ops=1000, load1=36.0)],
            [loadtest.LaneResult(items=1000, seconds=1.0)], settings(), baseline=base)
        self.assertAlmostEqual(result.queue, 2.4)        # op 무게 평균
        self.assertEqual(result.load, 38.0)
        self.assertIn("q", result.problems)
        self.assertIn("l", result.problems)              # load 38 > 논리 CPU 32 - top 에서 바빠 보임
        self.assertFalse(loadtest.day_fits(result))

    def test_the_meter_reads_the_queue_on_our_account_mounts(self):
        from smvwp import nfsstat, paths, procstat, scan_now
        from tests.test_server_samples import mount

        deltas = {"/proj/abc": mount("/proj/abc", ops=30000, rtt=1.7, queue=0.5),
                  "/proj/efg": mount("/proj/efg", ops=10000, rtt=1.0, queue=2.5),
                  "/home/bob": mount("/home/bob", ops=1, rtt=31000.0, queue=9999.0)}
        meter = loadtest.Meter(account_paths=["/proj/abc/u1", "/proj/efg/u2"])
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
                patch.object(paths, "account_mount_points", return_value={"/proj/abc", "/proj/efg"}):
            meter.prime()
            meter._before = (-3.0,) + meter._before[1:]
            found = meter.sample()
        self.assertAlmostEqual(found["queue"], 1.0)      # (0.5 x 3만 + 2.5 x 1만) / 4만 - 남 마운트는 빼고
        self.assertEqual(found["queue_ops"], 40000)


class BrakeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name)

    def test_two_overloaded_samples_in_a_row_stop_the_step_at_once(self):
        world = World(busy_at=16)
        _test, result, made = run_test(world, self.data_dir, meter=OpsMeter(world))
        braked = result.steps[-1]
        self.assertEqual(braked.key, "1x16")
        self.assertTrue(braked.braked)
        self.assertIn("h", braked.problems)
        self.assertEqual((braked.day, braked.night), ("busy", "busy"))
        self.assertLess(braked.seconds, 10.0)            # 20초 단계를 6초 만에 (예전 코드는 끝까지)
        self.assertTrue(made[0].stopped)
        self.assertEqual(result.end, loadtest.END_BUSY)
        self.assertEqual(result.skipped, ["2x8", "1x32"])

    def test_a_slow_op_among_few_does_not_brake(self):
        """op 두셋이 지나간 표본의 느린 왕복 하나로는 멈추지 않는다 (2026-12-10 'NFS 왕복 1032ms')."""

        world = World(busy_at=16)
        _test, result, _made = run_test(world, self.data_dir, meter=OpsMeter(world, ops=3))
        step = next(item for item in result.steps if item.key == "1x16")
        self.assertFalse(step.braked)
        self.assertGreaterEqual(step.seconds, 18.0)
        self.assertEqual(step.night, "busy")             # 단계 평균으로는 여전히 과부하 - 더 센 것은 안 건다


class MergeTests(unittest.TestCase):
    def step(self, rate, rtt, problems="", day="ok", ours=200.0, rank=2):
        return loadtest.StepResult(key="4x8", lanes=4, workers=8, names=["day", "grid"], rate=rate, rtt=rtt,
                                   ours=ours, rank=rank, day=day, night="ok", problems=problems, samples=10,
                                   seconds=30.0, items=int(rate * 30), files=100, kb=1000, cpu_count=32,
                                   rates=[rate], rtts=[rtt])

    def test_speed_is_averaged_and_what_others_feel_takes_the_worse_round(self):
        merged = loadtest.merge_rounds(self.step(40000, 1.2), self.step(48000, 1.9, problems="r", ours=260,
                                                                         rank=1))
        self.assertEqual(merged.rate, 44000)
        self.assertEqual(merged.rtt, 1.9)
        self.assertEqual(merged.ours, 260)
        self.assertEqual(merged.rank, 1)
        self.assertEqual(merged.rounds, 2)
        self.assertEqual(merged.rates, [40000, 48000])
        self.assertEqual(merged.rtts, [1.2, 1.9])
        self.assertEqual((merged.files, merged.samples), (200, 20))
        self.assertIn("r", merged.problems)
        self.assertIn("v", merged.problems)              # 낮 판정이 갈렸다
        self.assertFalse(loadtest.day_fits(merged))       # 두 번 다 괜찮아야 낮

    def test_rounds_far_apart_in_speed_are_flagged(self):
        merged = loadtest.merge_rounds(self.step(30000, 1.0), self.step(60000, 1.0))
        self.assertEqual(merged.problems, "v")
        same = loadtest.merge_rounds(self.step(40000, 1.0), self.step(44000, 1.1))
        self.assertEqual(same.problems, "")


class DeepRunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name)

    def test_the_grid_twice_then_the_limit_probe_and_picks_only_from_settings(self):
        world = World()
        events = []
        _test, result, made = deep_test(world, self.data_dir, on_event=lambda kind, payload: events.append(
            (kind, payload)))
        self.assertTrue(result.deep)
        self.assertEqual(result.rounds, 2)
        self.assertEqual(result.end, loadtest.END_DONE)
        self.assertEqual(made[0].warmed, 12)                     # 한계 찾기의 12 갈래까지 미리
        limit = [step for step in result.steps if step.limit]
        self.assertEqual([step.key for step in limit], ["6x8", "9x8", "12x8"])
        self.assertTrue(all("z" in step.problems and step.rounds == 1 for step in limit))
        grid = [step for step in result.steps if not step.limit]
        self.assertIn("3x32", [step.key for step in grid])
        self.assertTrue(all(step.rounds == 2 and len(step.rates) == 2 for step in grid))
        self.assertEqual(len(result.raw), 2 * len(grid) + len(limit))
        self.assertEqual({item.round for item in result.raw}, {1, 2})
        rounds = [payload for kind, payload in events if kind == "round"]
        self.assertEqual(len(rounds), 1)
        self.assertEqual(len(rounds[0]["steps"]), len(grid))
        self.assertEqual([payload["step"].key for kind, payload in events if kind == "added"],
                         ["6x8", "9x8", "12x8"])
        # 낮은 왕복이 바탕의 2배 안(동시 16 까지), 밤은 격자에서 - 한계 찾기는 더 빨라도 고르지 않는다
        self.assertEqual((result.day, result.night), ("2x8", "3x8"))
        first = result.code_lines(version_code="1213.4")[0]
        self.assertRegex(first, r" A\d+-3-20-p1-g2-t[1-7]\d\d ")
        said = "\n".join(loadtest.decode_code(" ".join(result.code_lines(version_code="1213.4"))))
        self.assertIn("깊은 시험 (2번씩 재서 합침, 한계 찾기)", said)
        self.assertIn("설정으로는 못 쓰는 세기", said)
        self.assertNotIn(": ?", said)
        saved = loadtest.load_last(self.data_dir)
        self.assertEqual(len(saved.raw), len(result.raw))
        self.assertEqual(saved.code_lines(version_code="1213.4"), result.code_lines(version_code="1213.4"))

    def test_an_overload_in_the_second_round_stops_it_and_skips_the_limit_probe(self):
        world = World()

        def on_event(kind, payload):
            if kind == "round":
                world.busy_at = 16          # 둘째 바퀴 동안 남의 일이 늘었다

        _test, result, _made = deep_test(world, self.data_dir, on_event=on_event)
        by_key = {step.key: step for step in result.steps}
        self.assertEqual(result.end, loadtest.END_BUSY)
        self.assertEqual(by_key["1x16"].night, "busy")            # 합친 줄은 나쁜 쪽
        self.assertEqual(by_key["1x16"].rounds, 2)
        self.assertEqual(by_key["2x8"].rounds, 1)                  # 더 센 것은 다시 재지 않았다
        self.assertFalse(any(step.limit for step in result.steps))
        self.assertNotEqual(result.night, "1x16")

    def test_a_stop_in_the_second_round_keeps_the_first_rounds_values(self):
        world = World()
        holder = {}

        def on_event(kind, payload):
            if kind == "round":
                holder["round"] = True
            if holder.get("round") and kind == "sample" and payload.get("key") == "1x8":
                holder["test"].request_stop()

        config = config_module.AppConfig(settings=settings(), accounts=[])
        test = loadtest.LoadTest(
            self.data_dir, config, step_seconds=20, on_event=on_event, meter=FakeMeter(world),
            lanes_factory=lambda count: FakeLanes(world), scan_running=lambda: False,
            lister=lambda path: [f"{path}/{n}" for n in range(20)] if path.count("/") < 2 else [],
            clock=world.clock, wait=world.wait, deep=True, groups=[["/a"], ["/b"], ["/c"]])
        holder["test"] = test
        result = test.run()
        by_key = {step.key: step for step in result.steps}
        self.assertEqual(result.end, loadtest.END_STOPPED)
        self.assertEqual(by_key["1x8"].rounds, 1)                  # 끊긴 둘째 바퀴는 합치지 않는다
        self.assertFalse(by_key["1x8"].cut)
        self.assertEqual(by_key["1x4"].rounds, 2)


class CodeTests(unittest.TestCase):
    def test_new_fields_ride_at_the_end_and_old_results_read_the_same(self):
        step = loadtest.StepResult(key="4x8", lanes=4, workers=8, rate=47900.0, ours=255.0, rank=1, share=34.0,
                                   rtt=1.5, blocked=0.2, queue=0.04, load=21.0, ref_rtt=0.6, day="ok",
                                   night="ok", problems="tv", rounds=2)
        self.assertEqual(loadtest.step_fields(step), "4x8-47.9-255-1-34-1.5-0.2-0.04-21-0.6")
        old = finished_result().steps[0]
        self.assertEqual(loadtest.step_fields(old), "1x8-2.3-85-2-40-3.1-0")
        said = "\n".join(loadtest.decode_code("SM T1213.4 4x8-47.9-255-1-34-1.5-0.2-0.04-21-0.6-ootv", cpus=32))
        for words in ("4갈래 x 8스레드", "초당 47.9천 항목", "이 장비 안 NFS 줄 0.04ms", "load 21 (논리 CPU 32개)",
                      "견준 바탕 왕복 0.6ms", "낮 여유 · 밤 여유", "두 번 잰 값이 크게 다름"):
            self.assertIn(words, said)

    def test_the_head_tells_a_deep_test_and_the_baselines_queue_and_load(self):
        result = finished_result()
        result.deep, result.rounds = True, 2
        result.baseline.queue, result.baseline.load = 0.03, 9.4
        first = result.code_lines(version_code="1213.4")[0]
        self.assertIn(" A32-3-40-p1-g2 B3-1.2-0-1-0.03-9 ", first)
        said = "\n".join(feedback.decode(first, {}))
        self.assertIn("깊은 시험", said)
        self.assertIn("이 장비 안 NFS 줄 0.03ms · load 9", said)
        self.assertNotIn(": ?", said)

    def test_the_head_tells_when_the_test_ran_so_a_daytime_test_is_known(self):
        result = finished_result()
        result.started_at = "2026-12-14T05:30:00+00:00"      # 서울 14시 30분, 월요일
        with patch.object(loadtest, "started_local", lambda text: datetime(2026, 12, 14, 14, 30)):
            first = result.code_lines(version_code="1213.4")[0]
        self.assertIn(" A32-3-40-p1-t114 ", first)
        said = "\n".join(loadtest.decode_code(first))
        self.assertIn("월요일 14시에 걸음 (낮)", said)
        self.assertIn("토요일 23시에 걸음 (밤 · 주말)", "\n".join(loadtest.decode_code("SM T1213.4 A32-7-90-p1-g2-t623")))
        self.assertIsNone(loadtest.started_local(""))
        self.assertIsNotNone(loadtest.started_local("2026-12-14T05:30:00+00:00"))

    def test_real_codes_from_before_still_read(self):
        """실기 T1211.2 (2026-12-11) - 새 칸이 없던 코드도 예전처럼 풀린다."""

        code = ("SM T1211.2 A32-7-90-p1 B15-0.6-1.3-13 D1x8-13.9-80-1-15-0.6-1.3 N7x16-104-673-1-45-6.5-0.3 "
                "S4x8-7x16-7x16-0.3-1-1 Rc-8-8 SM T1211.2 1x4-6.2-39-2-9-0.5-1-oo 4x8-47.9-255-1-34-1.5-0.2-oock")
        said = "\n".join(loadtest.decode_code(code))
        self.assertIn("4갈래 x 8스레드 - 초당 47.9천 항목", said)
        self.assertIn("우리 CPU 가 코어 하나(top 100%)를 넘음", said)
        self.assertNotIn(": ?", said)
        self.assertNotIn("이 장비 안 NFS 줄", said)


class CommandTests(unittest.TestCase):
    def test_deep_from_the_terminal(self):
        import smvwp_cli

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        data_dir = Path(folder.name)
        config_module.save_config(data_dir, config_module.AppConfig(settings=settings(), accounts=[]))
        result = finished_result()
        result.spec = big_server().to_dict()
        told = {}

        class Fake:
            def __init__(self, *args, on_event=None, step_seconds=None, deep=False, **kwargs):
                self.on_event = on_event
                told.update(seconds=step_seconds, deep=deep)

            def run(self):
                self.on_event("plan", {"steps": loadtest.plan_steps(settings(), 3, deep=True), "seconds": 3600,
                                       "extra": 3, "result": result})
                self.on_event("round", {"round": 2, "steps": [loadtest.Step("1x8", 1, 8)], "index": 9})
                self.on_event("added", {"step": loadtest.Step("6x8", 6, 8, ("limit",)), "index": 10})
                return result

            def request_stop(self):
                pass

        out = io.StringIO()
        with patch.object(loadtest, "LoadTest", Fake), patch.object(feedback, "active", lambda: False), \
                contextlib.redirect_stdout(out):
            code = smvwp_cli.command_loadtest(SimpleNamespace(data_dir=str(data_dir), seconds=None, deep=True))
        said = out.getvalue()
        self.assertEqual(code, 0, said)
        self.assertEqual(told, {"seconds": 90, "deep": True})
        self.assertIn("깊은 시험 - ", said)
        self.assertIn("두 번씩 재서 합침 · 끝에 한계 찾기 3단계까지", said)
        self.assertIn("둘째 바퀴 - 첫 바퀴에서 괜찮던 1단계를 한 번 더", said)
        self.assertIn("한계 찾기 - 6x8", said)

    def test_the_parser_takes_deep(self):
        import smvwp_cli

        args = smvwp_cli.build_parser().parse_args(["loadtest", "--deep"])
        self.assertTrue(args.deep)
        self.assertIsNone(args.seconds)


if __name__ == "__main__":
    unittest.main()
