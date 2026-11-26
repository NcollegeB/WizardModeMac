import Foundation

/// The commit an app was built from. `scripts/build-app.sh` writes it into the app's
/// Info.plist (WMBuildCommit, WMBuildDate, WMBuildDirty) and, for the engine, into
/// `Resources/DeimosEngine/build.json`. The window's footer shows it, and says so when the
/// running engine reports a different build: the updater installs `main` by itself, so the
/// window has to say which code is running.
public struct BuildInfo: Equatable, Sendable {
    public var commit: String?
    public var date: Date?
    /// Built from a checkout with uncommitted changes.
    public var dirty: Bool

    public init(commit: String?, date: Date? = nil, dirty: Bool = false) {
        self.commit = commit.flatMap { $0.isEmpty ? nil : $0 }
        self.date = date; self.dirty = dirty
    }

    /// From an app's Info.plist. A build without the keys (`swift run`) is a development build.
    public init(infoDictionary: [String: Any]?) {
        let info = infoDictionary ?? [:]
        let date = (info["WMBuildDate"] as? String).flatMap { ISO8601DateFormatter().date(from: $0) }
        self.init(commit: info["WMBuildCommit"] as? String, date: date, dirty: info["WMBuildDirty"] as? Bool ?? false)
    }

    public static var current: BuildInfo { BuildInfo(infoDictionary: Bundle.main.infoDictionary) }

    public var short: String? { commit.map { String($0.prefix(7)) } }

    /// "Build 1a2b3c4 · 26 Nov 2026", or "Development build" without a stamp.
    public func label(timeZone: TimeZone = .current) -> String {
        guard let short else { return "Development build" }
        var text = "Build \(short)"
        if let date {
            let format = DateFormatter()
            format.locale = Locale(identifier: "en_GB")
            format.timeZone = timeZone
            format.dateFormat = "d MMM yyyy"
            text += " · " + format.string(from: date)
        }
        if dirty { text += " · with local changes" }
        return text
    }

    /// Whether two commits are the same one. A short id counts when it starts the long one.
    public static func sameCommit(_ one: String, _ other: String) -> Bool {
        let a = one.lowercased(), b = other.lowercased()
        guard min(a.count, b.count) >= 7 else { return a == b }
        return a.hasPrefix(b) || b.hasPrefix(a)
    }

    /// A line for the window when the running engine reports another build. Nil when they
    /// match, or when either side does not know its build.
    public func mismatch(engineBuild: String?) -> String? {
        guard let commit, let engineBuild, !engineBuild.isEmpty, !Self.sameCommit(commit, engineBuild) else { return nil }
        return "The running engine is build \(engineBuild.prefix(7)), not this app's \(commit.prefix(7))."
    }
}
