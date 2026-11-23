import AppKit
import Foundation

public enum OfficialKeyAction: String, CaseIterable, Codable, Sendable {
    case diagnosticBackpack = "backpack"
    case forward
    case turnLeft = "left"
    case turnRight = "right"
    case interact
    case focusNext = "focus-next"
    case focusPrevious = "focus-previous"
    case focusAbove = "focus-above"
    case selectFocused = "select-focused"

    public var maximumPulseMilliseconds: Int {
        switch self {
        case .forward: return 120
        case .turnLeft, .turnRight: return 100
        case .focusNext, .focusPrevious, .focusAbove: return 50
        default: return 30
        }
    }
    var usesModifier: Bool { [.focusNext, .focusPrevious, .focusAbove].contains(self) }
    var requiresFocusEvidence: Bool { usesModifier || self == .selectFocused }
}

/// Supplied by the visual/log coordinator. The input layer checks window and
/// freshness; it does not infer a focused target from an ordinary nameplate.
public struct OfficialKeyEvidence: Sendable {
    public enum Context: Sendable { case combatPlanning, focusedSpell, focusedEnemy, dialogueAdvance }
    public let window: WizardWindow
    public let capturedAt: Date
    public let context: Context
    public let label: String
    public init(frame: WizardFrame, context: Context, label: String) {
        window = frame.window; capturedAt = frame.capturedAt; self.context = context; self.label = label
    }
    func permits(_ action: OfficialKeyAction, window: WizardWindow, now: Date) -> Bool {
        guard self.window == window, (0...2).contains(now.timeIntervalSince(capturedAt)) else { return false }
        if action == .selectFocused {
            let text = label.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if context == .dialogueAdvance { return ["more", "next", "continue"].contains(text) }
            return context != .combatPlanning && !text.isEmpty
        }
        if context == .dialogueAdvance { return false }
        return true
    }
}

/// A window-message queue receipt, not proof that the game acted on the key.
public struct OfficialKeyReceipt: Decodable, Equatable, Sendable {
    public let action: OfficialKeyAction
    public let keyDownQueued: Bool
    public let keyUpQueued: Bool
    public let cancelled: Bool
    public let targetChanged: Bool
    public let heldMilliseconds: Int
    public let gameEffectConfirmed: Bool
    public let pointerUnchanged: Bool
    public let foregroundUnchanged: Bool
    public let modifierDownQueued: Bool
    public let modifierUpQueued: Bool
    public let primaryDownFailed: Bool

    init(action: OfficialKeyAction, keyDownQueued: Bool, keyUpQueued: Bool, cancelled: Bool,
         targetChanged: Bool, heldMilliseconds: Int, gameEffectConfirmed: Bool, pointerUnchanged: Bool,
         foregroundUnchanged: Bool, modifierDownQueued: Bool = false, modifierUpQueued: Bool = false,
         primaryDownFailed: Bool = false) {
        self.action = action; self.keyDownQueued = keyDownQueued; self.keyUpQueued = keyUpQueued
        self.cancelled = cancelled; self.targetChanged = targetChanged; self.heldMilliseconds = heldMilliseconds
        self.gameEffectConfirmed = gameEffectConfirmed; self.pointerUnchanged = pointerUnchanged
        self.foregroundUnchanged = foregroundUnchanged; self.modifierDownQueued = modifierDownQueued
        self.modifierUpQueued = modifierUpQueued; self.primaryDownFailed = primaryDownFailed
    }
}

public enum OfficialKeyError: Error, LocalizedError, Equatable {
    case busy, staleWindow, unavailable, ambiguousTarget
    case refused(String), releaseUnconfirmed(String)
    public var errorDescription: String? {
        switch self {
        case .busy: return "A background key is still finishing."
        case .staleWindow: return "The observed official game window changed."
        case .unavailable: return "The bundled Wizard101 runtime or packaged key helper is unavailable."
        case .ambiguousTarget: return "The native and runtime game windows cannot be matched uniquely."
        case .refused(let reason): return "Background key refused: \(reason)"
        case .releaseUnconfirmed(let reason): return "Key release could not be confirmed. Automatic keys are disabled for this session. \(reason)"
        }
    }
}

