"""用真实 EventKit 验证排程。临时日程不含通知，只清理本次随机标记。"""
from datetime import date, datetime, timedelta
from uuid import uuid4

from e2e import call


def main():
    target, = [c for c in call("event", "calendars")["calendars"] if c["default"] and c["writable"]]
    marker = "排程测试-" + uuid4().hex[:10]
    day = date.today() + timedelta(days=35)
    start = datetime.combine(day, datetime.min.time()).replace(hour=23)
    def at(minutes):
        return (start + timedelta(minutes=minutes)).astimezone().isoformat()
    event = dict(calendar=target["id"], project=marker, title="评审会", start=at(0), end=at(60))
    preview = call("event", "check", event)
    assert preview["title"] == marker + " · 评审会"
    assert not preview["conflicts"], "测试时段已占用，不写入"
    call("event", "check", {**event, "allowConflict": True}, error="invalid")
    call("event", "check", {**event, "project": " "}, error="invalid")
    call("event", "create", {**event, "allowConflict": "false"}, error="invalid")
    print("PASS 命名预览与参数检查", flush=True)
    query = {"from": str(day), "to": str(day + timedelta(days=2)), "query": marker, "calendar": target["id"]}
    def find():
        return call("event", "list", query)["items"]
    assert not find()
    try:
        created = call("event", "create", event)["item"]
        assert call("event", "get", {"id": created["id"]})["item"]["title"] == preview["title"]
        for offset, reason in [(-30, "overlap"), (30, "overlap"), (60, "meetingGap"),
                               (69, "meetingGap"), (70, None), (-69, "meetingGap"), (-70, None)]:
            candidate = {**event, "start": at(offset), "end": at(offset + 60), "title": "组会"}
            checked = call("event", "check", candidate)
            reasons = [x["reason"] for x in checked["conflicts"] if x["id"] == created["id"]]
            assert reasons == ([reason] if reason else []), (offset, reasons)
            if reason:
                call("event", "create", candidate, error="scheduleConflict")
        assert len(find()) == 1
        print("PASS 真机创建、跨日重叠、双向会议间隔、恰好十分钟及冲突拒写", flush=True)
    finally:
        for item in find():
            if item["title"] in (preview["title"], marker + " · 组会"):
                call("event", "delete", {"id": item["id"], "expect": item["title"]})
        assert not find()
        print("PASS 临时日程清理", flush=True)


if __name__ == "__main__":
    main()

