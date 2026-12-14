"""Exercise motion entry, direction changes and disconnects without USB."""
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import keyboard_crawl_pi as pi


class KeyboardTests(unittest.TestCase):
    def test_pc_retry_and_release_between_polls(self):
        import keyboard_crawl as pc
        with patch.object(pc.socket, "socket") as factory, patch.object(pc.time, "perf_counter") as clock:
            link = pc.KeyDatagrams("127.0.0.1", 1234)
            sock = factory.return_value
            def sample(t, key, seq=None):
                clock.return_value = t
                events = [] if seq is None else [pi.packet(link.secret, f"poll {seq}")]
                sock.recv.side_effect = events + [BlockingIOError()]
                link.pump(key)
            sample(1., "w", 1)
            sample(1.015, "w")
            sample(1.05, "w", 2)
            sample(1.055, "idle")
            sample(1.06, "w")
            sample(1.10, "w", 3)
            sample(1.15, "w", 4)
            sample(1.20, "w", 5)
            sample(1.21, "idle")
            sample(1.25, "s", 6)
            packets = [pi.unpack(link.secret, c.args[0]) for c in sock.send.call_args_list]
            keys = [p.split() for p in packets if p.startswith("key ")]
            self.assertEqual(keys[0], keys[1])
            self.assertEqual([k[-1] for k in keys], ["w", "w", "w", "idle", "idle", "idle", "s"])

    def test_datagrams_survive_loss_reordering_and_reject_invalid_packets(self):
        sock = Mock()
        secret = b"k" * 32
        with patch.object(pi.time, "perf_counter") as clock, patch.object(pi, "status"):
            clock.return_value = 1.
            link = pi.DatagramLink(pi.Queue(), sock, secret)
            def tick(t, *packets):
                clock.return_value = t
                sock.recv.side_effect = [*packets, BlockingIOError()]
                return link()
            def reply(seq, key="w", revision=1):
                return pi.packet(secret, f"key {seq} {revision} {key}")
            self.assertIsNone(tick(1.))
            self.assertEqual(tick(1.01, reply(1)), "w")
            for i in range(1, 5):
                self.assertEqual(tick(1 + .05*i), "w")
            self.assertEqual(tick(1.21, reply(5)), "w")
            self.assertEqual(tick(1.25, reply(3, "s"), reply(5, "s")), "w")
            self.assertEqual(tick(1.26, pi.packet(b"x"*32, "key 6 2 s")), "w")
            self.assertEqual(tick(1.27, reply(6, "idle", 2)), "idle")
            link.replies.put(None)
            self.assertEqual(tick(1.28), "quit")

    def test_datagram_timeout_and_dropped_release_after_arm(self):
        for missed_release in (False, True):
            with patch.object(pi.time, "perf_counter") as clock, patch.object(pi, "status"):
                sock = Mock()
                secret = b"k" * 32
                clock.return_value = 2.
                link = pi.DatagramLink(pi.Queue(), sock, secret)
                sock.recv.side_effect = [BlockingIOError(), pi.packet(secret, "key 1 1 w"),
                                         BlockingIOError(), BlockingIOError(), pi.packet(secret, "key 2 3 w")]
                self.assertIsNone(link())
                clock.return_value = 2.01
                self.assertEqual(link(), "w")
                link.require_fresh()
                clock.return_value = 2.05
                self.assertIsNone(link())
                clock.return_value = 2.06 if missed_release else 2.25
                with self.assertRaises(pi.LatePoll):
                    link()

    def test_keyboard_and_frame_clocks(self):
        replies = pi.Queue()
        link = pi.KeyboardLink(replies)
        receiver = Mock()
        receiver.arm.return_value = self.plans["w"][0]
        now = [10.]
        requests, frames = [], []

        def challenge(label, token, flush):
            requests.append(now[0])
            key = {1: "idle", 23: "idle", 24: "quit"}.get(len(requests), "w")
            replies.put(f"{token} {key}")

        def sleep(seconds):
            now[0] += seconds

        receiver.frame.side_effect = lambda values: frames.append(now[0])
        with patch.object(pi.time, "perf_counter", side_effect=lambda: now[0]), \
                patch.object(pi.time, "sleep", side_effect=sleep), \
                patch("builtins.print", side_effect=challenge), patch.object(pi, "status"):
            pi.serve(self.plans, link, receiver)
        self.assertAlmostEqual(requests[20] - requests[0], 1)
        self.assertEqual(len(frames), 100)
        self.assertAlmostEqual(frames[0] - requests[2], .01)
        self.assertAlmostEqual(frames[-1] - frames[0], .99)

    def test_cached_direction_expires_even_with_an_outstanding_poll(self):
        replies = pi.Queue()
        link = pi.KeyboardLink(replies)
        with patch.object(pi.time, "perf_counter", side_effect=[1, 1.01, 1.05, 1.24, 1.25]), \
                patch("builtins.print"):
            self.assertIsNone(link())
            replies.put(f"{link.token} w")
            for _ in range(3):
                self.assertEqual(link(), "w")
            with self.assertRaises(pi.LatePoll):
                link()

    def test_high_step(self):
        rows = {key: pi.cycle(key, 36) for key in pi.AXES}
        plans, _ = pi.hardware_plans(rows)
        for key in "ad":
            self.assertEqual(plans[key], self.plans[key])
        for key, sign in (("w", 1), ("s", -1)):
            self.assertEqual(len(plans[key]), 160)
            x, z = pi.NEUTRAL_FOOT
            for index, offset, lift in [(0, .018, 0), (20, 0, .015), (40, -.018, 0)]:
                row = rows[key][index]
                hip, knee = pi.inverse_kinematics(x + sign * offset, z - .005 + lift)
                self.assertAlmostEqual(row["rear_left_hip_pitch"], hip)
                self.assertAlmostEqual(row["rear_left_knee_pitch"], knee)
                self.assertLessEqual(abs(row["rear_left_hip_roll"]), .1)

    def test_benchmark_preview_only(self):
        plans, _ = pi.hardware_plans({k: pi.cycle(k, 38) for k in pi.AXES})
        for key in "ws":
            self.assertEqual(len(plans[key]), 160)
        with patch.object(sys, "argv", ["worker", "--stroke-mm", "38", "--supported"]), \
                patch.object(sys, "stderr"), self.assertRaises(SystemExit):
            pi.main()

    def test_feedback_and_late_ack(self):
        port = Mock()
        receiver = pi.Receiver(port, self.bounds)
        port.readline.side_effect = [b"LIVE,4,500,501,120,30,0,0,99\n", b"OK,FRAME\n"]
        receiver.frame(self.plans["w"][0])
        self.assertEqual(receiver.live_ids, {4})
        self.assertEqual(receiver.live_count, 1)
        port.readline.side_effect = [b"OK,FRAME\n"]
        with patch.object(pi.time, "perf_counter", side_effect=[0, .001, .051]), \
                self.assertRaisesRegex(TimeoutError, "Late FRAME"):
            receiver.frame(self.plans["w"][1])

    @classmethod
    def setUpClass(cls):
        cls.plans, cls.bounds = pi.hardware_plans({key: pi.cycle(key) for key in pi.AXES})

    def drive(self, keys, receiver):
        with patch.object(pi.time, "sleep"), patch.object(pi, "status"):
            pi.serve(self.plans, Mock(side_effect=keys), receiver)

    def test_longer_stroke_only_changes_forward_and_back(self):
        short, _ = pi.hardware_plans({key: pi.cycle(key, 8) for key in pi.AXES})
        for key in "ws":
            self.assertNotEqual(short[key], self.plans[key])
            self.assertEqual(pi.cycle(key), pi.cycle(key, 16))
            self.assertEqual(len(self.plans[key]), 4 * pi.HZ)
            self.assertEqual(len(pi.cycle(key, 12)), 6 * pi.HZ)
        for key in "ad":
            self.assertEqual(short[key], self.plans[key])
        with self.assertRaises(ValueError):
            pi.cycle("w", 13)

    def test_continuous_forward_stop_reverse(self):
        receiver = Mock()
        receiver.arm.side_effect = [self.plans[key][0] for key in "ws"]
        keys = []
        expected = []
        for key in "ws":
            frames = self.plans[key]
            keys.extend(["idle"] + [key] * (2 * len(frames) + 2))
            expected.extend(frames * 2 + frames[:1])
        self.drive(keys + ["idle", "quit"], receiver)
        self.assertEqual([c.args[0] for c in receiver.frame.call_args_list], expected)
        self.assertEqual(receiver.arm.call_count, 2)

    def test_directions_and_release(self):
        receiver = Mock()
        receiver.arm.side_effect = [self.plans[key][0] for key in "wsad"]
        keys = ["w"]  # already held at startup
        for key in "wsad":
            keys.extend(["idle", key, key, key])
        self.drive(keys + ["idle", "quit"], receiver)
        self.assertEqual(receiver.arm.call_count, 4)
        self.assertEqual([c.args[0] for c in receiver.frame.call_args_list],
                         [frame for key in "wsad" for frame in self.plans[key][:2]])
        events = [call[0] for call in receiver.method_calls]
        self.assertEqual(events[:16], ["arm", "frame", "frame", "stop"] * 4)

    def test_direction_change_requires_release(self):
        receiver = Mock()
        self.drive(["idle", "w", "d", "d", "quit"], receiver)
        receiver.arm.assert_called_once()
        receiver.frame.assert_not_called()

    def test_disconnect_during_approach(self):
        receiver = Mock()
        target = self.plans["a"][0]
        receiver.arm.return_value = tuple(v + 30 for v in target)
        with self.assertRaises(TimeoutError):
            self.drive(["idle", "a", "a", TimeoutError()], receiver)
        receiver.frame.assert_called_once_with(tuple(v + 26 for v in target))
        receiver.stop.assert_called_once()

    def test_receiver_fault_stops_and_confirms_release(self):
        port = Mock()
        starts = self.plans["s"][0]
        replies = [f"STARTPOS,{i},{v}\n".encode() for i, v in enumerate(starts, 1)]
        port.readline.side_effect = replies + [b"ARMED\n", b"ERR,FEEDBACK,2\n",
                                               b"STOPPED,RELEASE_VERIFIED\n"]
        with self.assertRaisesRegex(RuntimeError, "ERR,FEEDBACK"):
            self.drive(["idle", "s", "s"], pi.Receiver(port, self.bounds))
        writes = [call.args[0] for call in port.write.call_args_list]
        self.assertEqual(writes[0], b"ARM\n")
        self.assertTrue(writes[1].startswith(b"FRAME,"))
        self.assertEqual(writes[2:], [b"STOP\n"])

    def test_timeout_requires_reset_and_fresh_direction(self):
        receiver = Mock()
        receiver.arm.side_effect = [self.plans[k][0] for k in "ws"]
        self.drive(["idle", "w", "w", pi.LatePoll(), "w", "w", "idle", "w",
                    "idle", "reset", "s", "idle", "s", "s", "quit"], receiver)
        self.assertEqual([c[0] for c in receiver.mock_calls],
                         ["arm", "frame", "stop", "arm", "frame", "stop", "stop"])
        receiver.frame.assert_called_with(self.plans["s"][0])

    def test_release_failure_blocks_reset(self):
        receiver = Mock()
        receiver.stop.side_effect = RuntimeError("Release unconfirmed")
        with self.assertRaisesRegex(RuntimeError, "Release unconfirmed"):
            self.drive(["idle", "w", pi.LatePoll(), "idle", "reset", "idle", "s"], receiver)
        receiver.arm.assert_called_once()
        receiver.frame.assert_not_called()

    def test_late_reply_is_discarded(self):
        with subprocess.Popen([sys.executable, "-u", pi.__file__], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as worker:
            token = worker.stdout.readline().split()[1]
            time.sleep(pi.LEASE + .1)
            for key in [b"w", b"w", b"idle", b"w", b"idle", b"reset", b"idle", b"s"]:
                worker.stdin.write(token + b" " + key + b"\n")
                worker.stdin.flush()
                token = worker.stdout.readline().split()[1]
            worker.stdin.write(token + b" quit\n")
            worker.stdin.flush()
            self.assertEqual(worker.wait(timeout=4), 0)
            log = worker.stderr.read()
            self.assertIn(b"timed out", log)
            self.assertNotIn(b"Forward", log)
            self.assertIn(b"Reset complete", log)
            self.assertIn(b"Back | preview", log)

    def test_link_rejects_stale_and_missing_replies(self):
        for reply, error in [(b"previous w\n", b"Stale"), (None, b"timed out")]:
            with self.subTest(reply=reply), subprocess.Popen(
                [sys.executable, "-u", pi.__file__], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE
            ) as worker:
                self.assertTrue(worker.stdout.readline().startswith(b"KEY? "))
                if reply:
                    worker.stdin.write(reply)
                    worker.stdin.flush()
                self.assertNotEqual(worker.wait(timeout=4), 0)
                self.assertIn(error, worker.stderr.read())


if __name__ == "__main__":
    unittest.main()
