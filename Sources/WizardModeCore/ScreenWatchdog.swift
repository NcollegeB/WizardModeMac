import CoreGraphics
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

/// A pop-up the screen shows. `id` stays the same while the same pop-up stays up.
public struct ScreenPopup: Codable, Equatable, Sendable {
    public var id: String
    /// endorse, friend, invitation, upsell (the engine may close these), disconnected, modal (reported only).
    public var kind: String
    public var text: String
    /// The closing label read on screen, if one was.
    public var button: String?

    public init(id: String, kind: String, text: String, button: String? = nil) {
        self.id = id; self.kind = kind; self.text = text; self.button = button
    }
}

/// What the watchdog writes to `watchdog.json` for `Engine/screen_watch.py`.
public struct ScreenReport: Codable, Equatable, Sendable {
    public var updated: Double
    public var windowSeen: Bool
    public var permission: Bool
    /// How long the game picture has not changed at all.
    public var frozenSeconds: Double
    public var popup: ScreenPopup?
    /// Title of a Wine crash box for the game, while one is up.
    public var crashDialog: String?

    public init(updated: Double, windowSeen: Bool, permission: Bool = true, frozenSeconds: Double = 0,
                popup: ScreenPopup? = nil, crashDialog: String? = nil) {
        self.updated = updated; self.windowSeen = windowSeen; self.permission = permission
        self.frozenSeconds = frozenSeconds; self.popup = popup; self.crashDialog = crashDialog
    }

    /// One line for the app window.
    public var summary: String {
        if !permission { return "Screen watch needs Screen Recording permission for WizardModeMac." }
        if let crashDialog { return "Screen watch: the game shows a crash box (\(crashDialog))." }
        guard windowSeen else { return "Screen watch: no game window on screen." }
        if let popup { return "Screen watch: \(popup.kind == "modal" ? "a pop-up" : popup.kind + " pop-up") is up." }
        if frozenSeconds >= 20 { return "Screen watch: picture unchanged for \(Int(frozenSeconds)) s." }
        return "Screen watch: game screen looks normal."
    }
}

/// Reads the visible text of one game frame for pop-ups. Pure, so it is tested with fixtures.
public enum PopupClassifier {
    static let closeLabels = ["close", "not now", "no thanks", "no", "decline", "ignore", "cancel", "skip", "later", "ok", "done"]
    static let otherLabels = ["yes", "accept", "endorse", "join", "add friend", "trade", "confirm", "buy", "teleport"]

    static func normalized(_ text: String) -> String {
        text.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber && $0 != "'" }).joined(separator: " ")
    }

    public static func classify(_ lines: [WizardTextLine]) -> ScreenPopup? {
        // Pop-ups sit in the middle. The chat box (lower left) and NPC dialogue (bottom) are left out.
        let central = lines.filter { $0.confidence >= 0.5 && (0.12...0.88).contains($0.bounds.midX) && (0.06...0.9).contains($0.bounds.midY) }
        let isButton: (WizardTextLine) -> Bool = { (closeLabels + otherLabels).contains(normalized($0.text)) }
        let buttons = central.filter(isButton)
        let body = central.filter { !isButton($0) && $0.bounds.midY <= 0.78 }
            .sorted { abs($0.bounds.midY - $1.bounds.midY) > 0.01 ? $0.bounds.midY < $1.bounds.midY : $0.bounds.minX < $1.bounds.minX }
        let text = body.map(\.text).joined(separator: " ")
        let words = normalized(text)
        let closing = buttons.map { normalized($0.text) }
        let closeButton = closeLabels.first { closing.contains($0) }
        func has(_ any: [String]) -> Bool { any.contains { words.contains($0) } }

        let kind: String
        if has(["disconnected", "lost connection", "connection to the server", "connection has been lost"]) {
            kind = "disconnected"
        } else if has(["endorse"]) || closing.contains("endorse") {
            kind = "endorse"
        } else if !buttons.isEmpty, has(["friend request", "wants to be your friend", "would like to be your friend",
                                        "be friends", "true friend", "add you as a friend"]) {
            kind = "friend"
        } else if closeButton != nil, has(["invited you", "invites you", "wants to trade", "would like to trade",
                                           "join their group", "join the group", "group invite", "challenges you", "spar"]) {
            kind = "invitation"
        } else if closeButton != nil, has(["become a member", "membership", "upgrade now", "crowns"]) {
            kind = "upsell"
        } else if !buttons.isEmpty, !body.isEmpty, Set(closing).isSubset(of: ["ok", "cancel", "yes", "no", "close"]),
                  body.allSatisfy({ (0.22...0.78).contains($0.bounds.midX) }),
                  buttons.allSatisfy({ (0.25...0.75).contains($0.bounds.midX) }) {
            kind = "modal"
        } else {
            return nil
        }
        let clipped = String(text.prefix(300))
        return ScreenPopup(id: fingerprint(kind + "|" + words), kind: kind, text: clipped,
                           button: closeButton.flatMap { label in buttons.first { normalized($0.text) == label }?.text })
    }

    /// FNV-1a: stable across launches, unlike `hashValue`.
    static func fingerprint(_ text: String) -> String {
        var hash: UInt64 = 0xcbf29ce484222325
        for byte in text.utf8 { hash = (hash ^ UInt64(byte)) &* 0x100000001b3 }
        return String(hash, radix: 16)
    }
}

