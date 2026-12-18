"""用同一账户的两个列表验证提醒归类后的写入与移动，只清理本次随机样本。"""
import argparse
from datetime import datetime, timedelta
from uuid import uuid4

from e2e import call


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", help="起始列表 ID")
    parser.add_argument("target", help="同一账户的另一可写列表 ID")
    args = parser.parse_args()
    a, b = args.source, args.target
    lists = {c["id"]: c for c in call("reminder", "calendars")["calendars"] if c["writable"]}
    assert a != b and lists[a]["source"] == lists[b]["source"]
    marker = "提醒测试-" + uuid4().hex
    title = marker + " 给测试同事发送项目周报"
    due = (datetime.now() + timedelta(days=31)).replace(hour=15, minute=0, second=0, microsecond=0)
    data = dict(title=title, calendar=a, due=due.astimezone().isoformat(), alarm=0, priority=5, notes=marker)
    renamed = marker + " 给测试同事发送项目甲周报"

    def find():
        return call("reminder", "list", {"query": marker, "state": "all"})["items"]

    assert not find()
    call("reminder", "check", {**data, "calendar": marker}, error="notFound")
    call("reminder", "check", {**data, "calendar": ""}, error="invalid")
    assert not find()
    try:
        created = call("reminder", "create", data)["item"]
        ref = dict(id=created["id"], expect=title, calendar=b)
        call("reminder", "update", ref, error="invalid")
        call("event", "update", {**ref, "expectCalendar": a}, error="invalid")
        call("reminder", "update", {**ref, "expectCalendar": b}, error="conflict")
        call("reminder", "update", {**ref, "calendar": marker, "expectCalendar": a}, error="notFound")
        assert call("reminder", "get", {"id": created["id"]})["item"] == created
        print("PASS 拒绝缺少来源、来源变化、目标不存在及日历移动", flush=True)
        moved = call("reminder", "update", {**ref, "expectCalendar": a, "title": renamed})["item"]
        actual = call("reminder", "get", {"id": moved["id"]})["item"]
        assert actual == {**created, "id": moved["id"], "calendar": b, "title": renamed}
        assert len(find()) == 1 and actual["alarms"] == [{"at": data["due"]}]
        print("PASS 同账户原位移动、补全标题并保留时间、通知、优先级和备注", flush=True)
        candidate = {**data, "title": renamed}
        checked = call("reminder", "check", candidate)
        assert [i["id"] for i in checked["duplicates"]] == [moved["id"]]
        call("reminder", "create", candidate, error="duplicate")
        other = {**candidate, "due": (due + timedelta(hours=1)).astimezone().isoformat()}
        assert not call("reminder", "check", other)["duplicates"]
        assert not call("reminder", "check", data)["duplicates"]
        assert len(find()) == 1
        print("PASS 跨列表查重拒写、同名不同时刻、同刻不同标题、只读检查", flush=True)
    finally:
        for row in find():
            if row["title"] in (title, renamed) and row["calendar"] in (a, b):
                item = call("reminder", "get", {"id": row["id"]})["item"]
                if item["notes"] == marker:
                    call("reminder", "delete", {"id": row["id"], "expect": row["title"]})
        assert not find()
        print("PASS 已复查测试样本无残留", flush=True)


if __name__ == "__main__":
    main()
