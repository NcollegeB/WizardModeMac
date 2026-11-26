import Foundation

/// What to tell the user when the screen watch cannot look at the game.
///
/// macOS remembers the Screen Recording grant for the exact build it was given to. Before
/// 2026-11-26 every build was signed ad hoc with its code hash as its identity, so after a
/// rebuild the switch in System Settings still read on while the new build was refused, and the
/// screen watch saw nothing (the wizard sat in a shop's sell page that night). Builds now keep one
/// identity (scripts/build-app.sh), but a grant made for an older build still has to be given again once.
/// macOS also only applies a new grant to an app that was started after it.
public enum ScreenPermission {
    public static let settingsURL = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")!

    public enum Problem: Equatable, Sendable {
        /// The switch was on for an earlier build of this app.
        case staleAfterRebuild
        /// Never granted to this app, or granted while it was running.
        case missing
    }

    /// The problem, if any. `grantedBuild` is the build that last had the permission, `currentBuild` this one.
    public static func problem(allowed: Bool, grantedBuild: String?, currentBuild: String) -> Problem? {
        guard !allowed else { return nil }
        if let grantedBuild, grantedBuild != currentBuild { return .staleAfterRebuild }
        return .missing
    }

    public static func advice(_ problem: Problem) -> String {
        switch problem {
        case .staleAfterRebuild:
            return "The screen watch is blind: macOS still has Screen Recording switched on for an older build of WizardModeMac, and this build is refused. "
                + "Press Reset permission, turn WizardModeMac on again in Screen & System Audio Recording, then press Quit and reopen."
        case .missing:
            return "The screen watch is blind: WizardModeMac does not have Screen Recording. "
                + "Turn it on in Screen & System Audio Recording (if the switch already looks on, press Reset permission and turn it on again), then press Quit and reopen."
        }
    }

    /// Identifies this build: the executable's modification time and size.
    public static func currentBuild(executable: URL? = Bundle.main.executableURL) -> String {
        guard let executable, let values = try? executable.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey]) else { return "unknown" }
        let stamp = Int(values.contentModificationDate?.timeIntervalSince1970 ?? 0)
        return "\(stamp)-\(values.fileSize ?? 0)"
    }
}
