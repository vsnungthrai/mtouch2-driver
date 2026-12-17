import AppKit
import ApplicationServices
import CoreGraphics
import Darwin
import SwiftUI

// This panel only queries focused-element role metadata. It never reads field
// values, password contents, clipboard data, or physical keystrokes.
struct FocusInfo {
    var editable: Bool
    var token: String
    var bounds: CGRect? = nil
}

func focusedEditor() -> FocusInfo? {
    guard let front = NSWorkspace.shared.frontmostApplication,
          front.processIdentifier != getpid() else { return nil }
    let app = AXUIElementCreateApplication(front.processIdentifier)
    AXUIElementSetMessagingTimeout(app, 0.15)
    var focused: CFTypeRef?
    guard AXUIElementCopyAttributeValue(app, kAXFocusedUIElementAttribute as CFString, &focused) == .success,
          let focused = focused, CFGetTypeID(focused) == AXUIElementGetTypeID() else { return nil }
    let element = unsafeBitCast(focused, to: AXUIElement.self)
    var role: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, kAXRoleAttribute as CFString, &role) == .success,
          let role = role as? String else { return nil }
    let editable = [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role)
    var positionValue: CFTypeRef?
    var sizeValue: CFTypeRef?
    var bounds: CGRect?
    if editable,
       AXUIElementCopyAttributeValue(element,kAXPositionAttribute as CFString,&positionValue) == .success,
       AXUIElementCopyAttributeValue(element,kAXSizeAttribute as CFString,&sizeValue) == .success,
       let p = positionValue, let s = sizeValue,
       CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID() {
        var point = CGPoint.zero
        var size = CGSize.zero
        if AXValueGetValue(unsafeBitCast(p,to:AXValue.self),.cgPoint,&point),
           AXValueGetValue(unsafeBitCast(s,to:AXValue.self),.cgSize,&size) {
            bounds = CGRect(origin:point,size:size)
        }
    }
    return FocusInfo(editable: editable, token: "\(front.processIdentifier):\(CFHash(element))",bounds:bounds)
}

struct KeyboardPolicy {
    var always: Bool
    var dismissed: String?
    var alwaysDismissed = false
    var requested = false
    var changedAt = 0.0
    var lastInteraction = -Double.infinity

    mutating func interacting(now: Double) {
        lastInteraction = now
    }

    mutating func update(_ focus: FocusInfo?, now: Double) -> Bool? {
        if always { return !alwaysDismissed }
        guard let focus = focus else {
            // An unavailable AX response is not evidence that editing ended.
            if !requested { changedAt = now }
            return nil
        }
        if let old = dismissed, old != focus.token { dismissed = nil }
        let desired = focus.editable && dismissed != focus.token
        if desired != requested { requested = desired; changedAt = now }
        if !desired && now - lastInteraction < 3 { return nil }
        return now - changedAt >= (desired ? 0.15 : 2.0) ? desired : nil
    }

    mutating func dismiss(_ focus: FocusInfo?) {
        if always { alwaysDismissed = true } else { dismissed = focus?.token }
    }
}

final class KeyModel: ObservableObject {
    @Published var shift = false
    @Published var caps = false
    @Published var command = false
    @Published var option = false
    @Published var control = false
    var hide: () -> Void = {}
    var keyFrames: [CGRect] = []
    var geometryChanged: () -> Void = {}

    var flags: CGEventFlags {
        var value: CGEventFlags = []
        if shift { value.insert(.maskShift) }
        if command { value.insert(.maskCommand) }
        if option { value.insert(.maskAlternate) }
        if control { value.insert(.maskControl) }
        return value
    }