/// Serialized fixed keys through the compatibility runtime included with the
/// official Mac game. There is no global/foreground input fallback.
public actor OfficialWindowKeys {
    public static let shared = OfficialWindowKeys()
    public private(set) var lastReceipt: OfficialKeyReceipt?
    private let transport: OfficialKeyTransport
    private let validate: @Sendable (WizardWindow) -> Bool
    private let background: @Sendable (WizardWindow) -> Bool
    private var busy = false
    private var generation = 0
    private var releaseFailure: String?
    private var active: (action: OfficialKeyAction, signal: KeyCancellation, task: Task<OfficialKeyReceipt, Error>)?
    // This caches identity metadata only. The C sender still uniquely rechecks
    // PID/image/class/HWND/title/client/outer geometry on every pulse.
    private var binding: (window: WizardWindow, target: RuntimeKeyWindow, verifiedAt: Date)?

    public init() {
        transport = BundledKeyTransport()
        validate = { WindowVision.isCurrent($0) }
        background = { window in
            let front = NSWorkspace.shared.frontmostApplication
            return front?.processIdentifier != window.pid && front?.bundleIdentifier != window.bundleID
        }
    }

    init(transport: OfficialKeyTransport, validate: @escaping @Sendable (WizardWindow) -> Bool,
         background: @escaping @Sendable (WizardWindow) -> Bool = { _ in true }) {
        self.transport = transport; self.validate = validate; self.background = background
    }

    public func perform(_ action: OfficialKeyAction, in window: WizardWindow, evidence: OfficialKeyEvidence? = nil) async throws -> OfficialKeyReceipt {
        if let reason = releaseFailure { throw OfficialKeyError.releaseUnconfirmed(reason) }
        guard !busy else { throw OfficialKeyError.busy }
        try Task.checkCancellation()
        guard validate(window) else { throw OfficialKeyError.staleWindow }
        guard background(window) else { throw OfficialKeyError.refused("The game must remain in the background.") }
        guard !action.requiresFocusEvidence || evidence?.permits(action, window: window, now: Date()) == true else {
            throw OfficialKeyError.refused("Fresh visual evidence of combat focus is required for this action.")
        }
        busy = true
        let token = generation
        var confirmed = false
        defer {
            busy = false; active = nil
            if !confirmed { binding = nil }
        }

        let target: RuntimeKeyWindow
        if let cached = binding, cached.window == window,
           (0...10).contains(Date().timeIntervalSince(cached.verifiedAt)) {
            target = cached.target
        } else {
            binding = nil
            let candidates = try await transport.inspect()
            target = try Self.match(window, candidates: candidates)
        }
        try Task.checkCancellation()
        guard token == generation, validate(window), background(window) else { throw OfficialKeyError.staleWindow }
        guard !action.requiresFocusEvidence || evidence?.permits(action, window: window, now: Date()) == true else {
            throw OfficialKeyError.refused("The keyboard focus observation expired before input.")
        }
        let background = self.background
        let signal = KeyCancellation(checkContext: {
            background(window) && (!action.requiresFocusEvidence || evidence?.permits(action, window: window, now: Date()) == true)
        })
        let transport = self.transport
        let task = Task.detached { try await transport.pulse(action, target: target, cancellation: signal) }
        active = (action, signal, task)
        do {
            let receipt = try await withTaskCancellationHandler {
                try await task.value
            } onCancel: {
                signal.cancel()
            }
            try accept(receipt, for: action)
            if token != generation || receipt.cancelled { throw CancellationError() }
            try Task.checkCancellation()
            if receipt.targetChanged || !validate(window) { throw OfficialKeyError.staleWindow }
            binding = (window, target, Date())
            confirmed = true
            return receipt
        } catch let error as OfficialKeyError {
            if case .releaseUnconfirmed(let reason) = error { releaseFailure = reason }
            throw error
        }
    }

    /// Returns only after the active helper has reported its owned key release,
    /// or throws a release error and blocks further keys. Inspection is read-only.
    public func stop() async throws {
        generation += 1
        binding = nil
        guard let job = active else { return }
        job.signal.cancel()
        do {
            let receipt = try await job.task.value
            try accept(receipt, for: job.action)
        } catch let error as OfficialKeyError {
            if case .releaseUnconfirmed(let reason) = error { releaseFailure = reason }
            throw error
        }
    }

    private func accept(_ receipt: OfficialKeyReceipt, for action: OfficialKeyAction) throws {
        lastReceipt = receipt
        guard receipt.action == action, !receipt.gameEffectConfirmed,
              !receipt.keyDownQueued || receipt.keyUpQueued,
              !receipt.keyUpQueued || receipt.keyDownQueued,
              !receipt.modifierDownQueued || receipt.modifierUpQueued,
              !receipt.modifierUpQueued || receipt.modifierDownQueued,
              !receipt.modifierDownQueued || action.usesModifier,
              !action.usesModifier || !receipt.keyDownQueued || receipt.modifierDownQueued else {
            releaseFailure = "The helper did not return a matching key-up receipt."
            throw OfficialKeyError.releaseUnconfirmed(releaseFailure!)
        }
        guard !receipt.primaryDownFailed else { throw OfficialKeyError.refused("The requested key was refused; any owned modifier was released.") }
        guard receipt.keyDownQueued || receipt.cancelled || receipt.targetChanged else {
            throw OfficialKeyError.refused("No key was queued.")
        }
    }

    static func match(_ window: WizardWindow, candidates: [RuntimeKeyWindow]) throws -> RuntimeKeyWindow {
        let matches = candidates.filter { candidate in
            candidate.title == window.title && candidate.outer.count == 4 && candidate.client.count == 4
            && candidate.client[0] == 0 && candidate.client[1] == 0
            && candidate.client[2] > 0 && candidate.client[3] > 0
            && CGRect(x: candidate.outer[0], y: candidate.outer[1],
                      width: candidate.outer[2] - candidate.outer[0], height: candidate.outer[3] - candidate.outer[1]) == window.frame
        }
        guard matches.count == 1, let target = matches.first else { throw OfficialKeyError.ambiguousTarget }
        return target
    }
}

