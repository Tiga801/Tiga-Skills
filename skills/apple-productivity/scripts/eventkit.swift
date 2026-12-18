import EventKit
import Foundation

typealias Object = [String: Any]
struct Failure: Error {
    let code: String
    let message: String
    init(_ code: String, _ message: String) { self.code = code; self.message = message }
}

let store = EKEventStore()
let local: Calendar = {
    var c = Calendar(identifier: .gregorian)
    c.timeZone = .current
    return c
}()
let dateOnly: DateFormatter = {
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.calendar = local
    f.timeZone = .current
    f.dateFormat = "yyyy-MM-dd"
    return f
}()
let iso: ISO8601DateFormatter = {
    let f = ISO8601DateFormatter()
    f.timeZone = .current
    return f
}()

func date(_ value: Any?) throws -> Date {
    guard let text = value as? String,
          let result = text.count == 10 ? dateOnly.date(from: text) : iso.date(from: text)
    else { throw Failure("invalid", "日期无效") }
    return result
}

func access(_ type: EKEntityType) -> String {
    switch EKEventStore.authorizationStatus(for: type) {
    case .fullAccess: return "full"
    case .writeOnly: return "writeOnly"
    case .restricted: return "restricted"
    case .denied: return "denied"
    default: return "unknown"
    }
}

func row(_ item: EKCalendarItem, detail: Bool) -> Object {
    var result: Object = ["id": item.calendarItemIdentifier, "title": item.title ?? "",
                          "calendar": item.calendar.calendarIdentifier, "recurring": item.hasRecurrenceRules]
    if let e = item as? EKEvent {
        let format: (Date) -> String = { e.isAllDay ? dateOnly.string(from: $0) : iso.string(from: $0) }
        result["start"] = format(e.startDate)
        result["end"] = format(e.endDate)
        result["location"] = e.location ?? ""
        result["hasAttendees"] = e.hasAttendees
    } else if let r = item as? EKReminder {
        result["priority"] = r.priority
        result["completed"] = r.isCompleted
        if let c = r.dueDateComponents, let d = local.date(from: c) {
            result["due"] = c.hour == nil ? dateOnly.string(from: d) : iso.string(from: d)
        }
    }
    if detail {
        result["notes"] = item.notes ?? ""
        result["alarms"] = (item.alarms ?? []).map { a -> Object in
            if let d = a.absoluteDate { return ["at": iso.string(from: d)] }
            if a.structuredLocation != nil { return ["locationBased": true] }
            return ["minutesBefore": Int(-a.relativeOffset / 60)]
        }
    }
    return result
}

func list(_ p: Object, _ type: EKEntityType, _ calendars: [EKCalendar]?) async throws -> Object {
    let start = try p["from"].map(date)
    let end = try p["to"].map(date)
    let query = p["query"] as? String
    let limit = p["limit"] as? Int ?? 50
    var items: [EKCalendarItem]
    if type == .event {
        guard let start, let end else { throw Failure("invalid", "缺少查询区间") }
        let pred = store.predicateForEvents(withStart: start, end: end, calendars: calendars)
        items = store.events(matching: pred).filter { $0.startDate < end && $0.endDate > start }
            .sorted { $0.startDate < $1.startDate }
    } else {
        let state = p["state"] as? String ?? "open"
        let pred = store.predicateForReminders(in: calendars)
        let reminders: [EKReminder]? = await withCheckedContinuation { continuation in
            store.fetchReminders(matching: pred) { continuation.resume(returning: $0) }
        }
        guard let reminders else { throw Failure("fetch", "无法读取提醒事项") }
        func due(_ r: EKReminder) -> Date? { r.dueDateComponents.flatMap { local.date(from: $0) } }
        items = reminders.filter { r in
            if state != "all" && r.isCompleted != (state == "done") { return false }
            guard let start, let end else { return true }
            guard let d = due(r) else { return false }
            return d >= start && d < end
        }.sorted { (due($0) ?? .distantFuture) < (due($1) ?? .distantFuture) }
    }
    if let query { items = items.filter { ($0.title ?? "").localizedCaseInsensitiveContains(query) } }
    return ["items": items.prefix(limit).map { row($0, detail: false) }, "total": items.count]
}

func assign(_ p: Object, _ item: EKCalendarItem) throws {
    if let text = p["title"] as? String { item.title = text }
    if let text = p["notes"] as? String { item.notes = text }
    if let e = item as? EKEvent {
        if let start = p["start"] as? String {
            let from = try date(start), to = try date(p["end"])
            guard from < to else { throw Failure("invalid", "结束时间必须晚于开始时间") }
            e.isAllDay = start.count == 10
            e.startDate = from
            e.endDate = to
        }
        if let text = p["location"] as? String { e.location = text }
    }
    if let r = item as? EKReminder {
        if let value = p["priority"] as? Int { r.priority = value }
        if let due = p["due"] {
            if due is NSNull {
                r.dueDateComponents = nil
                r.startDateComponents = nil
            } else {
                let allDay = (due as? String)?.count == 10
                let d = try date(due)
                var c = local.dateComponents(allDay ? [.year,.month,.day] : [.year,.month,.day,.hour,.minute], from: d)
                if !allDay { c.timeZone = .current }
                if r.startDateComponents == nil || r.startDateComponents == r.dueDateComponents ||
                    (r.startDateComponents.flatMap { local.date(from: $0) } ?? d) > d {
                    r.startDateComponents = c
                }
                r.dueDateComponents = c
            }
        }
        if let done = p["completed"] as? Bool { r.isCompleted = done }
    }
    if let alarm = p["alarm"] {
        if alarm is NSNull {
            item.alarms = []
        } else if let minutes = alarm as? Int {
            let offset = -Double(minutes) * 60
            if let r = item as? EKReminder {
                guard let c = r.dueDateComponents, c.hour != nil, let time = local.date(from: c)
                else { throw Failure("invalid", "请先指定提醒事项的到期时刻") }
                item.alarms = [EKAlarm(absoluteDate: time.addingTimeInterval(offset))]
            } else {
                item.alarms = [EKAlarm(relativeOffset: offset)]
            }
        }
    }
}

