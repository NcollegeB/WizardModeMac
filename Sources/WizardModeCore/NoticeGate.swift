import Foundation

/// Decides which macOS notifications are shown. Every notice used to be its own notification
/// with a sound, so a problem that repeated (a pop-up the engine kept closing, a picture that
/// stayed still) chimed again and again. Now the same notice within ten minutes is folded into
/// the first, at most three are shown a minute, and the sound plays at most every two minutes.
public struct NoticeGate: Equatable, Sendable {
    public static let repeatWindow: TimeInterval = 600
    public static let perMinute = 3
    public static let soundGap: TimeInterval = 120

    public struct Notice: Equatable, Sendable {
        public var text: String
        public var sound: Bool
    }

    private var shown: [String: Date] = [:]
    private var folded: [String: Int] = [:]
    private var recent: [Date] = []
    private var lastSound: Date?
    private var heldBack = 0

    public init() {}

    /// The notice to post now, or nil when it is folded into an earlier one.
    public mutating func admit(_ text: String, now: Date = Date()) -> Notice? {
        let key = Self.key(text)
        shown = shown.filter { now.timeIntervalSince($0.value) < Self.repeatWindow }
        if shown[key] != nil {
            folded[key, default: 0] += 1
            return nil
        }
        recent = recent.filter { now.timeIntervalSince($0) < 60 }
        guard recent.count < Self.perMinute else {
            heldBack += 1
            return nil
        }
        var out = text
        if let repeats = folded.removeValue(forKey: key), repeats > 0 {
            out += " (\(repeats) more time\(repeats == 1 ? "" : "s") since the last notice)"
        }
        if heldBack > 0 {
            out += " \(heldBack) other notice\(heldBack == 1 ? " was" : "s were") held back; the activity log has them all."
            heldBack = 0
        }
        recent.append(now)
        shown[key] = now
        let sound = lastSound.map { now.timeIntervalSince($0) >= Self.soundGap } ?? true
        if sound { lastSound = now }
        return Notice(text: out, sound: sound)
    }

    /// Notices that differ only in their numbers ("unchanged for 23 s", "for 26 s") are the same.
    static func key(_ text: String) -> String {
        String(text.lowercased().map { $0.isNumber ? "#" : $0 })
    }
}
