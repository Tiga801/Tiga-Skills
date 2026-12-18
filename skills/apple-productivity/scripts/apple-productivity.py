"""构建并运行本机 EventKit 助手。请求和结果通过仅本用户可读的临时文件传递。"""
import argparse
import hashlib
import json
import os
import platform
import plistlib
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

SOURCE = Path(__file__).resolve().with_name("eventkit.swift")
ROOT = Path.home() / "Library/Application Support/Tiga/apple-productivity"
INFO = {
    "CFBundleIdentifier": "local.tiga.apple-productivity",
    "CFBundleName": "Apple Productivity",
    "CFBundleDisplayName": "Apple Productivity",
    "CFBundleExecutable": "apple-productivity",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1",
    "LSMinimumSystemVersion": "14.0",
    "LSUIElement": True,
    "NSCalendarsFullAccessUsageDescription": "按你的指令在本机查询、创建、修改和删除日历日程。",
    "NSRemindersFullAccessUsageDescription": "按你的指令在本机管理提醒事项、到期时间、优先级和完成状态。",
}


def build():
    info = plistlib.dumps(INFO)
    digest = hashlib.sha256(info + SOURCE.read_bytes() + platform.machine().encode()).hexdigest()[:16]
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    app = ROOT / digest / "apple-productivity.app"
    if not app.exists():
        with tempfile.TemporaryDirectory(dir=ROOT) as work:
            stage = Path(work) / "apple-productivity.app"
            binary = stage / "Contents/MacOS/apple-productivity"
            binary.parent.mkdir(parents=True)
            (stage / "Contents/Info.plist").write_bytes(info)
            subprocess.run(["/usr/bin/xcrun", "swiftc", "-target", platform.machine()+"-apple-macosx14.0",
                            "-swift-version", "5", str(SOURCE), "-o", str(binary)], check=True)
            subprocess.run(["/usr/bin/codesign", "--sign", "-", "--force", str(stage)], check=True)
            app.parent.mkdir(mode=0o700, exist_ok=True)
            try:
                stage.rename(app)
            except OSError:
                if not app.is_dir():
                    raise
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True)
    return app


def normalized(value):
    if not isinstance(value, str):
        raise ValueError("日期须为字符串")
    if len(value) == 10:
        return date.fromisoformat(value).isoformat()
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None or instant.microsecond or instant.second:
        raise ValueError("定时请使用带时区、精确到分钟的 ISO 8601 时间")
    return instant.astimezone().isoformat()


