"""Entry-point integration cases; all inputs are synthetic."""
import copy
import hashlib
import json
from pathlib import Path
from subprocess import run
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
RAW = (ROOT / "fixtures/demo.json").read_bytes()
PIN = hashlib.sha256(RAW).hexdigest()


class Checks(unittest.TestCase):
    def cli(self, raw=RAW, pin=None, scope="field/atlas/review", keys=("format",), show=False):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "演示 sample.json"
            path.write_bytes(raw)
            cmd = [sys.executable, str(ROOT / "context_slice.py"), str(path),
                   "--pin", pin if pin is not None else hashlib.sha256(raw).hexdigest(), "--scope", scope]
            for k in keys:
                cmd += ["--key", k]
            return run(cmd + (["--show-excerpts"] if show else []), capture_output=True)

    def output(self, rc, **kw):
        result = self.cli(**kw)
        self.assertEqual(result.returncode, rc, result.stderr)
        if rc == 2:
            self.assertEqual(result.stdout, b"")
            return json.loads(result.stderr)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_full_path(self):
        r = self.output(0, keys=("format", "domain", "milestone", "handoff"))
        self.assertEqual({x["layer"] for x in r["selected"]}, {"L0","L1","L2","L3"})
        self.assertFalse(r["auto_inject"])
        self.assertNotIn("quoted_data", str(r))

    def test_root_cannot_see_children(self):
        r = self.output(1, scope="global", keys=("format", "domain"))
        self.assertEqual(r["not_available"], ["domain"])
        self.assertEqual(len(r["selected"]),1)

    def test_sibling_and_prefix(self):
        for scope in ("field/atlas-extra/review", "field/atlas2"):
            self.assertEqual(self.output(1, scope=scope, keys=("milestone",))["selected"], [])

    def test_candidate_excluded(self):
        self.assertEqual(self.output(1, keys=("unapproved",), show=True)["not_available"],["unapproved"])

    def test_states(self):
        self.assertEqual(self.output(1, keys=("deadline","winner","closed"), show=True)["needs_review"],
                         ["closed","deadline","winner"])

    def test_multi_hit(self):
        obj = json.loads(RAW)
        r = copy.deepcopy(obj["records"][0])
        r.update(id="overlap", layer="L1", scope=["field"])
        obj["records"].append(r)
        self.assertEqual(self.output(1, raw=json.dumps(obj).encode())["needs_review"],["format"])

    def test_quotes_and_no_leaks(self):
        r = self.output(1, keys=("format","unapproved","deadline","closed","missing"), show=True)
        self.assertEqual(r["selected"][0]["quoted_data"], "例：用两句话说明样本。")
        self.assertNotIn("DO-NOT-SURFACE", str(r))

    def test_pin(self):
        self.assertEqual(self.output(2, pin="0"*64), {"error":"PIN_MISMATCH"})

    def test_digest(self):
        obj = json.loads(RAW); obj["records"][0]["excerpt"] += "!"
        self.assertEqual(self.output(2,raw=json.dumps(obj).encode()),{"error":"SOURCE_MISMATCH"})

    def test_duplicate_json_key(self):
        self.assertEqual(self.output(2,raw=b'{"records":[],"records":[]}'),{"error":"DUPLICATE_KEY"})

    def test_limit(self):
        self.assertEqual(self.output(2,raw=b' '*1048577), {"error":"SNAPSHOT_TOO_LARGE"})

    def test_bad_scope(self):
        self.assertEqual(self.output(2, scope="field/../review"), {"error":"BAD_SCOPE"})

    def test_sort_and_duplicate_request(self):
        a=self.output(0,keys=("milestone","format","format"))
        b=self.output(0,keys=("format","milestone"))
        self.assertEqual(a,b)

    def test_bad_layer(self):
        obj=json.loads(RAW); obj["records"][0]["layer"]="L3"
        self.assertEqual(self.output(2,raw=json.dumps(obj).encode()),{"error":"LAYER_SCOPE"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
