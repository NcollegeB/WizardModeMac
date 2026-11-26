// Prints the window id of the game's main window (the on-screen one, taller than 500
// points), or nothing. Used by live_shots.sh with `screencapture -l`.
import CoreGraphics
import Foundation

let list = CGWindowListCopyWindowInfo([.optionAll], kCGNullWindowID) as? [[String: Any]] ?? []
for window in list {
    let owner = window[kCGWindowOwnerName as String] as? String ?? ""
    let onscreen = window[kCGWindowIsOnscreen as String] as? Bool ?? false
    let bounds = window[kCGWindowBounds as String] as? [String: Any] ?? [:]
    let height = bounds["Height"] as? Double ?? 0
    if owner == "WizardGraphicalClient.exe" && onscreen && height > 500 {
        print(window[kCGWindowNumber as String] as? Int ?? 0)
        break
    }
}