def validate(kind, action, data):
    if not isinstance(data, dict):
        raise ValueError("参数须为 JSON 对象")
    event = kind == "event"
    operation = "create" if action == "check" else action
    fields = {"title", "notes", "alarm"} | ({"start", "end", "location"} if event else {"due", "priority", "completed"})
    moving = not event and action == "update" and "calendar" in data
    if moving:
        fields.add("calendar")
    allowed = {
        "status": set(), "authorize": set(), "calendars": set(),
        "list": {"from", "to", "query", "limit", "calendar"} | (set() if event else {"state"}),
        "get": {"id"}, "create": fields | {"calendar"},
        "update": fields | {"id", "expect"}, "delete": {"id", "expect"},
    }[operation]
    if moving:
        allowed.add("expectCalendar")
    if event and action in ("check", "create"):
        allowed = allowed | {"project"}
        if action == "create":
            allowed.add("allowConflict")
        if "allowConflict" in data and type(data["allowConflict"]) is not bool:
            raise ValueError("allowConflict 需要布尔值")
        if "project" in data and (not isinstance(data["project"], str) or not data["project"].strip()):
            raise ValueError("项目名称不能为空")
    if data.keys() - allowed:
        raise ValueError("存在不支持的参数，请检查操作和字段")
    required = {"get": {"id"}, "delete": {"id", "expect"}, "update": {"id", "expect"},
                "create": {"title", "calendar"} | ({"start", "end"} if event else set())}.get(operation, set())
    if moving:
        required.add("expectCalendar")
    if not required <= data.keys() or (action == "update" and not fields.intersection(data)):
        raise ValueError("缺少必要参数或修改字段")
    for key in data.keys() & {"title", "notes", "location", "query", "id", "expect", "calendar", "expectCalendar"}:
        if not isinstance(data[key], str) or (key not in {"notes", "location"} and not data[key].strip()):
            raise ValueError(f"{key} 需要有效文本")
    for key, low, high in (("alarm", 0, 525600), ("limit", 1, 300), ("priority", 0, 9)):
        if key in data and not (key == "alarm" and data[key] is None):
            if type(data[key]) is not int or not low <= data[key] <= high:
                raise ValueError(f"{key} 需要 {low} 到 {high} 的整数")
    if "completed" in data and type(data["completed"]) is not bool:
        raise ValueError("completed 需要布尔值")
    if "due" in data and data["due"] is not None:
        data["due"] = normalized(data["due"])
    if not event and data.get("alarm") is not None and ("due" in data or action == "create"):
        if not data.get("due") or len(data["due"]) == 10:
            raise ValueError("定时通知需要包含时刻的 due")
    if "start" in data or "end" in data:
        if not {"start", "end"} <= data.keys():
            raise ValueError("同时提供 start 和 end")
        start, end = (normalized(data[k]) for k in ("start", "end"))
        if (len(start) == 10) != (len(end) == 10) or datetime.fromisoformat(start) >= datetime.fromisoformat(end):
            raise ValueError("起止格式应相同，结束应晚于开始")
        data.update(start=start, end=end)
    if action == "list":
        if data.get("state", "open") not in {"open", "done", "all"}:
            raise ValueError("state 应为 open、done 或 all")
        if "from" in data or "to" in data or event:
            if not {"from", "to"} <= data.keys():
                raise ValueError("请提供 from 和 to 日期")
            first, last = (date.fromisoformat(data[k]) for k in ("from", "to"))
            if not timedelta(0) < last - first <= timedelta(days=366):
                raise ValueError("日期范围应为 1 至 366 天，右端不含")
            data.update({"from": str(first), "to": str(last)})
    return {"kind": kind, "action": action, **data}


def execute(request):
    app = build()
    with tempfile.TemporaryDirectory(prefix="apple-productivity-") as work:
        src, dest = (Path(work) / name for name in ("input", "output"))
        src.write_text(json.dumps(request), encoding="utf-8")
        dest.touch()
        # open -W 可能在短进程退出后才开始等待。只启动一次，仅读取完整响应。
        subprocess.run(["/usr/bin/open", "-n", "-g", "--stdin", str(src),
                        "--stdout", str(dest), str(app)], check=True, timeout=15)
        deadline = time.monotonic() + (150 if request["action"] == "authorize" else 45)
        while time.monotonic() < deadline:
            raw = dest.read_bytes()
            if raw.endswith(b"}"):
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    pass
            time.sleep(0.05)
        raise TimeoutError("助手未返回完整结果")


