import hashlib, shutil, subprocess, sys
from pathlib import Path

root = Path(r"D:\code\ai\harness\plugins\cross-zone-development")
BEFORE = {
    "cross_zone/hapi.py": "f149d82d17f01b41a8cff7e9627a424aa1186390a10bbff75b179d50e1deae34",
    "cross_zone/controller.py": "9af672f0b76479130d5377c3eeac918d0c544407a6461666ab448b41514d6395",
    "tests/test_hapi_endpoint.py": "90f28dd270242d992eab1ac6c37b32faaf61b2970679a9c66682d6e7b77d7942",
    "tests/test_polling.py": "17a09d7f2a4cd9557b6bac922c9a4f1004e3e662d79f05cdac75f4c183e3271e",
}
read_lf = lambda p: p.read_bytes().replace(b"\r\n", b"\n").decode("utf-8")
sha = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()

texts = {k: read_lf(root / k) for k in BEFORE}
if all(sha(texts[k]) == BEFORE[k] for k in BEFORE):
    bak = root / ".cac" / "backup-urlerror-patch-20261217"
    for k in BEFORE:
        d = bak / k
        d.parent.mkdir(parents=True, exist_ok=True)
        if not d.exists():
            shutil.copy2(root / k, d)

    def rep(s, pairs):
        for a, b in pairs:
            assert s.count(a) == 1, f"anchor mismatch: {a[:40]!r}"
            s = s.replace(a, b, 1)
        return s

    texts["cross_zone/hapi.py"] = rep(texts["cross_zone/hapi.py"], [
        (
            "LOG = logging.getLogger(__name__)\n\n\nclass HapiError(RuntimeError):\n    def __init__(self, status=None):\n        self.status = status",
            "LOG = logging.getLogger(__name__)\nTRANSIENT_FAILURE_WARN_THRESHOLD = 3\n\n\nclass HapiError(RuntimeError):\n    def __init__(self, status=None, *, consecutive_failures=None):\n        self.status = status\n        self.consecutive_failures = consecutive_failures",
        ),
        (
            "        self.auth_lock = threading.Lock()\n        self.opener =",
            "        self.auth_lock = threading.Lock()\n        self.url_error_lock = threading.Lock()\n        self.consecutive_url_errors = {}\n        self.opener =",
        ),
        (
            "            response = self.opener.open(request, timeout=timeout or self.timeout)\n            LOG.debug(",
            "            response = self.opener.open(request, timeout=timeout or self.timeout)\n            with self.url_error_lock:\n                self.consecutive_url_errors.pop(route, None)\n            LOG.debug(",
        ),
        (
            "        except urllib.error.HTTPError as exc:\n            LOG.warning(",
            "        except urllib.error.HTTPError as exc:\n            with self.url_error_lock:\n                self.consecutive_url_errors.pop(route, None)\n            LOG.warning(",
        ),
        (
            '        except (OSError, urllib.error.URLError) as exc:\n            LOG.warning("HTTP failed trace=%s host=%s method=%s route=%s error=%s elapsed_ms=%.1f",\n                        trace, host, method, route, type(exc).__name__,\n                      (time.monotonic() - started) * 1000)\n            raise HapiError() from None',
            '        except (OSError, urllib.error.URLError) as exc:\n            with self.url_error_lock:\n                streak = self.consecutive_url_errors.get(route, 0) + 1\n                self.consecutive_url_errors[route] = streak\n            log = LOG.warning if streak >= TRANSIENT_FAILURE_WARN_THRESHOLD else LOG.debug\n            log("HTTP failed trace=%s host=%s method=%s route=%s error=%s consecutive_failures=%s elapsed_ms=%.1f",\n                trace, host, method, route, type(exc).__name__, streak,\n                (time.monotonic() - started) * 1000)\n            raise HapiError(consecutive_failures=streak) from None',
        ),
    ])
    texts["cross_zone/controller.py"] = rep(texts["cross_zone/controller.py"], [
        ("from .hapi import HapiError", "from .hapi import TRANSIENT_FAILURE_WARN_THRESHOLD, HapiError"),
        (
            '                    except HapiError as exc:\n                        LOG.warning("Hub unavailable; retrying (%s)", exc)',
            '                    except HapiError as exc:\n                        log = LOG.debug if (exc.status is None and exc.consecutive_failures is not None and exc.consecutive_failures < TRANSIENT_FAILURE_WARN_THRESHOLD) else LOG.warning\n                        log("Hub unavailable; retrying (%s)", exc)',
        ),
    ])
    texts["tests/test_hapi_endpoint.py"] = rep(texts["tests/test_hapi_endpoint.py"], [
        (
            '        for error, status in ((urllib.error.URLError("unreachable"), None),\n                              (urllib.error.HTTPError("https://hapi.kurox.cn/api/auth",\n                                                      530, "unavailable", {}, None), 530)):\n            with self.subTest(status=status):\n                self.client.opener.open.reset_mock()\n                self.client.opener.open.side_effect = error\n                with self.assertLogs("cross_zone.hapi", level="WARNING") as captured, self.assertRaises(HapiError) as raised:',
            '        for error, status, level in ((urllib.error.URLError("unreachable"), None, "DEBUG"),\n                                     (urllib.error.HTTPError("https://hapi.kurox.cn/api/auth", 530, "unavailable", {}, None), 530, "WARNING")):\n            with self.subTest(status=status):\n                self.client.opener.open.reset_mock()\n                self.client.opener.open.side_effect = error\n                with self.assertLogs("cross_zone.hapi", level=level) as captured, self.assertRaises(HapiError) as raised:',
        ),
        (
            '                self.assertEqual(self.urls(), ["https://hapi.kurox.cn/api/auth"])',
            '                self.assertEqual(self.urls(), ["https://hapi.kurox.cn/api/auth"])\n\n'
            '    def test_url_error_warns_only_after_three_consecutive_failures(self):\n'
            '        self.client.token, self.client.expires = "jwt", float("inf")\n'
            '        err = urllib.error.URLError("transient")\n'
            '        self.client.opener.open.side_effect = [err, err, err, response({"messages": []}), err]\n'
            '        for n in (1, 2):\n'
            '            with self.assertLogs("cross_zone.hapi", level="DEBUG") as c, self.assertRaises(HapiError) as r:\n'
            '                self.client.messages("blue", limit=1)\n'
            '            self.assertEqual(r.exception.consecutive_failures, n)\n'
            '            self.assertFalse([x for x in c.output if x.startswith("WARNING:")])\n'
            '        with self.assertLogs("cross_zone.hapi", level="WARNING") as c, self.assertRaises(HapiError) as r:\n'
            '            self.client.messages("blue", limit=1)\n'
            '        self.assertEqual(r.exception.consecutive_failures, 3)\n'
            '        self.assertEqual(self.client.messages("blue", limit=1), {"messages": []})\n'
            '        with self.assertLogs("cross_zone.hapi", level="DEBUG") as c, self.assertRaises(HapiError) as r:\n'
            '            self.client.messages("blue", limit=1)\n'
            '        self.assertEqual(r.exception.consecutive_failures, 1)',
        ),
    ])
    texts["tests/test_polling.py"] = rep(texts["tests/test_polling.py"], [
        ("import unittest\nfrom unittest.mock import Mock, patch", "import unittest, urllib.error\nfrom unittest.mock import Mock, patch"),
        (
            '            self.assertIn("Outbound messages retained for retry", "\\n".join(logs.output))',
            '            self.assertIn("Outbound messages retained for retry", "\\n".join(logs.output))\n\n'
            '    def test_transient_poll_url_errors_warn_only_at_threshold(self):\n'
            '        with tempfile.TemporaryDirectory() as d:\n'
            '            cfg = config(d); cfg.update(poll_seconds=5, sse=False)\n'
            '            client = HapiClient(cfg["hub_url"], "fixture-key"); client.token, client.expires = "jwt", float("inf")\n'
            '            ok = io.BytesIO(b\'{"messages":[],"page":{"epoch":1,"direction":"after","hasMore":false,"nextAfterAt":10,"nextAfterSeq":1,"snapshotHeadAt":10,"snapshotHeadSeq":1}}\')\n'
            '            err = urllib.error.URLError("transient")\n'
            '            client.opener.open = Mock(side_effect=[io.BytesIO(b\'{"messages":[],"page":{"epoch":1,"snapshotHeadAt":10,"snapshotHeadSeq":1}}\'), err, err, err, ok, err])\n'
            '            bridge = Bridge(cfg, client); bridge.bind(); clock = [0]\n'
            '            def wait(t):\n'
            '                clock[0] += max(t, 5)\n'
            '                if client.opener.open.call_count >= 6: bridge.stop.set()\n'
            '            with patch("cross_zone.controller.time.monotonic", side_effect=lambda: clock[0]), patch.object(bridge.wake, "wait", side_effect=wait), self.assertLogs("cross_zone", level="DEBUG") as logs:\n'
            '                bridge.run()\n'
            '            warns = [x for x in logs.output if x.startswith("WARNING:")]\n'
            '            self.assertEqual(len(warns), 2)',
        ),
    ])
    for k, v in texts.items():
        (root / k).write_bytes(v.encode("utf-8"))
        print("patched", k, sha(v))
else:
    print("already patched:", {k: sha(v) for k, v in texts.items()})

for pat in ("test_hapi_endpoint.py", "test_polling.py"):
    p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", pat, "-v"], cwd=str(root), capture_output=True, text=True, encoding="utf-8")
    out = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
    print(f"=== {pat} rc={p.returncode} ===")
    for line in out.splitlines()[-4:]:
        print(line)
    assert p.returncode == 0, out