/// Measures how long the picture has stayed exactly the same. A live game always has
/// something moving (idle animations, particles, water), so a still picture means the
/// client stopped drawing, or that macOS stopped redrawing a covered window. The engine
/// tells those apart with its own memory reads.
public struct FreezeTracker: Sendable {
    public static let width = 160, height = 90
    /// Largest per-cell brightness change still counted as "the same picture".
    static let tolerance = 3
    private var last: [UInt8]?
    private var stillSince: Date?

    public init() {}

    public mutating func observe(_ thumbnail: [UInt8], at now: Date) -> TimeInterval {
        defer { last = thumbnail }
        guard let last, Self.same(last, thumbnail) else { stillSince = now; return 0 }
        let since = stillSince ?? now
        stillSince = since
        return now.timeIntervalSince(since)
    }

    public mutating func reset() { last = nil; stillSince = nil }

    static func same(_ a: [UInt8], _ b: [UInt8]) -> Bool {
        guard a.count == b.count, !a.isEmpty else { return false }
        for index in a.indices where abs(Int(a[index]) - Int(b[index])) > tolerance { return false }
        return true
    }

    /// The picture as a small grey grid.
    public static func thumbnail(_ image: CGImage) -> [UInt8]? {
        var pixels = [UInt8](repeating: 0, count: width * height)
        let drawn = pixels.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8,
                                          bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
                                          bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return false }
            context.interpolationQuality = .low
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
            return true
        }
        return drawn ? pixels : nil
    }
}

/// Looks at the game window every few seconds, in the background, without the pointer.
/// It never sends input: it writes what it saw for the engine, which acts through its hooks.
public final class ScreenWatchdog: @unchecked Sendable {
    public let reportFile: URL
    public let snapshotFolder: URL
    /// Text recognition is the costly part, so it runs less often than the freeze check.
    public var readEvery: TimeInterval = 6
    private var freeze = FreezeTracker()
    private var lastRead = Date.distantPast
    private var popup: ScreenPopup?
    private var snapped = Set<String>()
    private let lock = NSLock()

    public init(runDirectory: URL) {
        reportFile = runDirectory.appendingPathComponent("watchdog.json")
        snapshotFolder = runDirectory.appendingPathComponent("watchdog", isDirectory: true)
    }

