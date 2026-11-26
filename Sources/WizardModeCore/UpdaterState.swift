import Foundation

/// What the automatic updater (Tools/AutoUpdate/update.sh) last did, from its `state.json`.
/// The window shows it in the footer: an update waiting to be built, ready to install, or
/// refused because its tests failed, and whether there is a previous version to go back to.
public struct UpdaterState: Codable, Equatable, Sendable {
    public var updated: Double
    /// upToDate, waiting, building, testing, ready, testsFailed, buildFailed, error, installed,
    /// rolledBack, held.
    public var state: String
    public var message: String
    /// The installed copy the updater manages.
    public var app: String?
    /// The commit on main the message is about.
    public var available: String?
    public var installed: String?
    /// A built and tested commit waiting to be installed.
    public var ready: String?
    public var previous: String?
    public var hasPrevious: Bool?

    public init(updated: Double, state: String, message: String, app: String? = nil, available: String? = nil,
                installed: String? = nil, ready: String? = nil, previous: String? = nil, hasPrevious: Bool? = nil) {
        self.updated = updated; self.state = state; self.message = message; self.app = app
        self.available = available; self.installed = installed; self.ready = ready
        self.previous = previous; self.hasPrevious = hasPrevious
    }

    /// Where install.sh sets the updater up.
    public static var folder: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("WizardModeMac/updater", isDirectory: true)
    }

    /// Nil when the updater is not set up or has written nothing yet.
    public static func load(from folder: URL = UpdaterState.folder) -> UpdaterState? {
        guard let data = try? Data(contentsOf: folder.appendingPathComponent("state.json")) else { return nil }
        return try? JSONDecoder().decode(UpdaterState.self, from: data)
    }

    /// Whether this is about the copy at `appPath`. A development build elsewhere is not the
    /// updater's to install over or roll back.
    public func manages(appAt appPath: String) -> Bool {
        guard let app else { return false }
        return URL(fileURLWithPath: app).standardizedFileURL.path == URL(fileURLWithPath: appPath).standardizedFileURL.path
    }

    public var canInstall: Bool { state == "ready" && ready != nil }
    public var canGoBack: Bool { hasPrevious == true }
    /// The tests or the build failed, or the updater could not do its job.
    public var isProblem: Bool { ["testsFailed", "buildFailed", "error"].contains(state) }

    /// The footer's line. Nil when there is nothing to say: up to date, or just installed (the
    /// footer's build line already shows it).
    public var footerLine: String? {
        ["upToDate", "installed"].contains(state) || message.isEmpty ? nil : message
    }
}
