import AppKit
import CoreGraphics
import Security
import SwiftUI
import WizardModeCore

/// Front end for the Deimos engine: live On/Off toggles, a status readout and the live activity log.
@MainActor
final class EngineSession: ObservableObject {
    /// What the window shows. While an engine runs this is what it reports; only the user's own
    /// edits are saved (`switches`).
    @Published var flags: EngineFlags { didSet { if flags != oldValue { flagsChanged(from: oldValue) } } }
    /// The user's own switches, kept apart from the engine's (SwitchMemory). Saved, and used by Start.
    private var switches: SwitchMemory
    @Published private(set) var status: EngineStatus?
    /// How the engine is doing beyond its phase: starting, running, busy, stopping (EngineLiveness).
    @Published private(set) var liveState: EngineLiveness.State = .idle
    @Published private(set) var running = false {
        didSet {
            // The Mac stays awake while an engine runs (KeepAwake), and may sleep again after.
            keepAwake.hold(running)
            if oldValue, !running { showUserSwitches() }
        }
    }
    /// True while on battery, where a closed lid still means sleep.
    @Published private(set) var onBattery = false
    private let keepAwake = KeepAwake()
    private var powerCheckedAt = Date.distantPast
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
    /// The worlds the engine offers for "Side quests in ... only" (its worlds.json, from game data).
    @Published private(set) var worldChoices: [WorldChoice] = []
    private var worldListRead = Date.distantPast
    /// Set while the screen watch cannot look at the game (ScreenPermission).
    @Published private(set) var screenBlind: String?
    /// What a first run needs (SetupChecks), checked every few seconds.
    @Published private(set) var setupChecks: [SetupCheck] = []
    @Published private(set) var setupSeen = UserDefaults.standard.bool(forKey: EngineSession.setupSeenKey)
    private static let setupSeenKey = "setupCardSeen"
    private var toldBlind = false
    private static let screenWatchKey = "screenWatch"
    private static let grantedBuildKey = "screenGrantedBuild"
    private let thisBuild = ScreenPermission.currentBuild()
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
    /// Follows the engine by its run id, heartbeat, event-loop lag and Mac process, so a busy
    /// engine is not taken for a stopped one (user, 2026-11-26: "The engine stopped unexpectedly"
    /// every 5 seconds while it ran fine; stability plan, cause C).
    private var liveness = EngineLiveness()
    private var adopting = false
    private var lastLocalEdit = Date.distantPast
    private var lastNoticeID = 0.0
    /// Starts the engine again after it stops on its own (see EngineRestartPolicy).
    private var restarts = EngineRestartPolicy()
    private var restartAt: Date?
    private static let defaultsKey = "engineFlags"
    private static let defaultsVersionKey = "engineFlagsDefaultsVersion"

