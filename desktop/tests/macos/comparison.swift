import AppKit
import ApplicationServices

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

let args = Array(CommandLine.arguments.dropFirst())
guard args.count >= 2, let pid = Int32(args[1]) else { fail("用法：comparison <操作> <PID> …") }
let app = AXUIElementCreateApplication(pid)
func value(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var result: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, key as CFString, &result) == .success ? result : nil
}
func front() {
    guard let running = NSRunningApplication(processIdentifier: pid) else { fail("应用已退出") }
    if running.isActive { return }
    let activate = Process()
    activate.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
    activate.arguments = ["-e", "tell application \"System Events\" to set frontmost of first process whose unix id is \(pid) to true"]
    try? activate.run()
    activate.waitUntilExit()
    Thread.sleep(forTimeInterval: 0.10)
}
func window() -> AXUIElement {
    if let windows = value(app, kAXWindowsAttribute) as? [AXUIElement], let window = windows.first { return window }
    fail("找不到应用窗口")
}
func key(_ code: UInt16, _ flags: CGEventFlags = []) {
    for down in [true, false] {
        let event = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down)!
        event.flags = flags
        event.post(tap: .cghidEventTap)
    }
}
func click(_ x: Double, _ y: Double) {
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: x, y: y),
            mouseButton: .left)?.post(tap: .cghidEventTap)
    for event in [CGEventType.leftMouseDown, .leftMouseUp] {
        CGEvent(mouseEventSource: nil, mouseType: event, mouseCursorPosition: CGPoint(x: x, y: y),
                mouseButton: .left)?.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: 0.025)
    }
}
func position(_ element: AXUIElement) -> CGPoint? {
    guard let raw = value(element, kAXPositionAttribute), CFGetTypeID(raw) == AXValueGetTypeID() else { return nil }
    var point = CGPoint.zero
    return AXValueGetValue(raw as! AXValue, .cgPoint, &point) ? point : nil
}
func size(_ element: AXUIElement) -> CGSize? {
    guard let raw = value(element, kAXSizeAttribute), CFGetTypeID(raw) == AXValueGetTypeID() else { return nil }
    var size = CGSize.zero
    return AXValueGetValue(raw as! AXValue, .cgSize, &size) ? size : nil
}
func dump(_ element: AXUIElement, _ level: Int) {
    if level > 22 { return }
    let role = value(element, kAXRoleAttribute) as? String ?? ""
    let labels = [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXIdentifierAttribute]
        .compactMap { value(element, $0) as? String }.filter { !$0.isEmpty }
    if !labels.isEmpty, let pos = position(element), let dimensions = size(element) {
        print("\(String(repeating: " ", count: level))\(role) \(pos.x),\(pos.y) \(dimensions.width)x\(dimensions.height) \(labels.joined(separator: " | ").prefix(300))")
    }
    for child in value(element, kAXChildrenAttribute) as? [AXUIElement] ?? [] { dump(child, level + 1) }
}
switch args[0] {
case "front":
    front()
case "frontmost":
    print(NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0)
case "window":
    let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
        as? [[String: Any]] ?? []
    guard let row = windows.first(where: { $0["kCGWindowOwnerPID"] as? Int32 == pid && $0["kCGWindowLayer"] as? Int == 0 }),
          let bounds = row["kCGWindowBounds"] else { fail("找不到已显示窗口") }
    let result: [String: Any] = ["id": row["kCGWindowNumber"]!, "bounds": bounds]
    print(String(decoding: try JSONSerialization.data(withJSONObject: result), as: UTF8.self))
case "resize":
    front()
    var size = CGSize(width: Double(args[2])!, height: Double(args[3])!)
    let result = AXUIElementSetAttributeValue(window(), kAXSizeAttribute as CFString, AXValueCreate(.cgSize, &size)!)
    if result != .success { fail("调整窗口尺寸失败：\(result.rawValue)") }
    var center = CGPoint(x: (NSScreen.main!.frame.width - size.width) / 2, y: 80)
    _ = AXUIElementSetAttributeValue(window(), kAXPositionAttribute as CFString, AXValueCreate(.cgPoint, &center)!)
case "ax":
    dump(window(), 0)
case "click":
    front()
    guard let origin = position(window()) else { fail("无法读取窗口位置") }
    click(origin.x + Double(args[2])!, origin.y + Double(args[3])!)
case "key":
    front()
    key(UInt16(args[2])!, CGEventFlags(rawValue: args.count > 3 ? UInt64(args[3])! : 0))
    Thread.sleep(forTimeInterval: 0.12)
case "scroll":
    front()
    guard let origin = position(window()) else { fail("无法读取窗口位置") }
    let location = CGPoint(x: origin.x + Double(args[2])!, y: origin.y + Double(args[3])!)
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: location,
            mouseButton: .left)?.post(tap: .cghidEventTap)
    for delta: Int32 in [8, -8, 8, -8] {
        for _ in 0..<8 {
            let event = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1,
                                wheel1: delta, wheel2: 0, wheel3: 0)
            event?.location = location
            event?.post(tap: .cghidEventTap)
            Thread.sleep(forTimeInterval: 0.018)
        }
    }
case "text":
    front()
    let text = Array(args[2].utf16)
    for char in text {
        if let event = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true) {
            event.keyboardSetUnicodeString(stringLength: 1, unicodeString: [char])
            event.post(tap: .cghidEventTap)
        }
    }
case "paste":
    front()
    let board = NSPasteboard.general
    let backup = (board.pasteboardItems ?? []).map { item in
        item.types.compactMap { type in item.data(forType: type).map { (type, $0) } }
    }
    board.clearContents()
    board.setString(args[2], forType: .string)
    let testChange = board.changeCount
    key(9, .maskCommand)
    Thread.sleep(forTimeInterval: 0.25)
    if testChange == board.changeCount {
        let restored = backup.map { pairs in
            let item = NSPasteboardItem()
            for (type, data) in pairs { item.setData(data, forType: type) }
            return item
        }
        board.clearContents()
        if !restored.isEmpty { board.writeObjects(restored) }
    }
case "close":
    front()
    guard let close = value(window(), kAXCloseButtonAttribute) else { fail("找不到窗口关闭按钮") }
    let result = AXUIElementPerformAction(close as! AXUIElement, kAXPressAction as CFString)
    if result != .success { fail("关闭窗口失败：\(result.rawValue)") }
default:
    fail("未知操作")
}
