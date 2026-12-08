"""이 장비의 사양 (`smvwp.server_spec`) - 2026-12-09 "우리 서버의 전체 사양을 체크해서 피드백 코드에도
같이 - 이 부하가 어느 정도의 부하인지 감이 오게".

가짜 `/proc` · `/sys` · `/etc` 를 임시 폴더에 만들어 읽힌다 (리눅스가 아니어도 같은 답).
"""

import os
import tempfile
import unittest
from pathlib import Path

from smvwp import server_spec

CPUINFO = """\
processor\t: {n}
vendor_id\t: GenuineIntel
model name\t: Intel(R) Xeon(R) Gold 6248R CPU @ 3.00GHz
cpu MHz\t\t: 1200.000
physical id\t: {socket}
core id\t\t: {core}
flags\t\t: fpu vme hypervisor lahf_lm

"""


def make_root(base: Path) -> Path:
    def write(relative: str, text: str) -> None:
        path = base / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    # 2소켓 x 2코어 x 하이퍼스레딩 = 논리 8
    blocks = []
    n = 0
    for socket in (0, 1):
        for core in (0, 1):
            for _thread in (0, 1):
                blocks.append(CPUINFO.format(n=n, socket=socket, core=core))
                n += 1
    write("proc/cpuinfo", "".join(blocks))
    write("proc/meminfo", "MemTotal:       402653184 kB\nMemFree:  1000 kB\nSwapTotal:       16777216 kB\n")
    write("etc/os-release", 'NAME="Red Hat Enterprise Linux"\nID="rhel"\nVERSION_ID="8.1"\n')
    write("proc/sys/kernel/osrelease", "4.18.0-147.el8.x86_64\n")
    write("sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq", "3900000\n")
    write("sys/class/dmi/id/sys_vendor", "VMware, Inc.\n")
    write("sys/class/net/lo/operstate", "unknown\n")
    write("sys/class/net/eth0/operstate", "up\n")
    write("sys/class/net/eth0/speed", "10000\n")
    write("sys/class/net/eth1/operstate", "up\n")
    write("sys/class/net/eth1/speed", "-1\n")
    write("sys/class/net/eth2/operstate", "down\n")
    write("sys/class/net/eth2/speed", "25000\n")
    write("proc/mounts", "\n".join([
        "/dev/sda1 / xfs rw,relatime 0 0",
        "filer1:/vol/cae /user/cae nfs rw,vers=3,rsize=1048576,wsize=1048576,proto=tcp,hard 0 0",
        "filer2:/vol/fea /user/fea nfs4 rw,vers=4.1,rsize=65536,proto=tcp,nconnect=4 0 0",
        "filer3:/vol/etc /user/etc nfs rw,vers=3,proto=tcp 0 0",
    ]) + "\n")
    return base


class ReadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = make_root(Path(folder.name))

    def spec(self):
        return server_spec.read(["/user/cae/a", "/user/cae/b", "/user/fea/x", "/home/local"], root=self.root)

    def test_cpu_memory_os_and_whether_it_is_a_vm(self):
        spec = self.spec()
        self.assertEqual((spec.sockets, spec.cores, spec.threads), (2, 4, 8))
        self.assertEqual(spec.model, "Intel(R) Xeon(R) Gold 6248R CPU @ 3.00GHz")
        self.assertEqual(spec.ghz, 3.9)                     # 최고 클럭이 이름의 @ 보다 먼저
        self.assertEqual((spec.memory_gb, spec.swap_gb), (384.0, 16.0))
        self.assertEqual(spec.os_name, "rhel8.1")
        self.assertEqual(spec.kernel, "4.18.0-147.el8.x86_64")
        self.assertTrue(spec.virtual)
        self.assertEqual(spec.vendor, "VMware, Inc.")

    def test_only_the_nfs_mounts_under_the_accounts_and_the_fastest_link_that_is_up(self):
        spec = self.spec()
        self.assertEqual(spec.nfs_mounts, 2)                # /user/etc 에는 계정이 없다, / 는 NFS 아님
        self.assertEqual(spec.nfs_versions, ["3", "4.1"])
        self.assertEqual(spec.nfs_protos, ["tcp"])
        self.assertEqual(spec.rsize_kb, 64)                 # 가장 작은 것
        self.assertEqual(spec.nconnect, 4)                  # 가장 큰 것 (적지 않은 쪽은 1)
        self.assertEqual((spec.links, spec.link_mbps), (2, 10000))   # eth2 는 꺼짐, eth1 은 속도 모름

    def test_nothing_to_read_still_gives_what_python_knows(self):
        with tempfile.TemporaryDirectory() as empty:
            spec = server_spec.read(["/user/cae"], root=Path(empty))
        self.assertEqual(spec.threads, os.cpu_count())
        self.assertIsNone(spec.memory_gb)
        self.assertEqual(spec.nfs_mounts, 0)
        self.assertEqual(server_spec.code_fields(spec)[1], "F0-x-x-x-x-x-0")

    def test_the_result_file_keeps_it(self):
        spec = self.spec()
        self.assertEqual(server_spec.ServerSpec.from_dict(spec.to_dict()), spec)
        self.assertIsNone(server_spec.ServerSpec.from_dict(None))


class CodeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.spec = server_spec.read(["/user/cae/a", "/user/fea/x"], root=make_root(Path(folder.name)))

    def test_two_fields(self):
        self.assertEqual(server_spec.code_fields(self.spec), [
            "H2-4-8-Xeon_Gold_6248R-3.9-384-16-rhel8.1-4.18.0_147-v",
            "F2-3/4.1-tcp-64-4-10-2",
        ])

    def test_short_cpu_names_never_carry_the_field_dash(self):
        for name, code in (("Intel(R) Xeon(R) Gold 6248R CPU @ 3.00GHz", "Xeon_Gold_6248R"),
                           ("AMD EPYC 7763 64-Core Processor", "EPYC_7763"),
                           ("Intel(R) Xeon(R) CPU E5-2680 v4 @ 2.40GHz", "Xeon_E5_2680_v4"),
                           ("", "x")):
            self.assertEqual(server_spec.model_code(name), code)

    def test_fields_read_back(self):
        hardware, storage = server_spec.code_fields(self.spec)
        said = "\n".join(server_spec.decode_field("H", hardware[1:]) + server_spec.decode_field("F", storage[1:]))
        for words in ("CPU Xeon Gold 6248R", "2소켓", "물리 4코어", "논리 8개", "3.9GHz", "메모리 384GB",
                      "스왑 16GB", "rhel8.1", "커널 4.18.0-147", "가상 머신", "NFS 마운트 2개", "vers 3/4.1",
                      "rsize 64K", "nconnect 4", "가장 빠른 링크 10Gb (켜진 장치 2)"):
            self.assertIn(words, said)
        self.assertEqual(server_spec.threads_in(hardware[1:]), 8)
        self.assertEqual(server_spec.threads_in(hardware[1:].lower()), 8)
        self.assertIsNone(server_spec.decode_field("H", "2-4"))

    def test_our_cpu_as_a_share_of_the_whole_server(self):
        self.assertAlmostEqual(server_spec.machine_share(190, 80), 2.375)
        self.assertIsNone(server_spec.machine_share(190, None))
        self.assertIsNone(server_spec.machine_share(None, 80))

    def test_a_terminal_line(self):
        line = server_spec.text(self.spec)
        for words in ("Xeon Gold 6248R", "2소켓", "논리 8", "메모리 384GB", "rhel8.1", "가상 머신",
                      "NFS 2마운트 v3/4.1", "nconnect 4", "링크 10Gb"):
            self.assertIn(words, line)


if __name__ == "__main__":
    unittest.main()