    /// One look. Writes and returns the report.
    @discardableResult
    public func tick(now: Date = Date()) async -> ScreenReport {
        var report = ScreenReport(updated: now.timeIntervalSince1970, windowSeen: false)
        defer { write(report) }
        guard CGPreflightScreenCaptureAccess() else {
            report.permission = false
            return report
        }
        guard let content = try? await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false) else { return report }
        report.crashDialog = content.windows.first(where: Self.isCrashBox)?.title
        let games = content.windows.compactMap { source in WindowVision.descriptor(source).map { (source, $0) } }
        guard games.count == 1, let game = games.first,
              let image = try? await Self.capture(game.0, window: game.1) else {
            locked { freeze.reset(); popup = nil }
            if report.crashDialog != nil { snapshotOnce("crash-" + (report.crashDialog ?? ""), nil) }
            return report
        }
        report.windowSeen = true
        if let thumbnail = FreezeTracker.thumbnail(image) {
            report.frozenSeconds = locked { freeze.observe(thumbnail, at: now) }
        }
        // A picture that has not changed since the last read has nothing new to read.
        let frozen = report.frozenSeconds
        let due = locked { now.timeIntervalSince(lastRead) >= readEvery && frozen < readEvery }
        if due {
            let lines = (try? WindowVision.recognize(image)) ?? []
            let seen = PopupClassifier.classify(lines)
            locked { lastRead = now; popup = seen }
        }
        report.popup = locked { popup }
        if let seen = report.popup { snapshotOnce("popup-" + seen.kind + "-" + seen.id, image) }
        if report.frozenSeconds >= 60 { snapshotOnce("still-" + String(Int(now.timeIntervalSince1970 - report.frozenSeconds)), image) }
        if let crash = report.crashDialog { snapshotOnce("crash-" + crash, image) }
        return report
    }

    public func clear() {
        locked { freeze.reset(); popup = nil; lastRead = .distantPast }
        try? FileManager.default.removeItem(at: reportFile)
    }

    private func locked<T>(_ body: () -> T) -> T { lock.lock(); defer { lock.unlock() }; return body() }

    static func isCrashBox(_ window: SCWindow) -> Bool {
        guard window.title?.trimmingCharacters(in: .whitespaces).lowercased() == "program error" else { return false }
        let app = (window.owningApplication?.applicationName ?? "").lowercased()
        let bundle = (window.owningApplication?.bundleIdentifier ?? "").lowercased()
        return app.contains("wine") || app.hasSuffix(".exe") || bundle.contains("wizard101") || bundle.isEmpty
    }

    /// The whole window at no more than 1280 pixels wide: enough for pop-up text, cheap to compare.
    static func capture(_ source: SCWindow, window: WizardWindow) async throws -> CGImage {
        let filter = SCContentFilter(desktopIndependentWindow: source)
        let size = filter.contentRect.size
        guard size.width > 0, size.height > 0 else { throw WindowVisionError.unavailable }
        let scale = min(CGFloat(filter.pointPixelScale), 1280 / size.width)
        let config = SCStreamConfiguration()
        config.showsCursor = false
        config.ignoreShadowsSingleWindow = true
        config.ignoreGlobalClipSingleWindow = true
        config.width = max(1, Int((size.width * scale).rounded()))
        config.height = max(1, Int((size.height * scale).rounded()))
        return try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
    }

    private func write(_ report: ScreenReport) {
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        guard let data = try? encoder.encode(report) else { return }
        try? FileManager.default.createDirectory(at: reportFile.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: reportFile, options: .atomic)
    }

    /// Keeps a picture of each new problem (newest twelve) for working out what happened later.
    private func snapshotOnce(_ key: String, _ image: CGImage?) {
        let fresh = locked { snapped.insert(key).inserted }
        guard fresh, let image else { return }
        let files = FileManager.default
        try? files.createDirectory(at: snapshotFolder, withIntermediateDirectories: true)
        let stamp = ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "-")
        let name = key.split(separator: "-").prefix(2).joined(separator: "-")
        let url = snapshotFolder.appendingPathComponent("\(stamp)-\(name).png")
        if let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil) {
            CGImageDestinationAddImage(destination, image, nil)
            CGImageDestinationFinalize(destination)
        }
        let saved = ((try? files.contentsOfDirectory(at: snapshotFolder, includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.pathExtension == "png" }.sorted { $0.lastPathComponent > $1.lastPathComponent }
        for old in saved.dropFirst(12) { try? files.removeItem(at: old) }
    }
}
