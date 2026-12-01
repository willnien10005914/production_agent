"""Controller / router / policy tests. Need pydantic (installed by install.sh); skipped otherwise.
Run: python -m unittest -v   (or pytest)"""
import dataclasses
import os
import tempfile
import unittest

try:
    import pydantic  # noqa: F401
    HAVE_PYDANTIC = True
except ImportError:  # pragma: no cover
    HAVE_PYDANTIC = False

from app.agent import policies, router
from app.agent.language import detect_reply_language, language_instruction
from app.config import load_settings


class TestRouterAndPolicy(unittest.TestCase):
    def test_routing(self):
        cases = {
            "分析最近8小時 multi-up 失敗": "multiup_analysis",
            "yield for the last 24 hours": "yield_analysis",
            "治具 FIX-001 診斷": "fixture_diagnosis",
            "give me a daily summary": "daily_summary",
            "what is the risk now": "risk_assessment",
            "show recent errors": "log_analysis",
            "what is ICT testing?": None,
        }
        for text, want in cases.items():
            self.assertEqual(router.route(text), want, text)

    def test_reply_language_detection(self):
        from app.agent.language import normalize_explanation

        self.assertEqual(detect_reply_language("請用繁體中文說明這份 FAIL"), "zh-TW")
        self.assertEqual(detect_reply_language("analyze this FAIL log in traditional chinese"), "zh-TW")
        self.assertEqual(detect_reply_language("reply in Traditional Chinese please"), "zh-TW")
        self.assertEqual(detect_reply_language("zh-TW summary"), "zh-TW")
        self.assertEqual(detect_reply_language("analyze this FAIL log"), "en")
        self.assertIn("繁體中文", language_instruction("zh-TW"))
        self.assertIn("English", language_instruction("en"))
        summary, hyps = normalize_explanation(
            "根据测试参数失败",
            [{"statement": "未确认根因", "investigation_needed": ["检查治具"]}],
            "zh-TW",
        )
        self.assertIn("根據", summary)
        self.assertIn("測試", summary)
        self.assertIn("參數", summary)
        self.assertIn("失敗", summary)
        self.assertIn("確認", hyps[0]["statement"])
        self.assertIn("檢查", hyps[0]["investigation_needed"][0])

    def test_param_extraction(self):
        p = router.extract_params("panel PANEL-0031 on ICT-01 fixture FIX-001 last 8 hours")
        self.assertEqual(p, {"hours": 8.0, "panel_id": "PANEL-0031", "station_id": "ICT-01", "fixture_id": "FIX-001"})

    def test_every_workflow_tool_is_allowed_and_read_only(self):
        for task, wf in policies.WORKFLOWS.items():
            self.assertLessEqual(len(wf), 6, task)
            for tool, _ in wf:
                self.assertIn(tool, policies.TASK_TOOLS[task], f"{task}:{tool}")
                self.assertIn(tool, policies.READ_ONLY_TOOLS)

    def test_no_generic_sql_or_shell_tool(self):
        from app.tools.production_tools import TOOLS
        for name in TOOLS:
            self.assertFalse(any(x in name for x in ("sql", "shell", "exec", "write", "delete", "update")), name)


