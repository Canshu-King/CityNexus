import unittest
from datetime import datetime, timezone
from copy import deepcopy

from journey_voice import JourneyUnavailable, resolve_context, answer_context, existing_replans, question_kind

JID = "11111111-1111-1111-1111-111111111111"
PID = "22222222-2222-2222-2222-222222222222"
OTHER = "33333333-3333-3333-3333-333333333333"
PROP = "44444444-4444-4444-4444-444444444444"

class JourneyVoiceTests(unittest.TestCase):
    def setUp(self):
        self.root = "/journeys/" + JID
        self.journey = {"id": JID, "title": "测试行程", "timezone": "Asia/Shanghai"}
        self.twin = {
            "journey_id": JID, "active_plan_version_id": PID, "current_activity_id": "a",
            "projection_status": "READY", "snapshot_at": "2026-12-10T10:00:00+08:00",
            "context": {"journey_status": "ACTIVE", "opportunity_window": {
                "must_depart_by": "2026-12-10T10:30:00+08:00", "next_commitment_start": "2026-12-10T11:00:00+08:00",
                "available_minutes": 30}},
            "upcoming_commitments": [{"journey_id": JID, "activity_id": "c", "kind": "BOOKING",
                "level": "PROTECTED", "status": "ACTIVE", "policy": {"scheduled_start_at": "2026-12-10T11:00:00+08:00"}}],
        }
        self.plan = {"id": PID, "journey_id": JID, "activities": [
            {"id": "c", "title": "游船", "sequence_no": 3, "status": "PLANNED", "start_at": "2026-12-10T11:00:00+08:00"},
            {"id": "a", "title": "古文化街", "sequence_no": 1, "status": "ACTIVE"},
            {"id": "b", "title": "已跳过", "sequence_no": 2, "status": "SKIPPED"},
        ]}
        self.proposals = []
        self.calls = []

    def get(self, path):
        self.calls.append(path)
        return deepcopy({self.root: self.journey, self.root+"/twin": self.twin,
                         "/plans/"+PID: self.plan, self.root+"/replans": self.proposals}[path])

    def test_natural_read_only_questions(self):
        for phrase, expected in (
            ("什么时候出发", "deadline"),
            ("还有哪些必须保留的预约", "commitments"),
            ("有没有改线方案", "replans"),
            ("帮我改到下一站", "mutation"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(question_kind(phrase), expected)

    def test_order_and_skip_terminal(self):
        ctx = resolve_context(self.get, JID)
        self.assertEqual(ctx["current"]["title"], "古文化街")
        self.assertEqual(ctx["next"]["title"], "游船")
        self.assertEqual(self.calls, [self.root, self.root+"/twin", "/plans/"+PID, self.root+"/twin"])

    def test_missing_cursor_not_invented(self):
        self.twin["current_activity_id"] = "missing"
        with self.assertRaises(JourneyUnavailable):
            resolve_context(self.get, JID)

    def test_absent_cursor_first_upcoming(self):
        self.twin["current_activity_id"] = None
        ctx = resolve_context(self.get, JID)
        self.assertIsNone(ctx["current"])
        self.assertEqual(ctx["next"]["title"], "古文化街")

    def test_stale_projection_rejected(self):
        self.twin["projection_status"] = "STALE"
        with self.assertRaises(JourneyUnavailable):
            resolve_context(self.get, JID)

    def test_plan_belongs_to_journey(self):
        self.plan["journey_id"] = OTHER
        with self.assertRaises(JourneyUnavailable):
            resolve_context(self.get, JID)

    def test_switch_plan_during_read(self):
        def get(path):
            if path == "/plans/"+PID:
                self.twin["active_plan_version_id"] = OTHER
            return self.get(path)
        with self.assertRaises(JourneyUnavailable):
            resolve_context(get, JID)

    def test_deadline_uses_snapshot_not_wall_clock(self):
        ctx = resolve_context(self.get, JID)
        self.assertIn("30分钟", answer_context("deadline", ctx)["text"])
        self.assertIn("已到", answer_context("deadline", ctx, now=datetime(2026, 12, 10, 3, tzinfo=timezone.utc))["text"])

    def test_no_deadline_no_guess(self):
        self.twin["context"]["opportunity_window"] = None
        self.assertIn("不会猜测", answer_context("deadline", resolve_context(self.get, JID))["text"])

    def test_protected_commitment(self):
        out = answer_context("commitments", resolve_context(self.get, JID))
        self.assertIn("游船", out["text"])
        self.assertIn("11:00", out["text"])

    def test_only_current_safe_replans(self):
        valid = dict(id=PROP, journey_id=JID, base_plan_version_id=PID, status="GENERATED",
                     locked_commitments_preserved=True, hard_constraints_passed=True)
        self.proposals = [valid, {**valid, "id": OTHER, "base_plan_version_id": OTHER},
                          {**valid, "id": OTHER, "locked_commitments_preserved": False}]
        ctx = resolve_context(self.get, JID)
        p = existing_replans(self.get, ctx)
        self.assertEqual([x["id"] for x in p], [PROP])
        self.assertIn("1条", answer_context("replans", ctx, p)["text"])

    def test_mutation_classification_and_no_write(self):
        self.assertEqual(question_kind("帮我重新安排下一站"), "mutation")
        self.assertEqual(question_kind("下一站去哪"), "next")
        self.assertEqual(question_kind("查看重规划方案"), "replans")
        self.assertIsNone(question_kind("从北京大学到清华大学"))
        out = answer_context("mutation", resolve_context(self.get, JID))
        self.assertIn("不会", out["text"])

    def test_untrusted_id_rejected_before_request(self):
        with self.assertRaises(JourneyUnavailable):
            resolve_context(self.get, "../other")
        self.assertFalse(self.calls)

if __name__ == "__main__":
    unittest.main()
