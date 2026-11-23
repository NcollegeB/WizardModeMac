// Samples the frontmost app and pointer position, and copies duel lines from the
// game's own log, so a background trial can be checked afterwards.
// usage: monitor <seconds> <out.jsonl>
import AppKit
import Foundation

let args = CommandLine.arguments
let seconds = Double(args[1]) ?? 60
let out = FileHandle(forWritingAtPath: { FileManager.default.createFile(atPath: args[2], contents: nil); return args[2] }())!
let logURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
    "Library/Application Support/Wizard101/Bottles/wizard101/drive_c/ProgramData/KingsIsle Entertainment/Wizard101/Bin/WizardClient.log")
let log = try? FileHandle(forReadingFrom: logURL)
_ = try? log?.seekToEnd()
var partial = Data()
let formatter = ISO8601DateFormatter()
formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
func emit(_ object: [String: Any]) {
    var o = object
    o["t"] = formatter.string(from: Date())
    out.write(try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]))
    out.write("\n".data(using: .utf8)!)
}
let end = Date().addingTimeInterval(seconds)
while Date() < end {
    let front = NSWorkspace.shared.frontmostApplication
    let p = NSEvent.mouseLocation
    emit(["kind": "sample", "front": front?.localizedName ?? "?", "frontBundle": front?.bundleIdentifier ?? "?",
          "gameFront": front?.bundleIdentifier == "com.kingsisle.wizard101", "pointer": [Int(p.x), Int(p.y)]])
    if let data = try? log?.readToEnd(), !data.isEmpty {
        partial.append(data)
        while let nl = partial.firstIndex(of: 10) {
            let line = String(decoding: partial[partial.startIndex..<nl], as: UTF8.self)
            partial.removeSubrange(partial.startIndex...nl)
            if line.contains("ClientDuel") || line.contains("Zone ") && line.contains("loaded in") {
                emit(["kind": "gamelog", "line": line.trimmingCharacters(in: .whitespacesAndNewlines)])
            }
        }
    }
    Thread.sleep(forTimeInterval: 0.25)
}