    init() {
        let savedData = UserDefaults.standard.data(forKey: Self.defaultsKey)
        var savedFlags = savedData.flatMap { try? JSONDecoder().decode(EngineFlags.self, from: $0) } ?? EngineFlags()
        // Switches saved under older defaults are read as the current ones once (EngineFlags.defaultsVersion).
        let savedVersion = UserDefaults.standard.integer(forKey: Self.defaultsVersionKey)   // 0: never written
        if savedVersion < EngineFlags.defaultsVersion {
            savedFlags = savedFlags.upgradedSaved(from: savedVersion)
            if savedData != nil, let data = try? JSONEncoder().encode(savedFlags) {
                UserDefaults.standard.set(data, forKey: Self.defaultsKey)
            }
            UserDefaults.standard.set(EngineFlags.defaultsVersion, forKey: Self.defaultsVersionKey)
        }
        switches = SwitchMemory(saved: savedFlags)
        flags = savedFlags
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
        restartAt = nil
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
        // The user's own switches, not ones an earlier engine had switched off by itself.
        showUserSwitches()
        do {
            let runId = try engine.start(flags: switches.saved, login: login)
            liveness.started(runId: runId)
            liveState = liveness.state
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
        restartAt = nil
        guard let engine, running else { return }
        engine.requestStop()
        stopping = true
        // The deadline after which the window says what is still running. A duel is played out first.
        liveness.stopRequested(inDuel: status?.battle == true)
        liveState = liveness.state
        message = status?.battle == true ? "Finishing the current duel, then detaching…" : "Detaching from the game…"
    }

    /// Every new macOS crash report of this app, Wine or the game goes into run/incidents.jsonl
    /// with what crashed and where (user, 2026-11-26: "whenever you see the quit unexpectedly
    /// thing can you log it and find out why"). The app's own crash is found on its next launch.
    private var lastCrashScan = Date.distantPast
    private static let crashScanKey = "lastCrashScan"

    private func scanCrashReports() {
        guard let engine, Date().timeIntervalSince(lastCrashScan) >= 15 else { return }
        lastCrashScan = Date()
        let since = (UserDefaults.standard.object(forKey: Self.crashScanKey) as? Date) ?? Date().addingTimeInterval(-3600)
        let reports = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Logs/DiagnosticReports")
        var newest = since
        for url in IncidentLog.newCrashReports(in: reports, since: since) {
            let date = (try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? Date()
            newest = max(newest, date)
            guard let text = try? String(contentsOf: url, encoding: .utf8), var incident = IncidentLog.crash(fromReport: text) else { continue }
            incident.details["report"] = url.lastPathComponent
            IncidentLog.record(incident, runDirectory: engine.runDirectory)
            Self.notify("Logged: \(incident.summary.prefix(120))")
        }
        UserDefaults.standard.set(newest, forKey: Self.crashScanKey)
    }

    func poll() async {
        while !Task.isCancelled {
            refresh()
            scanCrashReports()
            if Date().timeIntervalSince(powerCheckedAt) >= 10 {
                powerCheckedAt = Date()
                let battery = KeepAwake.onBattery
                if battery != onBattery { onBattery = battery }
            }
            if let at = restartAt, Date() >= at {
                restartAt = nil
                if !running { start() }
            }
            try? await Task.sleep(nanoseconds: 500_000_000)
        }
    }

    /// Every three seconds while the engine runs: look at the game window and write what is
    /// on it for the engine. It only looks; the engine does any clicking.
    func watchScreen() async {
        while !Task.isCancelled {
            checkScreenPermission()
            checkSetup()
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

    /// The "Getting started" card shows while something required is missing, and on a first
    /// launch until the user has seen it.
    var showSetup: Bool { !setupChecks.isEmpty && (SetupChecks.needsAttention(setupChecks) || !setupSeen) }

    func dismissSetup() {
        setupSeen = true
        UserDefaults.standard.set(true, forKey: Self.setupSeenKey)
    }

    private func checkSetup() {
        let checks = SetupChecks.evaluate(gameFound: DeimosEngine.gameInstalled(at: engine?.gameApp ?? DeimosEngine.defaultGameApp()),
                                          runtimeReady: engine != nil,
                                          screenRecording: screenWatch ? CGPreflightScreenCaptureAccess() : nil,
                                          loginSaved: savedUsername != nil)
        if checks != setupChecks { setupChecks = checks }
    }

    /// Checked every three seconds, engine running or not: a blind screen watch is said loudly.
    private func checkScreenPermission() {
        guard screenWatch else { screenBlind = nil; return }
        let allowed = CGPreflightScreenCaptureAccess()
        if allowed { UserDefaults.standard.set(thisBuild, forKey: Self.grantedBuildKey) }
        let problem = ScreenPermission.problem(allowed: allowed,
                                               grantedBuild: UserDefaults.standard.string(forKey: Self.grantedBuildKey),
                                               currentBuild: thisBuild)
        screenBlind = problem.map(ScreenPermission.advice)
        if let screenBlind, !toldBlind {
            toldBlind = true
            Self.notify(screenBlind)
        }
    }

    func openScreenRecordingSettings() { NSWorkspace.shared.open(ScreenPermission.settingsURL) }

    /// Clears this app's Screen Recording entry, which macOS keeps for an older build, and asks again.
    func resetScreenPermission() {
        let reset = Process()
        reset.executableURL = URL(fileURLWithPath: "/usr/bin/tccutil")
        reset.arguments = ["reset", "ScreenCapture", Bundle.main.bundleIdentifier ?? "io.github.NcollegeB.WizardModeMac"]
        try? reset.run()
        reset.waitUntilExit()
        CGRequestScreenCaptureAccess()
        openScreenRecordingSettings()
    }

    /// macOS applies a new Screen Recording grant only to an app started after it.
    func relaunch() {
        if running { stop() }
        let open = Process()
        open.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        open.arguments = ["-n", Bundle.main.bundleURL.path]
        DispatchQueue.main.asyncAfter(deadline: .now() + (running ? 5 : 0.5)) {
            try? open.run()
            NSApp.terminate(nil)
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
        if Date().timeIntervalSince(worldListRead) > 10 {
            worldListRead = Date()
            let found = WorldChoice.load(from: engine.worldListFile)
            if found != worldChoices { worldChoices = found }
        }
        let latest = engine.status()
        let wasActive = liveness.state.isActive
        let state = liveness.observe(status: latest, ownProcess: engine.ownRun, processExists: DeimosEngine.processExists)
        if state != liveState { liveState = state }
        guard state.isActive else {
            if wasActive || running { engineEnded(state, latest: latest) }
            return
        }
        // Only the followed run's status: while a new engine waits for an old one, the file is the old one's.
        let current = latest.flatMap { $0.runId == nil || $0.runId == liveness.runId ? $0 : nil }
        if let current { status = current }
        if !running {
            // An engine started earlier (or from a terminal) is still attached: show its toggles, not ours.
            running = true
            if let current, current.phase == "running" { showEngineSwitches(current.flags(over: flags)) }
        }
        if let notice = current?.notice, notice.id != lastNoticeID {
            // A notice from before this window opened is old news.
            if Date().timeIntervalSince1970 - notice.id < 60 { Self.notify(notice.text) }
            lastNoticeID = notice.id
        }
        if let current, current.phase == "running", Date().timeIntervalSince(lastLocalEdit) > 2 {
            // Toggles changed somewhere else (a terminal, another window): show what the engine has.
            showEngineSwitches(current.flags(over: flags))
        }
        message = Self.describe(state, status: current)
    }

    /// The status card's line for an engine that is there.
    static func describe(_ state: EngineLiveness.State, status: EngineStatus?, now: Date = Date()) -> String {
        switch state {
        case .starting:
            return "Starting the engine…"
        case .busy(let seconds):
            if let status, now.timeIntervalSince1970 - status.updated < EngineLiveness.heartbeatTolerance {
                return "Busy with a long step (\(seconds) s behind)"
            }
            return "Not reporting for \(seconds) s, but its process is still running"
        case .stopping(let seconds, let overdue):
            guard overdue else {
                return (status?.battle == true ? "Finishing the current duel, then detaching…" : "Detaching from the game…") + " \(seconds) s"
            }
            // Past the deadline: say what is still there. The game itself is never ended.
            var still = "Not stopped after \(seconds) s. "
            if let status, now.timeIntervalSince1970 - status.updated < EngineLiveness.heartbeatTolerance {
                still += "The engine still reports \u{201C}\(status.phase)\u{201D}"
                if let leftovers = status.leftovers, leftovers > 0 { still += " with \(leftovers) task\(leftovers == 1 ? "" : "s") that would not stop" }
                still += "."
            } else if let pid = status?.hostPid {
                still += "The engine has gone quiet, but its process (\(pid)) is still running."
            } else {
                still += "The engine has gone quiet but has not exited."
            }
            return still + " The game is left as it is. Press Stop to ask again."
        case .running:
            guard let status else { return "Running" }
            switch status.phase {
            case "waiting for the game": return "Waiting for Wizard101. Open the game and enter the world."
            case "starting the game and logging in": return "Starting Wizard101 and logging in…"
            case "attaching": return "Attaching to the game…"
            case "waiting for the last engine to exit": return "Waiting for the last engine to let go of the game…"
            case "waiting for a wizard to enter the world": return "Waiting for you to pick a wizard and enter the world."
            case "running":
                return status.stuck ?? (status.battle == true ? "In a duel" : nil) ?? status.pauseText ?? status.teamUp
                    ?? (status.recovering == true ? "Recovering health before the next fight" : "Running in the background")
            case "stopping": return "Detaching from the game…"
            default: return status.phase.prefix(1).uppercased() + status.phase.dropFirst()
            }
        case .idle, .stopped, .gone, .anotherEngine:
            return ""
        }
    }

    /// Once for every engine that ends: the window shows it, says it once, and starts it again
    /// only for a stop a new start can fix (EngineRestartPolicy).
    private func engineEnded(_ state: EngineLiveness.State, latest: EngineStatus?) {
        guard let engine else { return }
        let askedHere = stopping
        liveness.reset()
        liveState = .idle
        running = false; stopping = false
        let code: String?, reason: String?, asked: Bool
        switch state {
        case .stopped(let stop):
            code = stop.code; reason = stop.reason; asked = askedHere || stop.requested
        case .anotherEngine:
            // This start gave way to an engine that was already attached. If that one still
            // reports, the next look follows it; otherwise it holds the game without reporting.
            message = "Another engine is already attached to the game, so this one gave way. If that engine reports, the window follows it; if not, wait a minute and press Start again."
            Self.notify("Another engine is already attached to the game, so this one did not start.")
            return
        default:
            code = nil; reason = nil; asked = askedHere
        }
        message = asked ? "Stopped" : reason.map { "Stopped: \($0)" } ?? "The engine ended without saying why"
        let said = reason.map { "The engine stopped: \($0)" } ?? "The engine ended without saying why"
        if !asked, reason == nil {
            IncidentLog.record(IncidentLog.engineStop(status: latest, runDirectory: engine.runDirectory), runDirectory: engine.runDirectory)
        }
        if !asked, restarts.shouldRestart(code: code, reason: reason, enabled: flags.restartFrozenGame && autoLogin) {
            // Nothing drives the wizard while the engine is stopped, so it is started again.
            restartAt = Date().addingTimeInterval(EngineRestartPolicy.delay)
            message += ". Starting it again in a minute."
            Self.notify(said + ". Starting it again in a minute.")
        } else if !asked { Self.notify(said + ".") }
        let closed = ["game_closed", "game_closed_during_login", "closed_too_often"].contains(code ?? "") || reason?.contains("closed") == true
        if closed { ghostWatchUntil = Date().addingTimeInterval(180) }
    }

    /// A macOS notification. Repeats and bursts are folded (Notices, NoticeGate).
    static func notify(_ text: String) {
        Notices.post(text)
    }

    /// Only an edit made in this window is the user's. Switches taken over from a running engine
    /// are shown, never saved: the engine pauses questing by itself, and saving that left questing
    /// off for the next Start (stability plan 2026-11-26, cause E).
    private func flagsChanged(from old: EngineFlags) {
        guard !adopting else { return }
        if switches.userEdited(from: old, to: flags), let data = try? JSONEncoder().encode(switches.saved) {
            UserDefaults.standard.set(data, forKey: Self.defaultsKey)
        }
        guard running, let engine else { return }
        lastLocalEdit = Date()
        do { try engine.setFlags(flags) } catch { message = error.localizedDescription }
    }

    /// Shows what a running engine reports, without saving it.
    private func showEngineSwitches(_ reported: EngineFlags) {
        switches.engineReported(reported)
        guard reported != flags else { return }
        adopting = true; flags = reported; adopting = false
    }

    /// Back to the user's own switches once no engine is running.
    private func showUserSwitches() {
        switches.engineGone()
        guard switches.shown != flags else { return }
        adopting = true; flags = switches.shown; adopting = false
    }
}

struct EnginePanel: View {
    @ObservedObject var session: EngineSession
    @StateObject private var activity = ActivityModel()
    @StateObject private var updater = UpdaterLink()

    var body: some View {
        HStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    header
                    if session.screenBlind != nil {
                        // Said at the top as well: a blind screen watch is how a stuck menu went unseen (2026-11-26).
                        Label("Screen watch is blind: no Screen Recording for this build. See Screen watch below.",
                              systemImage: "exclamationmark.triangle.fill")
                            .font(Theme.body(13, .bold)).foregroundStyle(.white)
                            .padding(10).frame(maxWidth: .infinity, alignment: .leading)
                            .background(RoundedRectangle(cornerRadius: 10).fill(Color.red))
                    }
                    if session.showSetup { setupCard }
                    statusCard
                    Card(title: "Automation", systemImage: nil) {
                        Toggle(isOn: $session.flags.questing) {
                            OptionLabel(title: "Questing", detail: "Teleports to each quest goal", systemImage: "map.fill", school: .myth)
                        }
                        Picker("Getting around", selection: $session.flags.travelMode) {
                            Text("Teleport").tag("jump")
                            Text("Short hops").tag("hops")
                            Text("Walk").tag("walk")
                        }
                        .pickerStyle(.segmented).padding(.leading, 38)
                        .help("Teleport: one jump straight to the goal. Short hops: teleports of at most 1,500 units that never overshoot. Walk: on foot along the zone's paths, with one jump where walking can't get there. Changes apply at once.")
                        Toggle(isOn: $session.flags.combat) {
                            OptionLabel(title: "Combat", detail: "Plays every duel by itself", systemImage: "flame.fill", school: .fire)
                        }
                        Toggle(isOn: $session.flags.smartCombat) {
                            Text("Pick cards and targets by enemy health").font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.ink)
                        }
                        .disabled(!session.flags.combat).padding(.leading, 38)
                        Toggle(isOn: $session.flags.dialogue) {
                            OptionLabel(title: "Dialogue", detail: "Clicks through NPC talk", systemImage: "text.bubble.fill", school: .ice)
                        }
                        Toggle(isOn: $session.flags.sideQuests) {
                            Text("Accept side quests").font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.ink)
                        }
                        .disabled(!session.flags.dialogue).padding(.leading, 38)
                        Toggle(isOn: $session.flags.stayInWorld) {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("Side quests in one world only").font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.ink)
                                // The world list (user, 2026-11-26: "a drop down list, not change the UI too much").
                                Picker("World", selection: $session.flags.stayWorld) {
                                    Text("The world he is in").tag("")
                                    ForEach(session.worldChoices) { world in Text(world.name).tag(world.key) }
                                    if !session.flags.stayWorld.isEmpty,
                                       !session.worldChoices.contains(where: { $0.key == session.flags.stayWorld }) {
                                        Text(session.flags.stayWorld).tag(session.flags.stayWorld)
                                    }
                                }
                                .labelsHidden().pickerStyle(.menu).fixedSize()
                                .disabled(!session.flags.stayInWorld)
                            }
                        }
                        .disabled(!session.flags.dialogue || !session.flags.sideQuests).padding(.leading, 38)
                        .help("Does the quests the quest book lists under one world, and switches off a main quest that leads to another. A world picked from the list is where he is taken (the dorm, then the Spiral door) and kept. When none is left, the game's Quest Finder points him to a new one.")
                        Toggle(isOn: $session.flags.member) {
                            Text("Account has a membership").font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.ink)
                        }
                        .padding(.leading, 38)
                        .help("On: no area is skipped as behind the membership paywall. Off: at a paywall he presses No Thanks, tells you, and does another quest. If the game asks for a membership anyway, he goes back to skipping and tells you.")
                    }
                    Card(title: "Health", systemImage: nil) {
                        Toggle(isOn: $session.flags.potions) {
                            OptionLabel(title: "Potions", detail: "Drinks and buys potions", systemImage: "drop.fill", school: .storm)
                        }
                        Toggle(isOn: $session.flags.healthGuard) {
                            OptionLabel(title: "Recover before fights", detail: "Potion, wisps or rest below 70% health or 30% mana",
                                        systemImage: "heart.fill", school: .life)
                        }
                        Toggle(isOn: $session.flags.teamUpAfterLoss) {
                            OptionLabel(title: "Team Up after a boss loss", detail: "Rematch with other wizards, solo after the wait below",
                                        systemImage: "person.3.fill", school: .balance)
                        }
                        .help("Off by default. After a lost duel, the next sigil on that quest is entered through Team Up. If no team forms in the wait below, he leaves the queue (and checks it is gone) and goes in alone.")
                        Toggle(isOn: $session.flags.teamUpAlways) {
                            OptionLabel(title: "Always use Team Up first", detail: "Every boss or dungeon that offers it, no loss needed",
                                        systemImage: "person.3.sequence.fill", school: .balance)
                        }
                        .help("On by default. Tries Team Up once at every boss fight or dungeon entrance where the game shows the Team Up button, without waiting to lose first. If no team forms in the wait below, he leaves the queue (and checks it is gone) and goes in alone.")
                        Picker("Wait for a team", selection: $session.flags.teamUpWaitMinutes) {
                            ForEach(EngineFlags.teamUpWaits, id: \.self) { minutes in
                                Text("\(minutes) min").tag(minutes)
                            }
                        }
                        .pickerStyle(.segmented).padding(.leading, 38)
                        .disabled(!session.flags.teamUpAfterLoss && !session.flags.teamUpAlways)
                        .help("How long he waits in the Team Up queue before he leaves it and goes in alone. 7 minutes by default: many dungeons and side quests are too hard solo. Changes apply to the next queue.")
                    }
                    Card(title: "Spell training", systemImage: nil) {
                        Toggle(isOn: $session.flags.spellTraining) {
                            OptionLabel(title: "Learn school spells", detail: "Visits the trainer when a new spell opens up",
                                        systemImage: "book.closed.fill", school: .death)
                        }
                        if session.flags.spellTraining, let note = session.status?.spellTrainingNote, !note.isEmpty {
                            Label(note, systemImage: "sparkles")
                                .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft)
                                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                        }
                    }
                    Card(title: "Screen watch", systemImage: nil) {
                        Toggle(isOn: $session.screenWatch) {
                            OptionLabel(title: "Watch the screen", detail: "Closes pop-ups and spots a frozen game",
                                        systemImage: "eye.fill", school: .storm)
                        }
                        Toggle(isOn: $session.flags.restartFrozenGame) {
                            Text("Restart the game if it freezes, dies or stays stuck").font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.ink)
                        }
                        .disabled(!session.autoLogin).padding(.leading, 38)
                        .help("Needs automatic login. The game is closed and started again after three minutes of a still screen and no progress, when it has died but left its window, or when three restarts of questing, combat and dialogue did not get the wizard moving on his objective (twice per objective at most), or when Play and a fresh login did not get him back from the character screen. The engine itself is started again a minute after it stops on an error (three times an hour at most). Freezes and dead windows also need the screen watch.")
                        if let blind = session.screenBlind {
                            VStack(alignment: .leading, spacing: 8) {
                                Label(blind, systemImage: "exclamationmark.triangle.fill")
                                    .font(Theme.body(12.5, .bold)).foregroundStyle(.red)
                                    .fixedSize(horizontal: false, vertical: true)
                                HStack {
                                    Button("Open settings") { session.openScreenRecordingSettings() }
                                    Button("Reset permission") { session.resetScreenPermission() }
                                    Button("Quit and reopen") { session.relaunch() }
                                }
                            }
                            .padding(10)
                            .background(RoundedRectangle(cornerRadius: 10).fill(Color.red.opacity(0.12)))
                        } else if !session.screenLine.isEmpty {
                            Label(session.screenLine, systemImage: "eye")
                                .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    Card(title: "Gear", systemImage: nil) {
                        Toggle(isOn: $session.flags.autoEquip) {
                            OptionLabel(title: "Wear the best gear", detail: "Damage first, from what is in the backpack",
                                        systemImage: "shield.lefthalf.filled", school: .balance)
                        }
                        if session.flags.autoEquip, let note = session.status?.autoEquipNote, !note.isEmpty {
                            Label(note, systemImage: "sparkles")
                                .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft)
                                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                        }
                    }
                    DeckSection(engineRunning: session.running)
                    loginCard
                    Text("Runs in the background on the official game. Changes apply at once. One wizard, no speed changes. It hooks the game client, which can get an account banned.")
                        .font(Theme.body(11, .medium)).foregroundStyle(Theme.onSky.opacity(0.85)).lift()
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 6)
                    buildFooter
                }
                .padding(18)
            }
            .scrollIndicators(.never)
            .frame(width: 370)
            Rectangle().fill(LinearGradient(colors: [.white.opacity(0), .white.opacity(0.6), .white.opacity(0)], startPoint: .top, endPoint: .bottom))
                .frame(width: 1)
            ActivityLogView(model: activity, engineLive: session.running)
                .frame(minWidth: 480)
        }
        .background(AeroBackdrop())
        .environment(\.colorScheme, .dark)
        .toggleStyle(OnOffToggleStyle())
        .tint(Theme.deepSky)
        .frame(minWidth: 920, minHeight: 640)
        .task { await session.poll() }
        .task { await activity.run() }
        .task { await session.watchScreen() }
        .task { await updater.poll() }
    }

    /// Which build this is, and whether the running engine is the same one. The updater installs
    /// main by itself, so the window says which code it runs.
    private var buildFooter: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(BuildInfo.current.label())
                .font(Theme.body(10.5, .medium).monospacedDigit()).foregroundStyle(Theme.onSky.opacity(0.7)).lift()
                .textSelection(.enabled)
            if session.running, let mismatch = BuildInfo.current.mismatch(engineBuild: session.status?.build) {
                Label(mismatch, systemImage: "exclamationmark.triangle.fill")
                    .font(Theme.body(11, .semibold)).foregroundStyle(Theme.School.myth.bright).lift()
                    .fixedSize(horizontal: false, vertical: true)
            }
            // The automatic updater, for the copy it installs: what it is doing, and its two buttons.
            if updater.isManagedCopy, let update = updater.state {
                if let line = update.footerLine {
                    Label(line, systemImage: update.isProblem ? "exclamationmark.triangle.fill" : "arrow.down.circle")
                        .font(Theme.body(11, .semibold))
                        .foregroundStyle(update.isProblem ? Theme.School.myth.bright : Theme.onSky.opacity(0.85)).lift()
                        .fixedSize(horizontal: false, vertical: true)
                }
                if update.canInstall || update.canGoBack {
                    HStack(spacing: 12) {
                        if update.canInstall { Button("Install and reopen") { updater.install() } }
                        if update.canGoBack { Button("Go back to the previous version") { updater.goBack() } }
                    }
                    .buttonStyle(.link).font(Theme.body(11, .semibold))
                    .disabled(session.running || updater.working)
                    .help(session.running ? "Stop the engine first." : "The app closes and opens again on the other version.")
                }
                if let answer = updater.answer {
                    Text(answer).font(Theme.body(11, .medium)).foregroundStyle(Theme.onSky.opacity(0.85)).lift()
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.horizontal, 6)
    }

    private var header: some View {
        HStack(spacing: 12) {
            // A glass orb.
            ZStack {
                Circle().fill(RadialGradient(colors: [Theme.hex(0x7FE3FF), Theme.hex(0x1E9BE0), Theme.hex(0x0B4F8A)],
                                             center: UnitPoint(x: 0.5, y: 0.85), startRadius: 2, endRadius: 34))
                Ellipse()
                    .fill(LinearGradient(colors: [.white.opacity(0.85), .white.opacity(0.05)], startPoint: .top, endPoint: .bottom))
                    .frame(width: 36, height: 22)
                    .offset(y: -11)
                Image(systemName: "wand.and.stars")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(.white)
                    .shadow(color: Theme.hex(0x0B4F8A, 0.9), radius: 1.5)
            }
            .frame(width: 48, height: 48)
            .overlay(Circle().strokeBorder(.white.opacity(0.9), lineWidth: 1.5))
            .shadow(color: Theme.hex(0x00304D, 0.4), radius: 6, y: 3)
            VStack(alignment: .leading, spacing: 0) {
                Text("WizardModeMac")
                    .font(Theme.title(23))
                    .foregroundStyle(Theme.onSky)
                    .lift()
                    .lineLimit(1).minimumScaleFactor(0.8)
                Text("Deimos for the Mac game").font(Theme.body(11.5, .medium)).foregroundStyle(Theme.onSky.opacity(0.9)).lift()
            }
            Spacer(minLength: 4)
            StatusPill(state: RunState(running: session.running, status: session.status, liveness: session.liveState))
        }
    }

    /// What a first run needs, each with its one-line fix.
    private var setupCard: some View {
        Card(title: "Getting started", systemImage: nil) {
            ForEach(session.setupChecks) { check in
                VStack(alignment: .leading, spacing: 2) {
                    Label(check.title, systemImage: check.ok ? "checkmark.circle.fill" : check.required ? "xmark.circle.fill" : "circle")
                        .font(Theme.body(12.5, .semibold))
                        .foregroundStyle(check.ok ? Theme.School.life.deep : check.required ? Color.red : Theme.inkSoft)
                    if !check.ok {
                        Text(check.fix)
                            .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft)
                            .fixedSize(horizontal: false, vertical: true).padding(.leading, 22)
                    }
                }
            }
            if !SetupChecks.needsAttention(session.setupChecks) {
                Button("Got it") { session.dismissSetup() }
            }
        }
    }

    private var statusCard: some View {
        Card {
            VStack(alignment: .leading, spacing: 3) {
                Label(session.status?.displayZone ?? "Not attached", systemImage: "mappin.and.ellipse")
                    .font(Theme.body(14.5, .bold)).foregroundStyle(Theme.ink)
                if let objective = session.status?.displayObjective {
                    Label(objective, systemImage: "scroll.fill")
                        .font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.School.ice.deep)
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
            }
            .halo()
            if let health = session.status?.health, let maximum = session.status?.maxHealth {
                MeterBar(label: "Health", value: health, maximum: maximum, systemImage: "heart.fill", school: .fire)
            }
            if session.status?.level != nil || session.status?.mana != nil {
                HStack(spacing: 6) {
                    if let level = session.status?.level { Chip(text: "Level \(level)", systemImage: "star.fill", school: .myth) }
                    if let mana = session.status?.mana { Chip(text: "Mana \(mana)", systemImage: "drop.fill", school: .ice) }
                }
            }
            if let teamUp = session.status?.teamUp {
                Chip(text: teamUp, systemImage: "person.3.fill", school: .balance)
            }
            if !session.message.isEmpty {
                Label(session.message, systemImage: "sparkles")
                    .font(Theme.body(12.5, .medium)).foregroundStyle(Theme.ink)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
            if session.running, session.onBattery {
                // The app keeps the Mac awake while the engine runs, but nothing keeps a closed lid on battery awake.
                Label("On battery: the Mac stays awake while this runs, but closing the lid still puts it to sleep.",
                      systemImage: "battery.50")
                    .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if session.running {
                Button { session.stop() } label: { Label("Stop", systemImage: "stop.fill") }
                    .buttonStyle(GemButtonStyle(school: .fire))
                    .keyboardShortcut(.cancelAction)
            } else {
                Button { session.start() } label: { Label("Start", systemImage: "play.fill") }
                    .buttonStyle(GemButtonStyle(school: .life))
                    .keyboardShortcut(.defaultAction).disabled(!session.canStart)
            }
        }
    }

    private var loginCard: some View {
        Card(title: "Automatic login", systemImage: nil) {
            Toggle(isOn: $session.autoLogin) {
                OptionLabel(title: "Log in by itself", detail: "Starts the game and recovers after a crash",
                            systemImage: "key.fill", school: .balance)
            }
            .disabled(session.savedUsername == nil || session.running)
            DisclosureGroup {
                VStack(alignment: .leading, spacing: 8) {
                    TextField("Username", text: $session.usernameField).textContentType(.username)
                    SecureField("Password", text: $session.passwordField).textContentType(.password)
                    HStack {
                        if session.savedUsername != nil {
                            Button("Forget") { session.forgetLogin() }.disabled(session.running)
                        }
                        Spacer()
                        Button("Save in Keychain") { session.saveLogin() }.disabled(session.passwordField.isEmpty)
                    }
                    Text("The password is stored only in your macOS Keychain and handed straight to the game. Starting the game this way skips the launcher's update step.")
                        .font(Theme.body(11, .medium)).foregroundStyle(Theme.inkSoft).fixedSize(horizontal: false, vertical: true)
                }
                .textFieldStyle(.roundedBorder)
                .font(Theme.body(12.5, .medium))
                .padding(.top, 6)
            } label: {
                Text(session.savedUsername.map { "Saved in Keychain for \($0)" } ?? "Save a login")
                    .font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.ink)
            }
            .tint(Theme.deepSky)
        }
    }
}
