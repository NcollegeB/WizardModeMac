import Foundation

/// Whether the engine is alive, judged from more than the status file's age.
///
/// The app used to call an engine "stopped" when its status file was a few seconds old. The
/// heartbeat runs inside the engine, so a busy engine looked dead: false "engine stopped" notices,
/// and with automatic restarts on, a second engine started next to the first (stability plan
/// 2026-11-26, cause C). Now an engine is followed by its run id, its heartbeat, how late its
/// event loop is, and whether its Mac process still exists. Each fact is optional, so an engine
/// from before these fields existed is judged by the old age rule.
public struct EngineLiveness: Equatable, Sendable {
    public enum State: Equatable, Sendable {
        /// No engine to follow.
        case idle
        /// Started from this window; nothing heard from this run yet.
        case starting
        /// Reporting, with its event loop keeping time.
        case running
        /// Its process is alive but its event loop is late, or it has not reported for `seconds`.
        case busy(seconds: Int)
        /// Asked to stop `seconds` ago, or saying it is stopping. `overdue` once past the deadline.
        case stopping(seconds: Int, overdue: Bool)
        /// The engine said it stopped.
        case stopped(Stop)
        /// It went silent and its process is gone, without saying why.
        case gone
        /// This run found another engine attached to the game and gave way.
        case anotherEngine

        /// True while there is an engine to show and to stop.
        public var isActive: Bool {
            switch self {
            case .starting, .running, .busy, .stopping: return true
            case .idle, .stopped, .gone, .anotherEngine: return false
            }
        }
    }

    public struct Stop: Equatable, Sendable {
        public var code: String?
        public var reason: String?
        /// The user asked for it (Stop in the window, a terminal, the stop file).
        public var requested: Bool
        public init(code: String?, reason: String?, requested: Bool) {
            self.code = code; self.reason = reason; self.requested = requested
        }
    }

    /// The heartbeat writes every 2 s; older than this and it has missed a few.
    public static let heartbeatTolerance: TimeInterval = 6
    /// An event loop this late is busy, not running freely.
    public static let busyLag: TimeInterval = 10
    /// How long a silent engine whose process may be gone is given before it counts as gone.
    /// Under Wine the status file is replaced in a way a read can land in the middle of.
    public static let goneGrace: TimeInterval = 10
    /// How long a Stop may take before the window says what is still running. In a duel the
    /// engine first plays the duel out.
    public static let stopDeadline: TimeInterval = 45
    public static let stopDeadlineInDuel: TimeInterval = 300

    public private(set) var state: State = .idle
    /// The run being followed. Nil for an engine from before run ids, or when idle.
    public private(set) var runId: String?
    public private(set) var stopAskedAt: Date?
    private var stopDeadline: TimeInterval = EngineLiveness.stopDeadline
    private var silentSince: Date?

    public init() {}

    /// This window started an engine with `runId`.
    public mutating func started(runId: String) {
        self.runId = runId
        state = .starting
        stopAskedAt = nil
        silentSince = nil
    }

    /// The user pressed Stop.
    public mutating func stopRequested(at now: Date = Date(), inDuel: Bool = false) {
        guard state.isActive else { return }
        if stopAskedAt == nil { stopAskedAt = now }
        stopDeadline = inDuel ? Self.stopDeadlineInDuel : Self.stopDeadline
        state = .stopping(seconds: 0, overdue: false)
    }