struct RuntimeKeyWindow: Decodable, Equatable, Sendable {
    let hwnd: UInt32
    let pid: UInt32
    let title: String
    let client: [Int]
    let outer: [Int]
}

final class KeyCancellation: @unchecked Sendable {
    private let lock = NSLock()
    private var stopped = false
    private var path: URL?
    private let checkContext: @Sendable () -> Bool
    init(checkContext: @escaping @Sendable () -> Bool = { true }) { self.checkContext = checkContext }
    var isCancelled: Bool { lock.lock(); defer { lock.unlock() }; return stopped }
    func pollContext() { if !checkContext() { cancel() } }
    func bind(_ url: URL) throws {
        lock.lock(); defer { lock.unlock() }
        path = url
        if stopped { try Data().write(to: url, options: .atomic) }
    }
    func cancel() {
        lock.lock(); defer { lock.unlock() }
        stopped = true
        if let path { try? Data().write(to: path, options: .atomic) }
    }
}

protocol OfficialKeyTransport: Sendable {
    func inspect() async throws -> [RuntimeKeyWindow]
    func pulse(_ action: OfficialKeyAction, target: RuntimeKeyWindow, cancellation: KeyCancellation) async throws -> OfficialKeyReceipt
}

private struct BundledKeyTransport: OfficialKeyTransport {
    private struct Inspection: Decodable { let ok: Bool; let windows: [RuntimeKeyWindow] }
    private struct Rejection: Decodable { let error: String }

    func inspect() async throws -> [RuntimeKeyWindow] {
        let data = try await Task.detached { try Self.run(action: nil, target: nil, cancellation: nil) }.value
        let result = try JSONDecoder().decode(Inspection.self, from: data)
        guard result.ok else { throw OfficialKeyError.unavailable }
        return result.windows
    }

