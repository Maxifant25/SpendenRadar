import copy
import datetime as dt
import json
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch
import collect

T = dt.datetime(2026, 12, 30, 12, 5, 37, tzinfo=collect.UTC)

def record(i, day, hour, amount):
    return {"id": i, "created_at": f"2026-12-{day:02d}T{hour:02d}:00:00+00:00", "donated_amount_in_cents": amount}

ROWS = [record(5,30,10,None), record(6,30,11,1200), record(4,29,14,500), record(3,28,12,100), record(2,27,9,200), record(1,26,8,400)]

def api(rows, reported=None):
    def fetch(url, deadline):
        if url.endswith("58100.json"):
            return {"donated_amount_in_cents": 100000, "donations_count": len(rows), "closed_at": None}
        page=int(url.split("page=")[-1])
        return {"data": rows[(page-1)*2:page*2], "current_page":page,
                "total_entries":len(rows) if reported is None else reported,
                "total_pages":(len(rows)+1)//2}
    return fetch

class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.p = patch.object(collect, "now", return_value=T)
        self.p.start()
        self.addCleanup(self.p.stop)
        self.deadline = time.monotonic()+30

    def scan(self, rows, old=None, total=None):
        return collect.scan(old, old is None, api(rows,total), self.deadline)

    def test_full_all_minutes_and_hidden_amount(self):
        s=self.scan(ROWS)
        self.assertEqual(s["records"],6)
        self.assertEqual(s["points"][-1]["cents"],2400)
        self.assertEqual(sum(m[2] for m in s["minutes"]),6)
        self.assertEqual(sum(m[3] for m in s["minutes"]),5)
        self.assertEqual(s["minute_coverage_end"],"2026-12-30T12:05:00+00:00")

    def test_incremental_replaces_and_preserves(self):
        old=self.scan(ROWS)
        new=[record(7,30,12,1000),*ROWS]
        actual=self.scan(new,old)
        expected=self.scan(new)
        for k in ("records","points","minutes","minute_coverage_start"):
            self.assertEqual(actual[k],expected[k])
        self.assertEqual(self.scan(new,actual)["minutes"],actual["minutes"])

    def test_count_mismatch_rejected(self):
        with self.assertRaisesRegex(ValueError,"mismatch"):
            self.scan(ROWS,total=7)

    def test_duplicate_rejected_if_missing(self):
        with self.assertRaisesRegex(ValueError,"mismatch"):
            self.scan([ROWS[0],ROWS[0],*ROWS[2:]])

    def test_visible_sum_cannot_exceed_official(self):
        with self.assertRaisesRegex(ValueError,"exceeds"):
            collect.scan(None,True,api(ROWS),self.deadline,{"count":6,"cents":1})

    def test_failed_api_preserves_last_good(self):
        old=self.scan(ROWS)
        data={"snapshots":[{"time":"2026-12-29T12:00:00+00:00","cents":10000,"count":6}],"visible_2026":copy.deepcopy(old)}
        def fail(*args): raise OSError("test failure")
        with tempfile.TemporaryDirectory() as dir:
            path=pathlib.Path(dir)/"data.json"
            collect.run(data,fail,path)
            saved=json.loads(path.read_text())
        self.assertEqual(saved["visible_2026"],old)
        self.assertEqual(len(saved["snapshots"]),1)
        self.assertIn("official_error",saved["health"])
        self.assertIn("visible_error",saved)

    def test_retry(self):
        import urllib.error
        from io import BytesIO
        error=urllib.error.HTTPError("url",521,"unavailable",{},None)
        response=BytesIO(b'{"ok": true}')
        with patch.object(collect.urllib.request,"urlopen",side_effect=[error,response]) as call, patch.object(collect.time,"sleep") as sleep:
            self.assertEqual(collect.get_json(collect.BASE,self.deadline),{"ok":True})
            self.assertEqual(call.call_count,2)
            sleep.assert_called_once_with(2)

if __name__=="__main__":
    unittest.main()