    func key(_ code: CGKeyCode, flags: CGEventFlags? = nil) {
        for down in [true, false] {
            guard let event = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down) else { continue }
            event.flags = down ? (flags ?? self.flags) : []
            event.post(tap: .cghidEventTap)
        }
        clearOneShot()
    }

    func type(_ normal: String, shifted: String, code: CGKeyCode) {
        if command || option || control { key(code); return }
        let letter = normal.count == 1 && normal.first!.isLetter
        let text = letter ? ((shift != caps) ? normal.uppercased() : normal) : (shift ? shifted : normal)
        let units = Array(text.utf16)
        for down in [true, false] {
            guard let event = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) else { continue }
            event.flags = []
            units.withUnsafeBufferPointer {
                event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: $0.baseAddress!)
            }
            event.post(tap: .cghidEventTap)
        }
        clearOneShot()
    }

    func clearOneShot() { shift = false; command = false; option = false; control = false }
    func label(_ normal: String, _ shifted: String) -> String {
        normal.first?.isLetter == true ? ((shift != caps) ? normal.uppercased() : normal) : (shift ? shifted : normal)
    }
}

struct KeySpec {
    var normal: String
    var shifted: String
    var code: CGKeyCode
}

final class KeyboardDragView: NSView {
    override func mouseDown(with event: NSEvent) { window?.performDrag(with:event) }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

struct KeyboardDragHandle: NSViewRepresentable {
    func makeNSView(context: Context) -> KeyboardDragView { KeyboardDragView() }
    func updateNSView(_ nsView: KeyboardDragView, context: Context) {}
}

func letters(_ text: String, _ codes: [CGKeyCode]) -> [KeySpec] {
    var result: [KeySpec] = []
    for (letter, code) in zip(text, codes) {
        result.append(KeySpec(normal:String(letter),shifted:String(letter).uppercased(),code:code))
    }
    return result
}

let numberRow: [KeySpec] = [
    KeySpec(normal:"1",shifted:"!",code:18), KeySpec(normal:"2",shifted:"@",code:19),
    KeySpec(normal:"3",shifted:"#",code:20), KeySpec(normal:"4",shifted:"$",code:21),
    KeySpec(normal:"5",shifted:"%",code:23), KeySpec(normal:"6",shifted:"^",code:22),
    KeySpec(normal:"7",shifted:"&",code:26), KeySpec(normal:"8",shifted:"*",code:28),
    KeySpec(normal:"9",shifted:"(",code:25), KeySpec(normal:"0",shifted:")",code:29),
    KeySpec(normal:"-",shifted:"_",code:27), KeySpec(normal:"=",shifted:"+",code:24)
]
let topRow = letters("qwertyuiop", [12,13,14,15,17,16,32,34,31,35]) + [
    KeySpec(normal:"[",shifted:"{",code:33), KeySpec(normal:"]",shifted:"}",code:30)
]
let middleRow = letters("asdfghjkl", [0,1,2,3,5,4,38,40,37]) + [
    KeySpec(normal:";",shifted:":",code:41), KeySpec(normal:"'",shifted:"\"",code:39)
]
let bottomRow = letters("zxcvbnm", [6,7,8,9,11,45,46]) + [
    KeySpec(normal:",",shifted:"<",code:43), KeySpec(normal:".",shifted:">",code:47),
    KeySpec(normal:"/",shifted:"?",code:44), KeySpec(normal:"\\",shifted:"|",code:42)
]
let rows: [[KeySpec]] = [numberRow, topRow, middleRow, bottomRow]

struct KeyFramesPreference: PreferenceKey {
    static var defaultValue: [String:CGRect] = [:]
    static func reduce(value: inout [String:CGRect], nextValue: () -> [String:CGRect]) {
        value.merge(nextValue(),uniquingKeysWith: { _, new in new })
    }
}

extension View {
    func keyFrame(_ id: String) -> some View {
        background(GeometryReader { geometry in
            Color.clear.preference(key:KeyFramesPreference.self,
                value:[id:geometry.frame(in:.named("keyboard"))])
        })
    }
}

struct TouchKeys: View {
    @ObservedObject var model: KeyModel
    func button(_ title: String, active: Bool = false, width: CGFloat? = nil,
                action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title).font(.system(size:20, weight:.medium))
                .frame(maxWidth:.infinity, minHeight:72).frame(width:width)
                .background(active ? Color.green.opacity(0.55) : Color.white.opacity(0.12))
                .clipShape(RoundedRectangle(cornerRadius:8))
                .contentShape(Rectangle())
                .keyFrame(title.lowercased())
        }.buttonStyle(.plain)
    }
    var body: some View {
        VStack(spacing:8) {
            HStack {
                Button("Esc") { model.key(53) }.buttonStyle(.bordered).keyFrame("esc")
                HStack {
                    Text("Touch keyboard").font(.system(size:15,weight:.semibold))
                    Spacer()
                    Text("Drag here to move").font(.system(size:12)).foregroundStyle(.secondary)
                }.frame(maxWidth:.infinity,minHeight:26).overlay(KeyboardDragHandle())
                Button("Hide") { model.hide() }.buttonStyle(.bordered).keyFrame("hide")
            }.padding(.bottom,2)
            ForEach(rows.indices, id:\.self) { row in
                HStack(spacing:6) {
                    if row == 1 { button("Tab",width:90) { model.key(48) } }
                    if row == 2 { button("Caps",active:model.caps,width:110) { model.caps.toggle() } }
                    if row == 3 { button("Shift",active:model.shift,width:110) { model.shift.toggle() } }
                    ForEach(rows[row].indices, id:\.self) { col in
                        let key = rows[row][col]
                        button(model.label(key.normal,key.shifted)) { model.type(key.normal,shifted:key.shifted,code:key.code) }
                    }
                    if row == 0 { button("Delete",width:120) { model.key(51) } }
                    if row == 2 { button("Return",width:130) { model.key(36) } }
                }
            }
            HStack(spacing:6) {
                button("Ctrl",active:model.control,width:75) { model.control.toggle() }
                button("Option",active:model.option,width:85) { model.option.toggle() }
                button("⌘",active:model.command,width:70) { model.command.toggle() }
                button("Space") { model.type(" ",shifted:" ",code:49) }
                button("←",width:65) { model.key(123) }
                button("↑",width:65) { model.key(126) }
                button("↓",width:65) { model.key(125) }
                button("→",width:65) { model.key(124) }
            }
        }.padding(14).frame(maxWidth:.infinity,maxHeight:.infinity,alignment:.top)
            .background(Color(red:0.07,green:0.10,blue:0.14)).preferredColorScheme(.dark)
            .coordinateSpace(name:"keyboard")
            .onPreferenceChange(KeyFramesPreference.self) { frames in
                model.keyFrames = Array(frames.values)
                model.geometryChanged()
            }
    }
}

