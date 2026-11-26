import Foundation

/// When the app starts the engine again after it stopped on its own.
///
/// On 2026-11-25 the wizard sat in a menu with no quest running: once the engine has stopped,
/// nothing in the game drives him and the app only showed a notification. With "Restart the game
/// if it freezes, dies or stays stuck" on, the app now starts the engine again a minute after it
/// stops for a reason that a fresh start can fix, at most `perHour` times an hour. Stops that need
/// the user (a stop they asked for, a login problem, leaving Wizard City, another engine) are left alone.
public struct EngineRestartPolicy: Equatable, Sendable {
    public static let delay: TimeInterval = 60
    public static let perHour = 3

    public private(set) var recent: [Date] = []

    public init() {}

    /// A stop that starting again can fix. `nil` is an engine that ended without saying why.
    public static func isWorthRestarting(_ reason: String?) -> Bool {
        guard let reason = reason?.lowercased(), !reason.isEmpty else { return true }
        let fixable = ["engine error", "loops keep failing", "client did not start", "closed too often"]
        return fixable.contains { reason.contains($0) }
    }

    /// Records the restart and returns true when one should happen now.
    public mutating func shouldRestart(reason: String?, enabled: Bool, now: Date = Date()) -> Bool {
        guard enabled, Self.isWorthRestarting(reason) else { return false }
        recent = recent.filter { now.timeIntervalSince($0) < 3600 }
        guard recent.count < Self.perHour else { return false }
        recent.append(now)
        return true
    }
}
