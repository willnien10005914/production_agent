"""Stdlib-only tests for the data layer, rules, and collector. Run: python -m unittest -v"""
import json
import os
import tempfile
import unittest
import uuid
from datetime import timedelta

from app.database.connection import get_conn, migrate
from app.services import analytics_service as an
from app.services import rule_engine as re_
from app.services.ingestion_service import ingest_batch
from app.tools.production_tools import ToolContext, get_fixture_history, get_rule_alerts, get_test_summary
from app.utils import to_iso, utc_now

RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "rules.json")


def ev(sn, item, res, pos=1, ch=1, panel="P1", t=None, code=None, eid=None):
    return {"event_id": eid or str(uuid.uuid4()), "event_time": to_iso(t or utc_now() - timedelta(minutes=5)),
            "serial_number": sn, "panel_id": panel, "board_position": pos, "fixture_channel": ch,
            "test_item": item, "result": res, "error_code": code}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        migrate(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def ingest(self, events, collector="c1"):
        return ingest_batch(self.db, {"collector_id": collector, "station_id": "ICT-01", "fixture_id": "FIX-001", "events": events})

    def window(self):
        now = utc_now()
        return to_iso(now - timedelta(hours=1)), to_iso(now + timedelta(minutes=1))


class TestIngestion(Base):
    def test_migrate_idempotent(self):
        self.assertEqual(migrate(self.db), 1)
        self.assertEqual(migrate(self.db), 1)

    def test_accept_and_duplicate(self):
        e = ev("S1", "V", "PASS")
        r1 = self.ingest([e])
        r2 = self.ingest([e])
        self.assertEqual(r1["accepted"], [e["event_id"]])
        self.assertEqual(r2["duplicates"], [e["event_id"]])
        with get_conn(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM test_results").fetchone()[0], 1)

    def test_duplicate_inside_one_batch(self):
        e = ev("S1", "V", "PASS")
        r = self.ingest([e, dict(e)])
        self.assertEqual(len(r["accepted"]), 1)
        self.assertEqual(len(r["duplicates"]), 1)

    def test_rejections_are_explicit(self):
        bad = [
            {**ev("S1", "V", "PASS"), "result": "MAYBE"},
            {**ev("S1", "V", "PASS"), "event_time": "2026-11-30 09:30:00"},  # naive
            {**ev("S1", "V", "PASS"), "serial_number": ""},
            {**ev("S1", "V", "PASS"), "board_position": "3"},
            {**ev("S1", "V", "PASS"), "measured_value": float("nan")},
            "not an object",
        ]
        r = self.ingest(bad)
        self.assertEqual(len(r["rejected"]), len(bad))
        self.assertTrue(all(x["reason"] for x in r["rejected"]))
        with get_conn(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM test_results").fetchone()[0], 0)

    def test_good_and_bad_mixed_batch(self):
        good = ev("S1", "V", "PASS")
        r = self.ingest([good, {"event_id": "x"}])
        self.assertEqual(r["accepted"], [good["event_id"]])
        self.assertEqual(len(r["rejected"]), 1)

    def test_position_and_channel_stay_distinct_and_nullable(self):
        e = ev("S1", "V", "FAIL", pos=3, ch=7)
        e2 = ev("S2", "V", "FAIL", pos=None, ch=None)
        self.ingest([e, e2])
        with get_conn(self.db) as c:
            rows = {r["serial_number"]: r for r in c.execute("SELECT * FROM test_results")}
        self.assertEqual((rows["S1"]["board_position"], rows["S1"]["fixture_channel"]), (3, 7))
        self.assertIsNone(rows["S2"]["board_position"])

    def test_timestamps_normalized_to_utc(self):
        e = ev("S1", "V", "PASS")
        e["event_time"] = "2026-11-30T09:30:15.123+08:00"
        self.ingest([e])
        with get_conn(self.db) as c:
            t = c.execute("SELECT event_time FROM test_results").fetchone()[0]
        self.assertEqual(t, "2026-11-30T01:30:15.123000+00:00")

    def test_invalid_envelope(self):
        from app.services.ingestion_service import ValidationError
        with self.assertRaises(ValidationError):
            ingest_batch(self.db, {"events": []})
        with self.assertRaises(ValidationError):
            ingest_batch(self.db, {"collector_id": "c", "events": "x"})

    def test_collector_status(self):
        self.ingest([ev("S1", "V", "PASS")])
        with get_conn(self.db) as c:
            r = c.execute("SELECT * FROM collector_status").fetchone()
        self.assertEqual(r["events_accepted_total"], 1)
        self.assertIsNotNone(r["last_upload"])


class TestAnalytics(Base):
    def test_yield_and_fpy_with_retest(self):
        t = utc_now() - timedelta(minutes=30)
        evs = [
            ev("A", "V", "PASS", t=t), ev("A", "S", "PASS", t=t),
            ev("B", "V", "FAIL", t=t), ev("B", "V", "PASS", t=t + timedelta(minutes=1)),  # retest passes
            ev("C", "V", "FAIL", t=t), ev("C", "S", "PASS", t=t),
            ev("D", "V", "PASS", t=t), ev("D", "V", "SKIP", t=t),
        ]
        self.ingest(evs)
        s, e = self.window()
        with get_conn(self.db) as c:
            rows, tr = an.fetch_results(c, s, e)
        m = an.summary(rows, s, e, None, tr)
        self.assertEqual(m["total_units"], 4)
        self.assertEqual(m["failed_units"], 2)       # B and C had a FAIL record
        self.assertEqual(m["yield_pct"], 50.0)
        self.assertEqual(m["fpy_pct"], 50.0)         # A, D first-pass OK; B first result FAIL; C FAIL
        self.assertEqual(m["skip_records"], 1)

    def test_empty_window_has_none_not_zero_division(self):
        s, e = self.window()
        with get_conn(self.db) as c:
            rows, tr = an.fetch_results(c, s, e)
        m = an.summary(rows, s, e, None)
        self.assertIsNone(m["yield_pct"])

    def test_distribution_and_unknown_key(self):
        self.ingest([ev("A", "V", "FAIL", pos=3), ev("B", "V", "PASS", pos=3), ev("C", "V", "FAIL", pos=4)])
        s, e = self.window()
        with get_conn(self.db) as c:
            rows, _ = an.fetch_results(c, s, e)
        d = an.failure_distribution(rows, "board_position")
        self.assertEqual({i["key"]: (i["fails"], i["fail_rate_pct"]) for i in d["items"]}, {3: (1, 50.0), 4: (1, 100.0)})
        with self.assertRaises(ValueError):
            an.failure_distribution(rows, "serial_number; DROP TABLE test_results")

    def test_station_filter_and_window_bounds(self):
        old = ev("A", "V", "FAIL", t=utc_now() - timedelta(hours=5))
        self.ingest([old, ev("B", "V", "FAIL")])
        s, e = self.window()
        with get_conn(self.db) as c:
            rows, _ = an.fetch_results(c, s, e, station_id="ICT-01")
            none, _ = an.fetch_results(c, s, e, station_id="OTHER")
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(none), 0)

    def test_truncation_flag(self):
        self.ingest([ev(f"S{i}", "V", "PASS") for i in range(5)])
        s, e = self.window()
        with get_conn(self.db) as c:
            rows, trunc = an.fetch_results(c, s, e, limit=3)
        self.assertEqual((len(rows), trunc), (3, True))


class TestRules(Base):
    def setUp(self):
        super().setUp()
        self.cfg = re_.load_rules(RULES)

    def alerts(self):
        s, e = self.window()
        with get_conn(self.db) as c:
            rows, _ = an.fetch_results(c, s, e)
            return re_.evaluate(c, rows, s, e, self.cfg)

    def test_multiup_rule_and_mapping_flag(self):
        self.ingest([ev(f"S{p}", "Short_Test", "FAIL", pos=p, ch=p, panel="PX") for p in (2, 5, 7)])
        a = [x for x in self.alerts() if x["rule_id"] == "R-MULTIUP-001"]
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["observed"], 3)
        self.assertEqual(a[0]["threshold"], 2)
        self.assertTrue(a[0]["evidence_ids"][0].startswith("TR:"))
        self.assertIn("mapping_available=False", a[0]["detail"])  # never assume position==channel

    def test_channel_rule_needs_distinct_serials(self):
        self.ingest([ev("S1", "V", "FAIL", ch=3) for _ in range(5)])  # same serial repeated
        self.assertFalse([x for x in self.alerts() if x["rule_id"] == "R-CHANNEL-001"])
        self.ingest([ev(f"T{i}", "V", "FAIL", ch=3) for i in range(3)])
        a = [x for x in self.alerts() if x["rule_id"] == "R-CHANNEL-001"]
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["subject"]["fixture_channel"], 3)
        self.assertEqual(a[0]["rule_version"], 1)

    def test_yield_rule_min_sample(self):
        self.ingest([ev(f"S{i}", "V", "FAIL" if i < 5 else "PASS") for i in range(10)])
        self.assertFalse([x for x in self.alerts() if x["rule_id"] == "R-YIELD-001"])  # below min sample
        self.ingest([ev(f"U{i}", "V", "FAIL" if i < 3 else "PASS") for i in range(30)])
        a = [x for x in self.alerts() if x["rule_id"] == "R-YIELD-001"]
        self.assertEqual(len(a), 1)

    def test_fixture_known_issue_rule(self):
        self.ingest([ev("S1", "Voltage_Test", "FAIL", code="VOLTAGE_HIGH")])
        with get_conn(self.db) as c, c:
            c.execute("INSERT INTO fixture_history(fixture_id,event_time,event_type,description) VALUES (?,?,?,?)",
                      ("FIX-001", to_iso(utc_now() - timedelta(days=3)), "known_issue", "Probe wear causes VOLTAGE_HIGH"))
        a = [x for x in self.alerts() if x["rule_id"] == "R-FIXTURE-001"]
        self.assertEqual(len(a), 1)
        self.assertTrue(a[0]["evidence_ids"][0].startswith("FH:"))

    def test_disabled_rule_and_risk_score(self):
        for r in self.cfg["rules"]:
            r["disabled"] = True
        self.ingest([ev(f"T{i}", "V", "FAIL", ch=3) for i in range(5)])
        self.assertEqual(self.alerts(), [])
        self.assertEqual(re_.risk_assessment([])["risk_level"], "low")
        r = re_.risk_assessment([{"severity": "high"}] * 3)
        self.assertEqual((r["risk_score"], r["risk_level"]), (90, "high"))

    def test_tools_run_and_are_read_only(self):
        self.ingest([ev("S1", "V", "FAIL")])
        ctx = ToolContext(self.db, self.cfg)
        s, e = self.window()
        self.assertEqual(get_test_summary(ctx, s, e)["total_units"], 1)
        self.assertIn("alerts", get_rule_alerts(ctx, s, e))
        self.assertEqual(get_fixture_history(ctx, s, e)["records"], [])
        with self.assertRaises(ValueError):
            get_test_summary(ctx, "2026-11-30T00:00:00", e)  # naive ts rejected