@unittest.skipUnless(HAVE_PYDANTIC, "pydantic not installed")
class TestController(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.database.connection import migrate
        from scripts.demo_data import seed
        self.tmp = tempfile.TemporaryDirectory()
        db = os.path.join(self.tmp.name, "t.db")
        migrate(db)
        seed(db, panels=40, hours=6)
        self.settings = dataclasses.replace(load_settings(), db_path=db, llm_enabled=True)

    def tearDown(self):
        self.tmp.cleanup()

    def ctrl(self, fake):
        from app.agent.controller import Controller
        return Controller(self.settings, fake)

    def fake(self, mode):
        from app.agent.llm_provider import LLMProvider, LLMUnavailable
        from app.agent.output_schemas import Hypothesis, LLMExplanation

        class Fake(LLMProvider):
            async def explain(self_inner, prompt, timeout):
                if mode == "down":
                    raise LLMUnavailable("connection refused")
                self.last_prompt = prompt
                return LLMExplanation(summary="Channel 3 shows repeated Voltage_Test failures.", hypotheses=[
                    Hypothesis(statement="Probe wear on channel 3 (unconfirmed)", supporting_evidence=["METRIC:dist_fixture_channel", "BOGUS:1"]),
                    Hypothesis(statement="Invented cause", supporting_evidence=["BOGUS:2"]),
                    Hypothesis(statement="No evidence at all"),
                ])
        return Fake("http://x/v1", "fake-model")

    async def test_llm_down_falls_back_to_deterministic(self):
        c = self.ctrl(self.fake("down"))
        out = await c.run("fixture_diagnosis", "check fixture", {"hours": 12})
        r = out["report"]
        self.assertEqual(r["generated_by"], "deterministic_fallback")
        self.assertTrue(r["observed_facts"])
        self.assertTrue(any("LLM not used" in x for x in r["limitations"]))
        self.assertTrue(r["requires_engineer_review"])
        self.assertTrue(r["hypotheses"])  # from rule templates
        t = c.get_task(out["task_id"])
        self.assertEqual(t["task"]["status"], "completed")
        self.assertEqual(len(t["tool_calls"]), len(policies.WORKFLOWS["fixture_diagnosis"]))

    async def test_llm_output_is_validated_against_evidence(self):
        c = self.ctrl(self.fake("ok"))
        r = (await c.run("multiup_analysis", "", {"hours": 12}))["report"]
        self.assertEqual(r["generated_by"], "llm")
        self.assertEqual(r["model_name"], "fake-model")
        valid = {e["evidence_id"] for e in r["evidence"]}
        self.assertEqual(len(r["hypotheses"]), 1)  # bogus-only + evidence-less hypotheses dropped
        self.assertTrue(set(r["hypotheses"][0]["supporting_evidence"]) <= valid)
        self.assertTrue(any("did not exist" in x for x in r["limitations"]))
        self.assertIn("ALLOWED EVIDENCE IDS", self.last_prompt)

    async def test_chinese_request_sets_zh_tw_output_language(self):
        c = self.ctrl(self.fake("ok"))
        r = (await c.run("log_analysis", "請分析這份 FAIL 日誌", {"hours": 12}))["report"]
        self.assertEqual(r["reply_language"], "zh-TW")
        self.assertIn("繁體中文", self.last_prompt)
        self.assertIn("OUTPUT LANGUAGE", self.last_prompt)

    async def test_numbers_come_from_software_not_llm(self):
        c = self.ctrl(self.fake("down"))
        r = (await c.run("yield_analysis", "", {"hours": 12}))["report"]
        self.assertTrue(any("yield=" in f and "FPY=" in f for f in r["observed_facts"]))

    async def test_unknown_task_type_rejected(self):
        from app.agent.controller import TaskError
        with self.assertRaises(TaskError):
            await self.ctrl(self.fake("down")).run("execute_sql", "drop table", {})

    async def test_bad_window_rejected(self):
        from app.agent.controller import TaskError
        c = self.ctrl(self.fake("down"))
        with self.assertRaises(TaskError):
            await c.run("daily_summary", "", {"start": "2026-11-30T10:00:00", "end": "2026-11-30T11:00:00"})  # naive
        with self.assertRaises(TaskError):
            await c.run("daily_summary", "", {"hours": 24 * 60})

    async def test_every_task_type_runs(self):
        c = self.ctrl(self.fake("down"))
        for t in policies.TASK_TOOLS:
            out = await c.run(t, "", {"hours": 12})
            self.assertEqual(out["status"], "completed", t)


if __name__ == "__main__":
    unittest.main()
