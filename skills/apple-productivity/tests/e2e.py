"""在本机逐次启动 EventKit。仅清理本次 UUID 创建的项目，输出不含个人数据。"""
import argparse
import json
import subprocess
import sys
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

tool = Path(__file__).resolve().parents[1] / "scripts" / "apple-productivity.py"


def call(kind, action, data=None, error=None):
    p = subprocess.run([sys.executable, str(tool), kind, action, "-"],
                       input=json.dumps(data or {}), text=True, capture_output=True, timeout=120)
    if not p.stdout.strip():
        raise RuntimeError(f"{kind} {action} 没有返回 JSON，退出码 {p.returncode}")
    reply = json.loads(p.stdout)
    if error:
        if not p.returncode or reply.get("error") != error:
            raise AssertionError(f"{action} 期望 {error}，实际 {reply.get('error', '成功')}")
        return
    if p.returncode or not reply.get("ok"):
        raise RuntimeError(f"{kind} {action} 失败 {reply.get('error')} {reply.get('message', '')}")
    return reply


def smoke():
    # 用虚构的非空 ID 隔离参数校验，避免其他必填项缺失使错误用例意外通过。
    stub = {"title": "x", "calendar": "apple-productivity-invalid-test-id"}
    dates = {"start": "2026-02-02", "end": "2026-02-03"}
    for kind in ("event", "reminder"):
        assert call(kind, "status")["access"] in ("full", "denied", "restricted", "unknown", "writeOnly")
        create = {**stub, **dates} if kind == "event" else stub
        span = {"from": "2026-03-01", "to": "2026-03-02"}
        for action, data in [
            ("delete", {}), ("update", {"id": "x", "expect": "y"}),
            ("create", {**create, "title": "  "}), ("list", {"from": "2026-02-30", "to": "2026-03-01"}),
            ("list", {"from": "2026-03-10", "to": "2026-03-01"}), ("list", {**span, "limit": -1}),
            ("list", {**span, "unknown": "x"}), ("create", {**create, "alarm": -1}),
        ]:
            call(kind, action, data, error="invalid")
    for data in [
        {"title": "x", "start": "2026-02-02", "end": "2026-02-02"},
        {"title": "x", "start": "2026-02-02T13:00:00", "end": "2026-02-02T14:00:00"},
        {"title": "x", "start": "2026-02-01", "end": "2026-02-02T14:00:00Z"},
    ]:
        call("event", "create", {**stub, **data}, error="invalid")
    for data in [{"priority": 12}, {"priority": True}, {"due": "2026-02-30"}, {"completed": "no"}]:
        call("reminder", "create", {**stub, **data}, error="invalid")
    print("PASS 状态查询及参数校验", flush=True)


def live(kind, calendar, day_only=False):
    if call(kind, "status")["access"] != "full":
        raise RuntimeError(f"先运行 {kind} authorize 授权")
    options = call(kind, "calendars")["calendars"]
    target = next((x for x in options if (x["id"] == calendar if calendar else x["default"])), None)
    assert target and target["writable"], "需要指定可写的日历或列表 ID"
    marker = "apple-productivity-test-" + uuid.uuid4().hex[:12]
    day = date.today() + timedelta(days=14)
    def moment(hour):
        return datetime.combine(day, datetime.min.time()).replace(hour=hour).astimezone().isoformat()
    span = {"from": str(day), "to": str(day + timedelta(days=2)), "calendar": target["id"], "query": marker}
    if kind == "reminder":
        span["state"] = "all"
    def find():
        return call(kind, "list", span)["items"]
    print("START", kind, "日期" if day_only else "定时", marker, flush=True)
    assert not find()
    data = {"calendar": target["id"], "title": marker, "notes": "临时测试\n自动清理"}
    if kind == "event":
        data.update(start=str(day) if day_only else moment(14),
                    end=str(day + timedelta(days=1)) if day_only else moment(15), location="测试")
    else:
        data.update(due=str(day) if day_only else moment(14), priority=1)
    if not day_only:
        data["alarm"] = 10
    created_id = None
    try:
        created_id = call(kind, "create", data)["item"]["id"]
        assert created_id
        print("PASS 新增", flush=True)
        matches = find()
        assert len(matches) == 1 and matches[0]["id"] == created_id
        item = call(kind, "get", {"id": created_id})["item"]
        assert item["title"] == marker and item["notes"] == data["notes"] and item["calendar"] == target["id"]
        if kind == "event":
            assert item["start"] == data["start"] and item["end"] == data["end"] and item["location"] == "测试"
        else:
            assert item["due"] == data["due"] and item["priority"] == 1 and not item["completed"]
        if not day_only:
            assert item["alarms"], "提醒未保存"
            assert any(a.get("minutesBefore") == 10 or a.get("at") == (datetime.fromisoformat(moment(14)) - timedelta(minutes=10)).isoformat() for a in item["alarms"])
        print("PASS 跨进程查询和按 ID 回读", flush=True)
        ref = {"id": created_id, "expect": marker}
        call(kind, "update", {**ref, "expect": "错误标题", "title": marker + "-bad"}, error="conflict")
        changes = {"title": marker + "-ok", "alarm": None}
        if kind == "event":
            changes.update(start=moment(16), end=moment(17), location="已改")
        else:
            changes.update(due=moment(16), priority=5)
        call(kind, "update", {**ref, **changes})
        ref["expect"] = changes["title"]
        updated = call(kind, "get", {"id": created_id})["item"]
        assert updated["title"] == ref["expect"] and not updated["alarms"]
        if kind == "event":
            assert updated["start"] == moment(16) and updated["end"] == moment(17) and updated["location"] == "已改"
        else:
            assert updated["due"] == moment(16) and updated["priority"] == 5
            call(kind, "update", {**ref, "completed": True})
            assert call(kind, "get", {"id": created_id})["item"]["completed"]
            assert not call(kind, "list", {**span, "state": "open"})["items"]
            call(kind, "update", {**ref, "completed": False})
            assert not call(kind, "get", {"id": created_id})["item"]["completed"]
            print("PASS 完成与恢复", flush=True)
        print("PASS 冲突防护和修改", flush=True)
    finally:
        for item in find():
            if item["title"] in {marker, marker+"-ok", marker+"-bad"} and (not created_id or item["id"] == created_id):
                call(kind, "delete", {"id": item["id"], "expect": item["title"]})
        assert not find(), "有临时项目残留，按本次随机标记复查"
        if created_id:
            call(kind, "get", {"id": created_id}, error="notFound")
        print("PASS 清理及复查", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", choices=["event", "reminder"])
    parser.add_argument("--calendar")
    args = parser.parse_args()
    if args.live:
        for day_only in (False, True):
            live(args.live, args.calendar, day_only)
    else:
        smoke()