class TestCollector(Base):
    def make(self, direct=True, fail=0):
        from collector.windows_collector.collector import Collector
        d = self.tmp.name
        self.logf = os.path.join(d, "t.log")
        cfg = {"collector_id": "fx-01", "station_id": "ICT-01", "fixture_id": "FIX-001",
               "state_db": os.path.join(d, "state.db"), "log_globs": [self.logf], "batch_size": 5}
        self.fails = fail

        def send(payload):
            if self.fails > 0:
                self.fails -= 1
                raise OSError("network down")
            return ingest_batch(self.db, payload)
        return Collector(cfg, send=send)

    def line(self, i, res="PASS"):
        ts = (utc_now() - timedelta(minutes=2)).astimezone().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        return (f"{ts} | SN=SN{i} | PANEL=P1 | POS={i % 8 + 1} | CH={i % 8 + 1} | ITEM=Voltage_Test |"
                f" RESULT={res} | CODE= | VALUE=5.0 | UNIT=V | PROG=A | VER=1\n")

    def count(self):
        with get_conn(self.db) as c:
            return c.execute("SELECT COUNT(*) FROM test_results").fetchone()[0]

    def test_incremental_and_restart_safe(self):
        c = self.make()
        with open(self.logf, "w") as f:
            f.writelines(self.line(i) for i in range(12))
        self.assertEqual(c.scan(), 12)
        self.assertEqual(c.scan(), 0)                      # nothing new
        self.assertTrue(c.drain(sleep=lambda s: None))
        self.assertEqual(self.count(), 12)
        c2 = self.make()                                   # "restart": new object, same state db
        with open(self.logf, "a") as f:
            f.writelines(self.line(i) for i in range(12, 15))
        self.assertEqual(c2.scan(), 3)
        c2.drain(sleep=lambda s: None)
        self.assertEqual(self.count(), 15)

    def test_partial_line_not_consumed(self):
        c = self.make()
        with open(self.logf, "w") as f:
            f.write(self.line(0) + self.line(1)[:30])      # second line incomplete
        self.assertEqual(c.scan(), 1)
        with open(self.logf, "a") as f:
            f.write(self.line(1)[30:])
        self.assertEqual(c.scan(), 1)

    def test_network_outage_keeps_queue_then_recovers(self):
        c = self.make(fail=3)
        with open(self.logf, "w") as f:
            f.writelines(self.line(i) for i in range(7))
        c.scan()
        self.assertTrue(c.drain(sleep=lambda s: None))
        self.assertEqual(self.count(), 7)
        self.assertEqual(c.queue_depth(), 0)

    def test_lost_ack_is_idempotent(self):
        c = self.make()
        with open(self.logf, "w") as f:
            f.writelines(self.line(i) for i in range(3))
        c.scan()
        ingest_batch(self.db, {"collector_id": "fx-01", "station_id": "ICT-01", "fixture_id": "FIX-001",
                               "events": [json.loads(p) for (p,) in c.db.execute("SELECT payload FROM queue")]})
        # server stored them but collector never saw the ACK -> resend must yield duplicates, no new rows
        c.drain(sleep=lambda s: None)
        self.assertEqual(self.count(), 3)

    def test_rotation_and_truncation(self):
        c = self.make()
        with open(self.logf, "w") as f:
            f.writelines(self.line(i) for i in range(5))
        c.scan()
        with open(self.logf, "w") as f:                    # rotated: new, different content
            f.writelines(self.line(100 + i) for i in range(6))
        self.assertEqual(c.scan(), 6)
        with open(self.logf, "w") as f:                    # truncated: shorter than offset
            f.writelines(self.line(200 + i) for i in range(2))
        self.assertEqual(c.scan(), 2)
        c.drain(sleep=lambda s: None)
        self.assertEqual(self.count(), 13)

    def test_server_rejection_goes_to_dead_letter(self):
        c = self.make()
        with open(self.logf, "w") as f:
            f.write(self.line(0, res="MAYBE"))
        c.scan()
        c.drain(sleep=lambda s: None)
        self.assertEqual(c.queue_depth(), 0)
        self.assertEqual(c.db.execute("SELECT COUNT(*) FROM dead_letter").fetchone()[0], 1)

    def test_unparseable_lines_skipped(self):
        c = self.make()
        with open(self.logf, "w") as f:
            f.write("garbage line\n" + self.line(0))
        self.assertEqual(c.scan(), 1)


if __name__ == "__main__":
    unittest.main()