final class TouchPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class TouchHostingView<Content: View>: NSHostingView<Content> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class KeyboardApp: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model = KeyModel()
    var panel: TouchPanel!
    var policy: KeyboardPolicy
    var lastFocus: FocusInfo?
    var visible = false
    var timer: Timer?
    var signalSource: DispatchSourceSignal?
    var previousApplication: NSRunningApplication?
    var lastGeometryUpdate = 0.0
    let geometryURL = URL(fileURLWithPath:CommandLine.arguments[0]).deletingLastPathComponent()
        .appendingPathComponent("touch-keyboard.json")
    let displayID: CGDirectDisplayID?

    init(always: Bool, displayID: CGDirectDisplayID?, previous: NSRunningApplication?) {
        policy = KeyboardPolicy(always:always)
        self.displayID = displayID
        previousApplication = previous
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let screens = NSScreen.screens
        let screen = screens.first { ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value == displayID }
            ?? NSScreen.main ?? screens.first!
        let area = screen.visibleFrame
        let width = min(area.width * 0.96, 1800.0)
        let height = 466.0
        let rect = NSRect(x:area.midX-width/2,y:area.minY+12,width:width,height:height)
        panel = TouchPanel(contentRect:rect,styleMask:[.nonactivatingPanel,.titled,.resizable],backing:.buffered,defer:false)
        panel.title = "MTouch2 touch keyboard"
        panel.titleVisibility = .hidden
        panel.titlebarAppearsTransparent = true
        for button in [NSWindow.ButtonType.closeButton,.miniaturizeButton,.zoomButton] {
            panel.standardWindowButton(button)?.isHidden = true
        }
        panel.isMovableByWindowBackground = false
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary]
        panel.minSize = NSSize(width:960,height:466)
        panel.delegate = self
        panel.contentView = TouchHostingView(rootView:TouchKeys(model:model))
        model.hide = { [weak self] in self?.dismiss() }
        model.geometryChanged = { [weak self] in self?.publishGeometry() }
        timer = Timer(timeInterval:0.2,repeats:true) { [weak self] _ in self?.tick() }
        RunLoop.main.add(timer!,forMode:.common)
        signal(SIGTERM,SIG_IGN)
        signalSource = DispatchSource.makeSignalSource(signal:SIGTERM,queue:.main)
        signalSource?.setEventHandler { NSApp.terminate(nil) }
        signalSource?.resume()
        print("KEYBOARD_READY \(policy.always ? "always" : "auto")")
        tick()
        DispatchQueue.main.async { [weak self] in self?.restoreEditingApplication() }
    }

    func tick() {
        let now = ProcessInfo.processInfo.systemUptime
        if visible && panel.frame.contains(NSEvent.mouseLocation) {
            policy.interacting(now:now)
        }
        if let front = NSWorkspace.shared.frontmostApplication {
            if front.processIdentifier == getpid(), previousApplication != nil {
                restoreEditingApplication()
                return
            }
            if front.processIdentifier != getpid() { previousApplication = front }
        }
        // A panel must not reposition or disappear between mouse-down and
        // mouse-up. Only the dedicated header handles deliberate window drags.
        if CGEventSource.buttonState(.combinedSessionState,button:.left) {
            if visible && ProcessInfo.processInfo.systemUptime-lastGeometryUpdate > 0.5 { publishGeometry() }
            return
        }
        let focus = focusedEditor()
        if let focus = focus { lastFocus = focus }
        if let desired = policy.update(focus,now:now), desired != visible {
            visible = desired
            if desired { position(awayFrom:focus); panel.orderFrontRegardless(); publishGeometry() }
            else { panel.orderOut(nil); clearGeometry() }
            print(desired ? "KEYBOARD_VISIBLE" : "KEYBOARD_HIDDEN")
        }
        // Keep the position fixed throughout an editing session. Web apps may
        // replace AX elements while typing; that must not move keys under fingers.
        if visible && ProcessInfo.processInfo.systemUptime-lastGeometryUpdate > 0.5 { publishGeometry() }
    }
    func position(awayFrom focus: FocusInfo?) {
        guard let screen = panel.screen ?? NSScreen.main else { return }
        let area = screen.visibleFrame
        var frame = panel.frame
        frame.origin = NSPoint(x:area.midX-frame.width/2,y:area.minY+12)
        if let field = focus?.bounds, field.height < area.height * 0.6 {
            let mainHeight = NSScreen.screens.first(where: {
                ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value == CGMainDisplayID()
            })?.frame.height ?? area.height
            let editor = NSRect(x:field.minX,y:mainHeight-field.maxY,width:field.width,height:field.height)
            if frame.intersects(editor) { frame.origin.y = area.maxY-frame.height-12 }
        }
        panel.setFrame(frame,display:true)
        publishGeometry()
    }
    func dismiss() {
        policy.dismiss(lastFocus)
        visible = false
        panel.orderOut(nil)
        clearGeometry()
        print("KEYBOARD_HIDDEN")
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool { dismiss(); return false }
    func applicationDidBecomeActive(_ notification: Notification) {
        DispatchQueue.main.async { [weak self] in self?.restoreEditingApplication() }
    }
    func restoreEditingApplication() {
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == getpid(),
              let previous = previousApplication, !previous.isTerminated,
              previous.processIdentifier != getpid() else { return }
        let app = AXUIElementCreateApplication(previous.processIdentifier)
        if AXUIElementSetAttributeValue(app,kAXFrontmostAttribute as CFString,kCFBooleanTrue) != .success {
            _ = previous.activate(options:[])
        }
    }
    func windowDidMove(_ notification: Notification) { publishGeometry() }
    func windowDidResize(_ notification: Notification) { publishGeometry() }
    func applicationWillTerminate(_ notification: Notification) { clearGeometry() }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func publishGeometry() {
        guard visible, let panel = panel else { return }
        let mainHeight = NSScreen.screens.first(where: {
            ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value == CGMainDisplayID()
        })?.frame.height ?? NSScreen.main?.frame.height ?? 0
        let frame = panel.frame
        let x = frame.minX, y = mainHeight-frame.maxY
        let content = panel.convertToScreen(panel.contentLayoutRect)
        let keyY = mainHeight-content.maxY
        // Exclude the middle header's drag handle, but protect all key rows,
        // Esc, and Hide from sensor jitter turning their taps into drags.
        let regions: [[Double]] = [
            [x+8,y+52,frame.width-16,max(1,frame.height-60)],
            [x+8,y+6,90,44], [frame.maxX-100,y+6,92,44]
        ]
        let payload: [String:Any] = ["pid":Int(getpid()),"timestamp":Date().timeIntervalSince1970,
                                     "tap_regions":regions,
                                     "key_regions":model.keyFrames.map {
                                         [(x+$0.minX).rounded(),(keyY+$0.minY).rounded(),
                                          $0.width.rounded(),$0.height.rounded()]
                                     }]
        if let data = try? JSONSerialization.data(withJSONObject:payload) {
            try? data.write(to:geometryURL,options:.atomic)
        }
        lastGeometryUpdate = ProcessInfo.processInfo.systemUptime
    }

    func clearGeometry() {
        guard let data = try? Data(contentsOf:geometryURL),
              let value = try? JSONSerialization.jsonObject(with:data) as? [String:Any],
              value["pid"] as? Int == Int(getpid()) else { return }
        try? FileManager.default.removeItem(at:geometryURL)
    }
}

