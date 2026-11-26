import Foundation

/// What a first run needs, each with a one-line fix: the game, the engine's runtime, Screen
/// Recording for the screen watch, and (optionally) a saved login. The window shows the list
/// while something required is missing, and once on a first launch.
public struct SetupCheck: Equatable, Identifiable, Sendable {
    public var id: String
    public var title: String
    public var ok: Bool
    /// What to do about it, in one line. Shown while `ok` is false.
    public var fix: String
    /// Without it nothing runs. A login is optional: it lets the app start the game by itself.
    public var required: Bool

    public init(id: String, title: String, ok: Bool, fix: String, required: Bool = true) {
        self.id = id; self.title = title; self.ok = ok; self.fix = fix; self.required = required
    }
}

public enum SetupChecks {
    /// `screenRecording` is nil while the screen watch is off, which needs no permission.
    public static func evaluate(gameFound: Bool, runtimeReady: Bool, screenRecording: Bool?, loginSaved: Bool) -> [SetupCheck] {
        var checks = [
            SetupCheck(id: "game", title: "Wizard101 is installed", ok: gameFound,
                       fix: "Install the official Wizard101 app in Applications, open it once and log in, so it finishes its update."),
            SetupCheck(id: "runtime", title: "The engine and its runtime are in place", ok: runtimeReady,
                       fix: "Build the app again with scripts/build-app.sh; it prepares the runtime the engine runs on."),
        ]
        if let screenRecording {
            checks.append(SetupCheck(id: "screen", title: "Screen Recording is allowed", ok: screenRecording,
                                     fix: "Allow WizardModeMac under System Settings › Privacy & Security › Screen Recording, then quit and reopen it."))
        }
        checks.append(SetupCheck(id: "login", title: "A login is saved for automatic start", ok: loginSaved,
                                 fix: "Optional: save a login under Automatic login so the app can start the game and recover after a crash.",
                                 required: false))
        return checks
    }

    /// True while something required is missing.
    public static func needsAttention(_ checks: [SetupCheck]) -> Bool {
        checks.contains { $0.required && !$0.ok }
    }
}
