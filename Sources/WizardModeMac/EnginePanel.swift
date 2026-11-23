import CoreGraphics
import Security
import SwiftUI
import WizardModeCore

/// Front end for the Deimos engine: three live toggles and a status readout.
@MainActor
final class EngineSession: ObservableObject {
    @Published var flags: EngineFlags { didSet { if flags != oldValue { flagsChanged() } } }
    @Published private(set) var status: EngineStatus?
    @Published private(set) var running = false
    @Published private(set) var message = ""
    @Published var autoLogin: Bool { didSet { UserDefaults.standard.set(autoLogin, forKey: Self.autoLoginKey) } }
    /// The screen watchdog runs in this app while the engine runs. On unless turned off.
    @Published var screenWatch: Bool {
        didSet {
            UserDefaults.standard.set(screenWatch, forKey: Self.screenWatchKey)
            if screenWatch, !CGPreflightScreenCaptureAccess() { CGRequestScreenCaptureAccess() }
            if !screenWatch { watchdog?.clear(); screenLine = "" }
        }
    }
    @Published private(set) var screenLine = ""
    private static let screenWatchKey = "screenWatch"
    private let watchdog: ScreenWatchdog?
    private var lastCrashBox: String?
    private var lastGhost: UInt32?
    private var ghostWatchUntil = Date.distantPast
    @Published private(set) var savedUsername: String?
    @Published var usernameField = ""
    @Published var passwordField = ""
    private let keychain = LoginKeychain()
    private static let autoLoginKey = "autoLogin"
    private let engine: DeimosEngine?
    private var stopping = false
    private var adopting = false
    private var lastLocalEdit = Date.distantPast
    private var lastNoticeID = 0.0
    private static let defaultsKey = "engineFlags"

    init() {
        if let data = UserDefaults.standard.data(forKey: Self.defaultsKey),
           let saved = try? JSONDecoder().decode(EngineFlags.self, from: data) { flags = saved }
        else { flags = EngineFlags() }
        autoLogin = UserDefaults.standard.bool(forKey: Self.autoLoginKey)
        screenWatch = UserDefaults.standard.object(forKey: Self.screenWatchKey) as? Bool ?? true
        let saved = LoginKeychain().savedUsername()
        savedUsername = saved
        usernameField = saved ?? ""
        engine = EngineLayout.locate().map { DeimosEngine(layout: $0) }
        watchdog = engine.map { ScreenWatchdog(runDirectory: $0.runDirectory) }
        if engine == nil { message = EngineError.notInstalled.localizedDescription }
    }

    var canStart: Bool { engine != nil && !running }

    func start() {
        guard let engine else { return }
        var login: GameLogin?
        if autoLogin {
            let found = keychain.loadWithStatus()
            login = found.login
            if login == nil {
                message = found.status == errSecItemNotFound
                    ? "Automatic login is on but no login is saved."
                    : "The Keychain would not hand over the saved login (status \(found.status)). Save it again from this window, then press Start."
                return
            }
        }
        do {
            try engine.start(flags: flags, login: login)
            stopping = false; running = true; message = "Starting the engine…"
        } catch { message = error.localizedDescription }
    }

    func saveLogin() {
        let username = usernameField.trimmingCharacters(in: .whitespaces)
        guard !username.isEmpty, !passwordField.isEmpty else { message = "Enter both the username and the password."; return }
        do {
            try keychain.save(GameLogin(username: username, password: passwordField))
            passwordField = ""
            savedUsername = username
            message = "Login saved in your Keychain."
        } catch { message = "Could not save to the Keychain: \(error.localizedDescription)" }
    }

    func forgetLogin() {
        keychain.delete()
        savedUsername = nil; passwordField = ""; autoLogin = false
        message = "Saved login removed."
    }

    func stop() {
        guard let engine, running else { return }
        engine.requestStop()
        stopping = true
        message = status?.battle == true ? "Finishing the current duel, then detaching…" : "Detaching from the game…"
    }

    func poll() async {
        while !Task.isCancelled {
            refresh()
            try? await Task.sleep(nanoseconds: 500_000_000)
        }
    }

