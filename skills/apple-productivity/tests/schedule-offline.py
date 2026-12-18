"""从命令行入口验证日程预检，只替换 EventKit 调用，避免读写真实日历。

在仓库根目录运行 uv run python skills/apple-productivity/tests/schedule-offline.py -v。
覆盖跨日历重复漏拦、冲突授权绕过查重、同名误拦、全天与定时混淆、
午夜和会议缓冲跨日误报、预检后数据变化、查询失败或截断仍写入。
"""
import importlib.util
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest.mock import patch

from e2e import tool

spec = importlib.util.spec_from_file_location("apple", tool)
apple = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apple)


def at(day, hour=0, minute=0):
    return datetime(2030, 1, day, hour, minute).astimezone().isoformat()


DAY = dict(calendar="work", title="出差", start="2030-01-02", end="2030-01-03")
MEETING = dict(calendar="work", title="周会", start=at(2, 10), end=at(2, 11))


class ScheduleTest(unittest.TestCase):
    def event(self, action, data, *items, error=None, response=None):
        calls = []

        def execute(req):
            calls.append(req["action"])
            if req["action"] == "list":
                self.assertNotIn("calendar", req)
                self.span = req["from"], req["to"]
                rows = [dict(item, id=str(i)) for i, item in enumerate(items)]
                return response or dict(ok=True, items=rows, total=len(rows))
            self.assertEqual(req["action"], "create")
            return dict(ok=True, item=req)

        out = io.StringIO()
        with patch.object(apple, "execute", execute), redirect_stdout(out), \
                patch.object(sys, "argv", [str(tool), "event", action, json.dumps(data)]):
            code = apple.main()
        reply = json.loads(out.getvalue())
        self.assertEqual(calls, ["list", "create"] if action == "create" and not error else ["list"])
        self.assertEqual(code, int(error is not None))
        self.assertEqual(reply.get("error"), error)
        return reply

    def test_all_day_duplicate_appears_after_preview(self):
        data = dict(DAY, project="Tiga")
        other = dict(DAY, calendar="other", title=" tiga · 出差 ")
        self.assertEqual(self.event("check", data)["duplicates"], [])
        self.assertEqual(self.span, (DAY["start"], DAY["end"]))
        for allow in (False, True):
            reply = self.event("create", dict(data, allowConflict=allow), other, error="duplicate")
            self.assertEqual(reply["duplicates"][0]["calendar"], "other")

    def test_timed_duplicate_cannot_be_overridden(self):
        other = dict(MEETING, calendar="other")
        for key in ("start", "end"):
            other[key] = datetime.fromisoformat(other[key]).astimezone(timezone.utc).isoformat()
        self.assertEqual(len(self.event("check", MEETING, other)["duplicates"]), 1)
        self.event("create", dict(MEETING, allowConflict=True), other, error="duplicate")
        self.event("create", MEETING, dict(MEETING, end=at(2, 12)), error="scheduleConflict")

    def test_all_day_information_does_not_block(self):
        longer = dict(DAY, start="2030-01-01")
        timed = dict(DAY, start=at(2), end=at(3))
        for data, existing in ((DAY, timed), (timed, DAY), (DAY, longer), (MEETING, DAY)):
            with self.subTest(data=data, existing=existing):
                reply = self.event("check", data, existing)
                self.assertEqual(reply["duplicates"], [])
                self.assertEqual(reply["conflicts"], [])
                self.assertEqual(len(reply["allDayEvents"]), int(existing != timed))
                self.event("create", data, existing)

    def test_midnight_and_cross_day(self):
        tomorrow = dict(DAY, start="2030-01-03", end="2030-01-04")
        earlier = dict(MEETING, start=at(2, 23), end=at(3))
        later = dict(MEETING, start=at(3), end=at(3, 1))
        for data, ids in ((earlier, ["0"]), (later, ["1"]), (dict(earlier, end=at(3, 1)), ["0", "1"])):
            reply = self.event("check", data, DAY, tomorrow)
            self.assertEqual([e["id"] for e in reply["allDayEvents"]], ids)

    def test_meeting_gap_and_allowed_overlap(self):
        for minute in (9, 10):
            data = dict(MEETING, start=at(2, 11, minute), end=at(2, 12))
            reasons = [c["reason"] for c in self.event("check", data, MEETING)["conflicts"]]
            self.assertEqual(reasons, ["meetingGap"] if minute < 10 else [])
        self.event("create", dict(MEETING, title="面试", allowConflict=True), MEETING)

    def test_incomplete_or_failed_lookup_blocks_write(self):
        for data in (DAY, MEETING):
            self.event("create", data, response=dict(ok=True, items=[], total=1), error="incomplete")
            self.event("create", data, response=dict(ok=False, error="permission"), error="permission")


if __name__ == "__main__":
    unittest.main()
