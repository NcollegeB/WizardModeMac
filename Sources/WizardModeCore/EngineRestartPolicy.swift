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
    /// A stop that comes back within this long after a restart for the same reason is not
    /// restarted again: the same failure would only repeat (stability plan 2026-11-26).
    public static let sameFailureWindow: TimeInterval = 600

    /// Stop codes (the engine's `stopCode`) that a fresh start can fix.
    public static let fixableCodes: Set<String> = ["engine_error", "loops_failing", "client_not_started", "closed_too_often"]

    public private(set) var recent: [Date] = []
    /// What the last restart was for (a stop code, else the reason) and when it happened.
    public private(set) var lastFailure: String?
    public private(set) var lastRestartAt: Date?

    public init() {}

    /// A stop that starting again can fix. `nil` is an engine that ended without saying why.
    /// Matched on English fragments for an engine from before stop codes.
    public static func isWorthRestarting(_ reason: String?) -> Bool {
        guard let reason = reason?.lowercased(), !reason.isEmpty else { return true }
        let fixable = ["engine error", "loops keep failing", "client did not start", "closed too often"]
        return fixable.contains { reason.contains($0) }
    }

    /// The same, from the stop code when the engine gave one.
    public static func isWorthRestarting(code: String?, reason: String?) -> Bool {
        if let code, !code.isEmpty { return fixableCodes.contains(code) }
        return isWorthRestarting(reason)
    }

    /// Records the restart and returns true when one should happen now.
    public mutating func shouldRestart(code: String? = nil, reason: String?, enabled: Bool, now: Date = Date()) -> Bool {
        guard enabled, Self.isWorthRestarting(code: code, reason: reason) else { return false }
        let failure = code.flatMap { $0.isEmpty ? nil : $0 } ?? reason ?? "ended without a reason"
        if failure == lastFailure, let lastRestartAt, now.timeIntervalSince(lastRestartAt) < Self.sameFailureWindow { return false }
        recent = recent.filter { now.timeIntervalSince($0) < 3600 }
        guard recent.count < Self.perHour else { return false }
        recent.append(now)
        lastFailure = failure
        lastRestartAt = now
        return true
    }
}