    /// Every three seconds while the engine runs: look at the game window and write what is
    /// on it for the engine. It only looks; the engine does any clicking.
    func watchScreen() async {
        while !Task.isCancelled {
            // After the engine stops because the game closed, keep looking for a while: a client
            // that dies can leave its Mac window on screen with nothing behind it.
            let afterClose = Date() < ghostWatchUntil
            if (running || afterClose), screenWatch, let watchdog {
                let hasClient = running && status?.phase != "waiting for the game"
                let report = await watchdog.tick(engineHasClient: hasClient)
                screenLine = report.summary
                if let box = report.crashDialog, box != lastCrashBox {
                    Self.notify("Wizard101 crashed and shows a \u{201C}\(box)\u{201D} box. The engine will close it" + (autoLogin ? " and start the game again." : "."))
                }
                lastCrashBox = report.crashDialog
                if let ghost = report.ghost, ghost.windowID != lastGhost {
                    lastGhost = ghost.windowID
                    await handleGhost(ghost)
                }
            } else if !screenLine.isEmpty {
                watchdog?.clear(); screenLine = ""; lastCrashBox = nil; lastGhost = nil
            }
            try? await Task.sleep(nanoseconds: 3_000_000_000)
        }
    }

    /// The game process behind this window is gone; only its Mac window is left.
    private func handleGhost(_ ghost: GhostWindow) async {
        guard flags.restartFrozenGame, autoLogin else {
            Self.notify("Wizard101 has died but left its window on screen. Quit that window (Force Quit if needed)" +
                        (running ? "; the engine is waiting for a fresh game." : "."))
            return
        }
        let closed = await ScreenWatchdog.close(ghost)
        Self.notify(closed ? "Closed a dead Wizard101 window. Automatic login starts the game again."
                           : "Wizard101 has died but left a window this app could not close. Force Quit it.")
    }

    private func refresh() {
        guard let engine else { return }
        let latest = engine.status()
        let alive = engine.isRunning
        if alive { status = latest }
        if alive, !running {
            // An engine started earlier (or from a terminal) is still attached: show its toggles, not ours.
            running = true
            if let latest, latest.phase == "running" {
                adopting = true
                flags = EngineFlags(questing: latest.questing ?? flags.questing, combat: latest.combat ?? flags.combat,
                                    dialogue: latest.dialogue ?? flags.dialogue, sideQuests: latest.sideQuests ?? flags.sideQuests,
                                    potions: latest.potions ?? flags.potions, healthGuard: latest.healthGuard ?? flags.healthGuard,
                                      restartFrozenGame: latest.restartFrozenGame ?? flags.restartFrozenGame)
                adopting = false
            }
        }
        if !alive, running {
            let asked = stopping || latest?.stopReason == "stop file"
            running = false; stopping = false
            message = latest?.stopReason.map { "Stopped: \($0)" } ?? "Stopped"
            if !asked { Self.notify(latest?.stopReason.map { "The engine stopped: \($0)" } ?? "The engine stopped unexpectedly.") }
            if latest?.stopReason?.contains("closed") == true { ghostWatchUntil = Date().addingTimeInterval(180) }
        }
        if alive, let notice = latest?.notice, notice.id != lastNoticeID {
            // A notice from before this window opened is old news.
            if Date().timeIntervalSince1970 - notice.id < 60 { Self.notify(notice.text) }
            lastNoticeID = notice.id
        }
        if alive, let latest, latest.phase == "running", Date().timeIntervalSince(lastLocalEdit) > 2 {
            // Toggles changed somewhere else (a terminal, another window): show what the engine has.
            let current = EngineFlags(questing: latest.questing ?? flags.questing, combat: latest.combat ?? flags.combat,
                                      dialogue: latest.dialogue ?? flags.dialogue, sideQuests: latest.sideQuests ?? flags.sideQuests,
                                      potions: latest.potions ?? flags.potions, healthGuard: latest.healthGuard ?? flags.healthGuard,
                                      restartFrozenGame: latest.restartFrozenGame ?? flags.restartFrozenGame)
            if current != flags { adopting = true; flags = current; adopting = false }
        }
        guard alive, !stopping, let latest else { return }
        switch latest.phase {
        case "waiting for the game": message = "Waiting for Wizard101. Open the game and enter the world."
        case "starting the game and logging in": message = "Starting Wizard101 and logging in…"
        case "attaching": message = "Attaching to the game…"
        case "waiting for a wizard to enter the world": message = "Waiting for you to pick a wizard and enter the world."
        case "running":
            message = latest.stuck != nil ? latest.stuck!
                : latest.battle == true ? "In a duel"
                : latest.recovering == true ? "Recovering health before the next fight" : "Running in the background"
        case "stopping": message = "Detaching from the game…"
        default: break
        }
    }