    /// One look at the engine.
    /// - Parameters:
    ///   - status: the status file as read now, nil when missing or unreadable.
    ///   - ownProcess: the run this window started and whether its process is alive; nil when it started none.
    ///   - processExists: answers whether a Mac process id exists (the status's `hostPid`).
    @discardableResult
    public mutating func observe(status: EngineStatus?, ownProcess: (runId: String, alive: Bool)?,
                                 now: Date = Date(), processExists: (Int32) -> Bool) -> State {
        // The process behind the run being followed: this window's own, else the status's host pid.
        let followingOwn = ownProcess != nil && ownProcess?.runId == runId
        func processAlive(of status: EngineStatus?) -> Bool? {
            if followingOwn, let ownProcess, status?.runId == nil || status?.runId == ownProcess.runId { return ownProcess.alive }
            return status?.hostPid.map(processExists)
        }

        guard state.isActive else {
            // Nothing followed: take over an engine that is still there (started earlier, from a
            // terminal, or one that stopped reporting but whose process lives on, holding the game).
            guard let status, status.phase != "stopped" else { return state }
            let fresh = isFresh(status, now: now)
            guard fresh || processAlive(of: status) == true else { return state }
            runId = status.runId
            stopAskedAt = nil
            silentSince = fresh ? nil : now
            state = activeState(status, fresh: fresh, now: now)
            return state
        }

        let ours = status.map { runId == nil || $0.runId == nil || $0.runId == runId } ?? false
        if let status, ours {
            if runId == nil { runId = status.runId }
            if status.phase == "stopped" {
                // Said in so many words. A launcher still alive here is held open by a game the
                // engine started (until package 2's launcher change), so it does not count.
                silentSince = nil
                if status.stopCode == "another_engine" { state = .anotherEngine; return state }
                let requested = stopAskedAt != nil || status.stopCode == "requested" || status.stopReason == "stop file"
                state = .stopped(Stop(code: status.stopCode, reason: status.stopReason, requested: requested))
                return state
            }
            if isFresh(status, now: now) {
                silentSince = nil
                state = activeState(status, fresh: true, now: now)
                return state
            }
            // Silent. Busy while its process lives; gone once the process is gone (or cannot be
            // checked) for longer than the grace.
            let since = silentSince ?? now
            silentSince = since
            switch processAlive(of: status) {
            case true?:
                state = activeState(status, fresh: false, now: now)
            default:
                if now.timeIntervalSince(since) >= Self.goneGrace { state = .gone }
            }
            return state
        }

        // Nothing from the followed run: the file is missing or mid-write, or belongs to another run.
        if let ownProcess, followingOwn {
            if ownProcess.alive {
                // Still starting (or waiting for an earlier engine to let go of the game), or one
                // read that landed while the file was being replaced: nothing has changed.
                if case .stopping = state { state = stoppingState(now: now) }
                silentSince = nil
                return state
            }
            // Our process ended without a word of its own.
            if let status, isFresh(status, now: now) {
                // An engine that was already there kept the game; this run gave way to it.
                state = .anotherEngine
                return state
            }
        } else if let status, status.phase != "stopped", isFresh(status, now: now) {
            // The followed engine was replaced by another one (started from a terminal): follow that.
            runId = status.runId
            silentSince = nil
            state = activeState(status, fresh: true, now: now)
            return state
        }
        let since = silentSince ?? now
        silentSince = since
        if now.timeIntervalSince(since) >= Self.goneGrace { state = .gone }
        return state
    }

    /// The window stopped following (it showed the stop); the next engine is new.
    public mutating func reset() {
        self = EngineLiveness()
    }

    private func isFresh(_ status: EngineStatus, now: Date) -> Bool {
        now.timeIntervalSince1970 - status.updated < Self.heartbeatTolerance
    }

    private func activeState(_ status: EngineStatus, fresh: Bool, now: Date) -> State {
        if stopAskedAt != nil || status.phase == "stopping" { return stoppingState(now: now) }
        if !fresh { return .busy(seconds: max(0, Int(now.timeIntervalSince1970 - status.updated))) }
        if let lag = status.loopLag, lag >= Self.busyLag { return .busy(seconds: Int(lag)) }
        return .running
    }

    private func stoppingState(now: Date) -> State {
        guard let stopAskedAt else { return .stopping(seconds: 0, overdue: false) }
        let seconds = now.timeIntervalSince(stopAskedAt)
        return .stopping(seconds: Int(seconds), overdue: seconds > stopDeadline)
    }
}