def schedule(req):
    """跨日历查重。全天日程仅作提示，定时日程另查重叠与会议间隔。"""
    preview = req["action"] == "check"
    project = req.pop("project", "").strip()
    title = req["title"].strip()
    if project and not title.startswith(project + " · "):
        title = f"{project} · {title}"
    req["title"] = title
    allow = req.pop("allowConflict", False)
    all_day = len(req["start"]) == 10
    start, end = (datetime.fromisoformat(req[k]) for k in ("start", "end"))
    gap = timedelta(minutes=10)
    first = start.date() if all_day else (start - gap).date()
    last = end.date() if all_day else (end + gap).date() + timedelta(days=1)
    if (last - first).days > 366:
        return {"ok": False, "error": "invalid", "message": "预检范围含缓冲最多 366 天"}
    span = {"from": str(first), "to": str(last), "limit": 300}
    result = execute(validate("event", "list", span))
    if not result.get("ok"):
        return result
    if result["total"] > len(result["items"]):
        return {"ok": False, "error": "incomplete", "message": "日程过多，无法完整核对，未写入"}

    def meeting(name):
        return any(word in name.casefold() for word in (
            "会议", "开会", "组会", "例会", "评审", "周会", "晨会", "面试", "meeting", "metting"))

    # 提示只覆盖实际占用的本地日期，排除会议缓冲和恰好在午夜结束的次日。
    final_day = (end - timedelta(microseconds=1)).date()
    conflicts, duplicates, all_day_events = [], [], []
    for item in result["items"]:
        a, b = (datetime.fromisoformat(item[k]) for k in ("start", "end"))
        if b <= a:
            continue
        entry = {k: item[k] for k in ("id", "title", "calendar", "start", "end")}
        item_all_day = len(item["start"]) == 10
        if item_all_day and a.date() <= final_day and b.date() > start.date():
            all_day_events.append(entry)
        if item_all_day != all_day:
            continue
        if start == a and end == b and title.casefold() == item["title"].strip().casefold():
            duplicates.append(entry)
        if all_day:
            continue
        if start < b and end > a:
            reason = "overlap"
        elif (meeting(title) and (meeting(item["title"]) or item.get("hasAttendees"))
              and start - gap < b and end + gap > a):
            reason = "meetingGap"
        else:
            continue
        conflicts.append(entry | {"reason": reason})
    if preview:
        return {"ok": True, "title": title, "conflicts": conflicts,
                "duplicates": duplicates, "allDayEvents": all_day_events}
    if duplicates:
        return {"ok": False, "error": "duplicate", "duplicates": duplicates,
                "message": "已有同标题、同起止时间的日程，未重复创建"}
    if conflicts and not allow:
        return {"ok": False, "error": "scheduleConflict", "conflicts": conflicts,
                "message": "已有日程重叠或会议间隔不足十分钟，尚未创建"}
    return execute(req)


def prepare_reminder(req):
    """由 Agent 选定目标，写入前独立核对列表和跨列表的未完成事项。"""
    result = execute({"kind": "reminder", "action": "calendars"})
    if not result.get("ok"):
        return result
    target = next((c for c in result["calendars"] if c["id"] == req["calendar"]), None)
    if not target or not target["writable"]:
        return {"ok": False, "error": "notFound" if not target else "protected",
                "message": "目标列表不存在或不可写，请重新核对"}
    title = req["title"].strip().casefold()
    query = {"kind": "reminder", "action": "list", "query": req["title"].strip(),
             "state": "open", "limit": 300}
    if req.get("due"):
        day = date.fromisoformat(req["due"][:10])
        query.update({"from": str(day), "to": str(day + timedelta(days=1))})
    found = execute(query)
    if not found.get("ok"):
        return found
    if found["total"] > len(found["items"]):
        return {"ok": False, "error": "incomplete", "message": "候选过多，未完成查重，未写入"}
    duplicates = [i for i in found["items"]
                  if i["title"].strip().casefold() == title and i.get("due") == req.get("due")]
    if req["action"] == "check":
        return {"ok": True, "calendar": target, "title": req["title"], "duplicates": duplicates}
    if duplicates:
        return {"ok": False, "error": "duplicate", "message": "已有同标题同到期时间的待办，未重复创建",
                "duplicates": duplicates}
    return execute(req)


def main():
    parser = argparse.ArgumentParser(description="通过本机 EventKit 管理日历与提醒事项")
    parser.add_argument("kind", choices=["event", "reminder"])
    parser.add_argument("action", choices=["status", "authorize", "calendars", "list", "get", "check", "create", "update", "delete"])
    parser.add_argument("data", nargs="?", default="{}", help="JSON 参数，- 表示从标准输入读取")
    args = parser.parse_args()
    try:
        req = validate(args.kind, args.action, json.loads(sys.stdin.read() if args.data == "-" else args.data))
    except (ValueError, TypeError, OverflowError):
        reply = {"ok": False, "error": "invalid", "message": "参数或时间格式有误，请检查技能中的字段说明"}
    else:
        try:
            if args.action in ("check", "create"):
                reply = schedule(req) if args.kind == "event" else prepare_reminder(req)
            else:
                reply = execute(req)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
            reply = {"ok": False, "error": "launch", "message": f"{type(exc).__name__}，请先检查授权和实际结果，勿直接重试写入"}
    print(json.dumps(reply, ensure_ascii=False))
    return 0 if reply.get("ok") else 1


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