    /// Posted through the system's script runner, which needs no permission prompt of its own.
    static func notify(_ text: String) {
        let quoted = text.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"")
        let run = Process()
        run.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        run.arguments = ["-e", "display notification \"\(quoted)\" with title \"WizardModeMac\" sound name \"Glass\""]
        try? run.run()
    }

    private func flagsChanged() {
        if let data = try? JSONEncoder().encode(flags) { UserDefaults.standard.set(data, forKey: Self.defaultsKey) }
        guard running, !adopting, let engine else { return }
        lastLocalEdit = Date()
        do { try engine.setFlags(flags) } catch { message = error.localizedDescription }
    }
}

struct EnginePanel: View {
    @ObservedObject var session: EngineSession
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("WizardModeMac", systemImage: "wand.and.stars").font(.title2.bold())
            VStack(alignment: .leading, spacing: 4) {
                Text(session.status?.displayZone ?? "Not attached").font(.callout.monospaced())
                if let objective = session.status?.displayObjective {
                    Text(objective).font(.callout).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
                if let health = session.status?.health, let maximum = session.status?.maxHealth {
                    Text("Health \(health)/\(maximum)" + (session.status?.mana.map { " · Mana \($0)" } ?? "")
                         + (session.status?.level.map { " · Level \($0)" } ?? ""))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Divider()
            Toggle("Questing", isOn: $session.flags.questing)
            Toggle("Combat", isOn: $session.flags.combat)
            Toggle("Dialogue", isOn: $session.flags.dialogue)
            Toggle("Accept side quests", isOn: $session.flags.sideQuests).disabled(!session.flags.dialogue).padding(.leading, 20)
            Toggle("Use and buy potions", isOn: $session.flags.potions)
            Toggle("Recover health before fights", isOn: $session.flags.healthGuard)
            Toggle("Watch the screen for pop-ups and freezes", isOn: $session.screenWatch)
            Toggle("Restart the game if it freezes or dies", isOn: $session.flags.restartFrozenGame)
                .disabled(!session.screenWatch || !session.autoLogin).padding(.leading, 20)
                .help("Needs automatic login. After three minutes of a still screen and no progress, or when the game has died but left its window, the game is closed and started again.")
            DisclosureGroup("Automatic login") {
                VStack(alignment: .leading, spacing: 8) {
                    Toggle("Start the game, log in and recover after a crash", isOn: $session.autoLogin)
                        .disabled(session.savedUsername == nil || session.running)
                    if let saved = session.savedUsername {
                        HStack {
                            Text("Saved in Keychain for \(saved)").font(.caption).foregroundStyle(.secondary)
                            Spacer()
                            Button("Forget") { session.forgetLogin() }.disabled(session.running)
                        }
                    }
                    TextField("Username", text: $session.usernameField).textContentType(.username)
                    SecureField("Password", text: $session.passwordField).textContentType(.password)
                    HStack {
                        Spacer()
                        Button("Save in Keychain") { session.saveLogin() }.disabled(session.passwordField.isEmpty)
                    }
                    Text("The password is stored only in your macOS Keychain and handed straight to the game. Starting the game this way skips the launcher's update step.")
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }.padding(.top, 6)
            }
            Divider()
            Text(session.message).font(.callout).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            if !session.screenLine.isEmpty {
                Text(session.screenLine).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                Spacer()
                if session.running { Button("Stop") { session.stop() }.keyboardShortcut(.cancelAction) }
                else { Button("Start") { session.start() }.keyboardShortcut(.defaultAction).disabled(!session.canStart) }
            }
            Text("Runs in the background on the official game. Toggles apply immediately. Stays in Wizard City, one wizard, no speed changes. It hooks the game client, which can get an account banned.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(22).frame(width: 380)
        .task { await session.poll() }
        .task { await session.watchScreen() }
    }
}
