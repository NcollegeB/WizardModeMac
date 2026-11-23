import AppKit
import ApplicationServices

func writeJSON(_ value: [String: Any], _ path: String) {
    let data = try! JSONSerialization.data(withJSONObject: value, options: [.prettyPrinted, .sortedKeys])
    try! data.write(to: URL(fileURLWithPath:path), options:.atomic)
}

final class ProbeButton: NSButton {
    var downs = 0
    override func mouseDown(with event: NSEvent) { downs += 1; super.mouseDown(with:event) }
}

final class Host: NSObject, NSApplicationDelegate {
    let path:String
    var window:NSWindow!
    var button:ProbeButton!
    var presses = 0
    init(_ path:String) { self.path=path }
    func applicationDidFinishLaunching(_ notification:Notification) {
        window=NSWindow(contentRect:NSRect(x:40,y:40,width:320,height:180),styleMask:[.titled],backing:.buffered,defer:false)
        window.title="WizardMode scratch input probe"
        button=ProbeButton(frame:NSRect(x:80,y:65,width:160,height:50))
        button.title="Scratch Press"
        button.setAccessibilityIdentifier("scratch-only-press")
        button.target=self;button.action=#selector(press)
        window.contentView!.addSubview(button)
        window.orderBack(nil)
        save()
        Timer.scheduledTimer(withTimeInterval:0.1,repeats:true) { _ in self.save() }
        Timer.scheduledTimer(withTimeInterval:8,repeats:false) { _ in NSApp.terminate(nil) }
    }
    @objc func press() { presses += 1;save() }
    func save() {
        writeJSON(["pid":ProcessInfo.processInfo.processIdentifier,"window":window.windowNumber,
                   "title":window.title,"downEvents":button.downs,"presses":presses],path)
    }
}

func readState(_ path:String) -> [String:Any]? {
    guard let data=try? Data(contentsOf:URL(fileURLWithPath:path)) else{return nil}
    return (try? JSONSerialization.jsonObject(with:data)) as? [String:Any]
}
func axValue(_ element:AXUIElement,_ key:String) -> CFTypeRef? {
    var result:CFTypeRef?
    return AXUIElementCopyAttributeValue(element,key as CFString,&result) == .success ? result:nil
}
func findScratchButton(_ app:AXUIElement) -> AXUIElement? {
    var queue=[app];var visits=0
    while !queue.isEmpty && visits < 100 {
        let e=queue.removeFirst();visits += 1
        if axValue(e,kAXIdentifierAttribute) as? String == "scratch-only-press" {return e}
        if let children=axValue(e,kAXChildrenAttribute) as? [AXUIElement] {queue += children}
    }
    return nil
}

if CommandLine.arguments.count > 1 && CommandLine.arguments[1] == "host" {
    let app=NSApplication.shared
    app.setActivationPolicy(.accessory)
    let host=Host(CommandLine.arguments[2]);app.delegate=host;app.run()
} else {
    let directory=URL(fileURLWithPath:CommandLine.arguments[1])
    try FileManager.default.createDirectory(at:directory,withIntermediateDirectories:true)
    let statePath=directory.appendingPathComponent("scratch-state-\(UUID().uuidString).json").path
    let outputPath=directory.appendingPathComponent("probe-result.json").path
    let child=Process();child.executableURL=URL(fileURLWithPath:CommandLine.arguments[0])
    child.arguments=["host",statePath];try child.run()
    defer { if child.isRunning { child.terminate();child.waitUntilExit() } }
    var state:[String:Any]?
    for _ in 0..<40 {state=readState(statePath);if state != nil {break};Thread.sleep(forTimeInterval:0.05)}
    guard let state, let pid=state["pid"] as? Int32, let window=state["window"] as? Int,
          pid == child.processIdentifier else {fatalError("Scratch window did not initialize")}
    let front=NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    let pointer=NSEvent.mouseLocation
    var results:[String:Any] = ["scratchPID":pid,"scratchWindow":window,"frontmostBefore":front,
                               "pointerBefore":[pointer.x,pointer.y],"AXTrusted":AXIsProcessTrusted(),
                               "postPermission":CGPreflightPostEventAccess()]
    guard front != pid, front != 0 else {fatalError("Scratch app became foreground; refusing input")}
    // Only the child launched immediately above is addressed. No global events,
    // private fields, activation, event taps, or pointer movements are used.
    if AXIsProcessTrusted() {
        let app=AXUIElementCreateApplication(pid);AXUIElementSetMessagingTimeout(app,0.5)
        if let button=findScratchButton(app) {
            let code=AXUIElementPerformAction(button,kAXPressAction as CFString)
            results["AXPressResult"]=code.rawValue
        } else {results["AXPressResult"]="scratch button not exposed"}
        Thread.sleep(forTimeInterval:0.25)
    } else {results["AXPressResult"]="not attempted: Accessibility permission absent"}
    results["afterAX"]=readState(statePath) ?? [:]
    let afterAXFront=NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    let afterAXPointer=NSEvent.mouseLocation
    results["frontmostAfterAX"]=afterAXFront;results["pointerAfterAX"]=[afterAXPointer.x,afterAXPointer.y]
    if CGPreflightPostEventAccess() && afterAXFront == front && afterAXPointer == pointer {
        let point=NSPoint(x:160,y:90)
        for type in [NSEvent.EventType.leftMouseDown,.leftMouseUp] {
            let event=NSEvent.mouseEvent(with:type,location:point,modifierFlags:[],timestamp:ProcessInfo.processInfo.systemUptime,
                                        windowNumber:window,context:nil,eventNumber:1,clickCount:1,pressure:type == .leftMouseDown ? 1:0)!
            guard let cg=event.cgEvent else {fatalError("NSEvent did not produce CGEvent")}
            cg.postToPid(pid)
        }
        results["addressedEventResult"]="posted one down/up pair to scratch PID only"
        Thread.sleep(forTimeInterval:0.4)
    } else {results["addressedEventResult"]="not attempted: permission absent or desktop state changed"}
    let finalPointer=NSEvent.mouseLocation
    results["finalState"]=readState(statePath) ?? [:]
    results["frontmostAfter"]=NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0
    results["pointerAfter"]=[finalPointer.x,finalPointer.y]
    results["pointerUnchanged"]=finalPointer == pointer
    results["frontmostUnchanged"]=(NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0) == front
    writeJSON(results,outputPath)
    print(String(data:try Data(contentsOf:URL(fileURLWithPath:outputPath)),encoding:.utf8)!)
}