    func pulse(_ action: OfficialKeyAction, target: RuntimeKeyWindow, cancellation: KeyCancellation) async throws -> OfficialKeyReceipt {
        let data = try Self.run(action: action, target: target, cancellation: cancellation)
        do { return try JSONDecoder().decode(OfficialKeyReceipt.self, from: data) }
        catch { throw OfficialKeyError.releaseUnconfirmed("The key helper returned an incomplete receipt.") }
    }

    private static func run(action: OfficialKeyAction?, target: RuntimeKeyWindow?, cancellation: KeyCancellation?) throws -> Data {
        guard let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.kingsisle.wizard101"),
              let helper = Bundle.main.url(forResource: "OfficialWindowKeys", withExtension: "exe")
                ?? Bundle.module.url(forResource: "OfficialWindowKeys", withExtension: "exe") else { throw OfficialKeyError.unavailable }
        let runtime = app.appendingPathComponent("Contents/SharedSupport/wizard101/Wizard101/wine")
        let bottles = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Wizard101/Bottles")
        guard FileManager.default.isExecutableFile(atPath: runtime.path), FileManager.default.fileExists(atPath: helper.path) else { throw OfficialKeyError.unavailable }
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("WizardModeKeys-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var safeToClean = false
        defer { if safeToClean { try? FileManager.default.removeItem(at: directory) } }
        let output = directory.appendingPathComponent("receipt.json")
        let cancel = directory.appendingPathComponent("stop")
        try cancellation?.bind(cancel)
        func windows(_ url: URL) -> String { "Z:" + url.path.replacingOccurrences(of: "/", with: "\\") }
        var arguments = ["--bottle", "wizard101", helper.path, "inspect", windows(output)]
        if let action, let target {
            arguments = ["--bottle", "wizard101", helper.path, "pulse", windows(output), action.rawValue,
                         windows(cancel), String(target.hwnd), String(target.pid), target.title,
                         String(target.client[2]), String(target.client[3])] + target.outer.map(String.init)
        }
        let process = Process()
        process.executableURL = runtime
        process.arguments = arguments
        var environment = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("CX_") && !$0.key.hasPrefix("WINE") && !$0.key.hasPrefix("DYLD_") }
        environment["CX_BOTTLE_PATH"] = bottles.path
        environment["WINEDEBUG"] = "-all"
        environment["MVK_CONFIG_LOG_LEVEL"] = "0"
        process.environment = environment
        let runtimeLog = directory.appendingPathComponent("runtime.log")
        FileManager.default.createFile(atPath: runtimeLog.path, contents: nil)
        let log = try FileHandle(forWritingTo: runtimeLog)
        defer { try? log.close() }
        process.standardOutput = log; process.standardError = log
        try process.run()
        let deadline = Date().addingTimeInterval(3)
        while process.isRunning && Date() < deadline {
            cancellation?.pollContext()
            Thread.sleep(forTimeInterval: 0.005)
        }
        if process.isRunning {
            cancellation?.cancel()
            let grace = Date().addingTimeInterval(1)
            while process.isRunning && Date() < grace { Thread.sleep(forTimeInterval: 0.005) }
            if process.isRunning {
                process.terminate() // Only this helper; never the game or wineserver.
                throw action == nil ? OfficialKeyError.unavailable : OfficialKeyError.releaseUnconfirmed("The helper timed out after Stop.")
            }
        }
        guard let data = try? Data(contentsOf: output) else {
            throw action == nil ? OfficialKeyError.unavailable : OfficialKeyError.releaseUnconfirmed("The helper exited without a release receipt.")
        }
        if let rejection = try? JSONDecoder().decode(Rejection.self, from: data) {
            safeToClean = true // All protocol refusals occur before a key-down.
            throw OfficialKeyError.refused(rejection.error)
        }
        if action == nil { safeToClean = true }
        else if let receipt = try? JSONDecoder().decode(OfficialKeyReceipt.self, from: data) {
            safeToClean = (!receipt.keyDownQueued || receipt.keyUpQueued) && (!receipt.modifierDownQueued || receipt.modifierUpQueued)
        }
        // Keep the stop token and log when release is unconfirmed; a delayed
        // helper must still see cancellation rather than starting a late pulse.
        return data
    }
}