func handle(_ p: Object) async throws -> Object {
    guard let kind = p["kind"] as? String, ["event","reminder"].contains(kind),
          let action = p["action"] as? String else { throw Failure("invalid", "参数不完整") }
    let type: EKEntityType = kind == "event" ? .event : .reminder
    if action == "authorize" && access(type) != "full" {
        if type == .event { _ = try await store.requestFullAccessToEvents() }
        else { _ = try await store.requestFullAccessToReminders() }
    }
    let permission = access(type)
    if action == "status" || (action == "authorize" && permission == "full") {
        return ["access": permission, "timeZone": local.timeZone.identifier]
    }
    guard permission == "full" else { throw Failure("permission", "需要\(kind)完整访问权限，当前为 \(permission)") }
    let all = store.calendars(for: type)
    let defaultID = (type == .event ? store.defaultCalendarForNewEvents : store.defaultCalendarForNewReminders())?.calendarIdentifier
    if action == "calendars" {
        return ["calendars": all.map { c -> Object in
            ["id": c.calendarIdentifier, "name": c.title, "source": c.source?.title ?? "",
             "writable": c.allowsContentModifications, "default": c.calendarIdentifier == defaultID]
        }]
    }
    var selected: EKCalendar?
    if let id = p["calendar"] as? String {
        guard let c = all.first(where: { $0.calendarIdentifier == id }) else {
            throw Failure("notFound", "找不到该日历或列表，请刷新目录")
        }
        selected = c
    }
    if action == "list" { return try await list(p, type, selected.map { [$0] }) }
    let item: EKCalendarItem
    if action == "create" {
        guard let selected, selected.allowsContentModifications, let title = p["title"] as? String, !title.isEmpty else {
            throw Failure("invalid", "需要可写日历或列表和标题")
        }
        if type == .event {
            guard p["start"] != nil && p["end"] != nil else { throw Failure("invalid", "缺少起止时间") }
            item = EKEvent(eventStore: store)
        } else { item = EKReminder(eventStore: store) }
        item.calendar = selected
    } else {
        guard let id = p["id"] as? String, let found = store.calendarItem(withIdentifier: id),
              (type == .event ? found is EKEvent : found is EKReminder)
        else { throw Failure("notFound", "找不到该类型的记录，请刷新查询") }
        item = found
        if action == "get" { return ["item": row(item, detail: true)] }
        guard ["update","delete"].contains(action), let expected = p["expect"] as? String,
              expected == item.title else { throw Failure("conflict", "标题已变化，请重新核对") }
        guard item.calendar.allowsContentModifications, !item.hasRecurrenceRules, !item.hasAttendees,
              (item as? EKEvent)?.isDetached != true else {
            throw Failure("protected", "不修改只读、重复、例外或含参与人的项目")
        }
        if action == "update", let target = selected {
            guard item is EKReminder, target.allowsContentModifications,
                  target.source.sourceIdentifier == item.calendar.source.sourceIdentifier
            else { throw Failure("protected", "只允许移动到同账户的可写提醒列表") }
            guard let original = p["expectCalendar"] as? String, original == item.calendar.calendarIdentifier
            else { throw Failure("conflict", "原列表已变化，请重新核对") }
            item.calendar = target
        }
        if action == "delete" {
            if let e = item as? EKEvent { try store.remove(e, span: .thisEvent, commit: true) }
            if let r = item as? EKReminder { try store.remove(r, commit: true) }
            return ["deleted": id]
        }
    }
    try assign(p, item)
    if let e = item as? EKEvent { try store.save(e, span: .thisEvent, commit: true) }
    if let r = item as? EKReminder { try store.save(r, commit: true) }
    return ["item": row(item, detail: true)]
}

func respond(_ data: Object) -> Never {
    if let bytes = try? JSONSerialization.data(withJSONObject: data) {
        FileHandle.standardOutput.write(bytes)
    }
    exit(0)
}

Task {
    do {
        guard let input = try JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) as? Object
        else { throw Failure("invalid", "输入须为 JSON 对象") }
        var result = try await handle(input)
        result["ok"] = true
        respond(result)
    } catch let problem as Failure {
        respond(["ok": false, "error": problem.code, "message": problem.message])
    } catch {
        let e = error as NSError
        respond(["ok": false, "error": "eventkit", "message": "\(e.domain) \(e.code)"])
    }
}
dispatchMain()
