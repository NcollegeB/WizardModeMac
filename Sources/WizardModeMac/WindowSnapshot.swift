import AppKit

/// Development aid for checking the window without the game: launched with
/// `WIZARDMODE_SNAPSHOT=/path/picture.png` (and optionally `WIZARDMODE_SNAPSHOT_APPEARANCE=dark`),
/// the app saves a picture of its own window a few seconds after opening, then quits.
/// It draws its own view, so it needs no screen-recording permission, and it presses nothing.
enum WindowSnapshot {
    @MainActor static func runIfAsked() async {
        let environment = ProcessInfo.processInfo.environment
        guard let path = environment["WIZARDMODE_SNAPSHOT"], !path.isEmpty else { return }
        switch environment["WIZARDMODE_SNAPSHOT_APPEARANCE"] {
        case "dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        case "light": NSApp.appearance = NSAppearance(named: .aqua)
        default: break
        }
        let delay = Double(environment["WIZARDMODE_SNAPSHOT_DELAY"] ?? "") ?? 4
        try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
        if let window = NSApp.windows.first(where: { $0.isVisible && $0.contentView != nil }), let view = window.contentView,
           let picture = view.bitmapImageRepForCachingDisplay(in: view.bounds) {
            view.cacheDisplay(in: view.bounds, to: picture)
            try? picture.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
        }
        NSApp.terminate(nil)
    }
}