func selfTest() {
    let a = FocusInfo(editable:true,token:"field-a")
    let b = FocusInfo(editable:false,token:"button")
    var policy = KeyboardPolicy(always:false)
    assert(policy.update(a,now:0) == nil)
    assert(policy.update(a,now:0.2) == true)
    assert(policy.update(b,now:0.3) == nil)
    assert(policy.update(b,now:1.2) == nil)
    assert(policy.update(a,now:1.3) == nil)
    assert(policy.update(a,now:1.5) == true)
    _ = policy.update(b,now:1.6)
    assert(policy.update(nil,now:3.5) == nil)
    assert(policy.update(b,now:4) == nil)
    assert(policy.update(b,now:6.1) == false)
    policy.interacting(now:6.2)
    assert(policy.update(b,now:8) == nil)
    assert(policy.update(b,now:9.3) == false)
    policy.dismiss(a)
    assert(policy.update(a,now:10) == false)
    _ = policy.update(b,now:10.1)
    _ = policy.update(a,now:10.2)
    assert(policy.update(a,now:10.5) == true)
    var always = KeyboardPolicy(always:true)
    assert(always.update(nil,now:0) == true)
    always.dismiss(nil)
    assert(always.update(nil,now:1) == false)
    print("Keyboard policy checks passed")
}

@main struct Main {
    static func main() {
        setbuf(stdout,nil)
        let args = CommandLine.arguments
        if args.contains("--self-test") { selfTest(); return }
        if args.contains("--check") {
            print("Keyboard posting permission: \(CGPreflightPostEventAccess())")
            print("Focus accessibility permission: \(AXIsProcessTrusted())")
            print("Editable focus detected: \(focusedEditor()?.editable.description ?? "unavailable")")
            return
        }
        guard CGPreflightPostEventAccess(), AXIsProcessTrusted() else {
            print("KEYBOARD_ERROR Enable Accessibility for the app running this keyboard")
            exit(1)
        }
        var display: CGDirectDisplayID?
        if let index = args.firstIndex(of:"--display"), index + 1 < args.count { display = UInt32(args[index+1]) }
        let previous = NSWorkspace.shared.frontmostApplication
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let delegate = KeyboardApp(always:args.contains("--always"),displayID:display,previous:previous)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
