import Foundation

/// The three Deimos toggles, plus its side-quest and potion settings. Written to the engine's control file.
public struct EngineFlags: Codable, Equatable, Sendable {
    public var questing: Bool
    public var combat: Bool
    public var dialogue: Bool
    public var sideQuests: Bool
    /// Deimos default: drink a potion when health or mana is low and buy refills in the Commons.
    public var potions: Bool
    /// Not in Deimos: below 60% health, stop questing, collect wisps and rest until back at 70% (more where the zone's duels cost more).
    public var healthGuard: Bool
    /// Not in Deimos: with automatic login, close and restart a game whose screen has stood still
    /// for three minutes while the engine also saw no progress. Off unless turned on.
    public var restartFrozenGame: Bool
    /// Not in Deimos, off by default: after a lost duel, enter the next sigil on that objective through Team Up.
    public var teamUpAfterLoss: Bool
    /// Not in Deimos, on by default: try Team Up first at every boss or dungeon entrance that offers it,
    /// once per objective, without waiting for a loss. The game's own Team Up button decides where it applies.
    public var teamUpAlways: Bool
    /// Not in Deimos, off by default: side quests of the world he is in (the quest book's own
    /// world label), switching off a main quest that leads to another world.
    public var stayInWorld: Bool
    /// Which world "Side quests in this world only" means: "" for the world he is in, or a world's
    /// key from the engine's `worlds.json` ("Krokotopia"), which he is taken to and kept in.
    public var stayWorld: String
    /// Not in Deimos, off by default: the account has a membership, so no zone is skipped as
    /// behind the paywall (user, 2026-11-28: "add a toggle between membership and not").
    public var member: Bool
    /// Not in Deimos, on by default: learn the school's free spells from its trainers, wherever the game places them, when the level allows.
    public var spellTraining: Bool
    /// While on, spell training goes to the trainer and reports what it would learn, but buys nothing.
    public var spellTrainingDryRun: Bool
    /// Not in Deimos, on by default: wear the best hat, robe, boots, wand, athame, amulet and ring the wizard already owns.
    public var autoEquip: Bool
    /// While on, auto equip only reports what it would put on and never opens the backpack.
    public var autoEquipDryRun: Bool
    /// Not in Deimos: plan each round by enemy health, card damage and pips; skip traps and blades already up.
    public var smartCombat: Bool
    /// How the combat planner weighs speed against safety: "auto", "fast", "safe" or "boss".
    public var combatMode: String
    /// How he moves inside a zone: "jump" (one teleport), "hops" (short teleports that never
    /// overshoot) or "walk" (on foot along the zone's paths, one jump where walking cannot get there).
    public var travelMode: String
    /// Minutes he waits in the Team Up queue before he leaves it and goes in alone (the user,
    /// 2026-11-29: "make it so he waits in team up for like 7 minutes", since many dungeons and
    /// side quests are too hard solo). One of `teamUpWaits`.
    public var teamUpWaitMinutes: String

    /// The planner weighs kill time itself; the Balanced/Fast/Safe/Boss styles were taken out of
    /// the app (user, 2026-11-26), and a saved older choice falls back to "auto".
    public static let combatModes = ["auto"]
    public static let travelModes = ["jump", "hops", "walk"]
    public static let defaultTravelMode = "hops"
    public static let teamUpWaits = ["5", "7", "10", "15"]
    public static let defaultTeamUpWait = "7"
    /// Which defaults saved switches were written under. 2 (2026-11-28): "Learn school spells" and
    /// "Wear best gear" on by default (the user: "keep learn school spells, and wear best gear on by
    /// default"). Until then the window saved every switch whenever one changed, so an off saved
    /// before cannot be told from the old default: `upgradedSaved` turns the two on once, and from
    /// then on the user's own choice is kept.
    public static let defaultsVersion = 2

    /// Saved switches written under defaults `version`, as the current defaults read them.
    public func upgradedSaved(from version: Int) -> EngineFlags {
        guard version < 2 else { return self }
        var flags = self
        flags.spellTraining = true
        flags.autoEquip = true
        return flags
    }

    public init(questing: Bool = true, combat: Bool = true, dialogue: Bool = true, sideQuests: Bool = true,
                potions: Bool = true, healthGuard: Bool = true, restartFrozenGame: Bool = false,
                teamUpAfterLoss: Bool = false, teamUpAlways: Bool = true, stayInWorld: Bool = false, stayWorld: String = "",
                member: Bool = false, spellTraining: Bool = true, spellTrainingDryRun: Bool = false,
                autoEquip: Bool = true, autoEquipDryRun: Bool = false, smartCombat: Bool = true, combatMode: String = "auto",
                travelMode: String = EngineFlags.defaultTravelMode, teamUpWaitMinutes: String = EngineFlags.defaultTeamUpWait) {
        self.questing = questing; self.combat = combat; self.dialogue = dialogue; self.sideQuests = sideQuests
        self.potions = potions; self.healthGuard = healthGuard; self.restartFrozenGame = restartFrozenGame
        self.teamUpAfterLoss = teamUpAfterLoss; self.teamUpAlways = teamUpAlways
        self.stayInWorld = stayInWorld
        self.stayWorld = stayWorld
        self.member = member
        self.spellTraining = spellTraining; self.spellTrainingDryRun = spellTrainingDryRun
        self.autoEquip = autoEquip; self.autoEquipDryRun = autoEquipDryRun
        self.smartCombat = smartCombat
        self.combatMode = EngineFlags.combatModes.contains(combatMode) ? combatMode : "auto"
        self.travelMode = EngineFlags.travelModes.contains(travelMode) ? travelMode : EngineFlags.defaultTravelMode
        self.teamUpWaitMinutes = EngineFlags.teamUpWaits.contains(teamUpWaitMinutes) ? teamUpWaitMinutes : EngineFlags.defaultTeamUpWait
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        questing = try values.decodeIfPresent(Bool.self, forKey: .questing) ?? true
        combat = try values.decodeIfPresent(Bool.self, forKey: .combat) ?? true
        dialogue = try values.decodeIfPresent(Bool.self, forKey: .dialogue) ?? true
        sideQuests = try values.decodeIfPresent(Bool.self, forKey: .sideQuests) ?? true
        potions = try values.decodeIfPresent(Bool.self, forKey: .potions) ?? true
        healthGuard = try values.decodeIfPresent(Bool.self, forKey: .healthGuard) ?? true
        restartFrozenGame = try values.decodeIfPresent(Bool.self, forKey: .restartFrozenGame) ?? false
        teamUpAfterLoss = try values.decodeIfPresent(Bool.self, forKey: .teamUpAfterLoss) ?? false
        teamUpAlways = try values.decodeIfPresent(Bool.self, forKey: .teamUpAlways) ?? true
        stayInWorld = try values.decodeIfPresent(Bool.self, forKey: .stayInWorld) ?? false
        stayWorld = try values.decodeIfPresent(String.self, forKey: .stayWorld) ?? ""
        member = try values.decodeIfPresent(Bool.self, forKey: .member) ?? false
        spellTraining = try values.decodeIfPresent(Bool.self, forKey: .spellTraining) ?? true
        // The dry-run switches left the app (user, 2026-11-26: not needed in a final product).
        spellTrainingDryRun = try values.decodeIfPresent(Bool.self, forKey: .spellTrainingDryRun) ?? false
        autoEquip = try values.decodeIfPresent(Bool.self, forKey: .autoEquip) ?? true
        autoEquipDryRun = try values.decodeIfPresent(Bool.self, forKey: .autoEquipDryRun) ?? false
        smartCombat = try values.decodeIfPresent(Bool.self, forKey: .smartCombat) ?? true
        let mode = try values.decodeIfPresent(String.self, forKey: .combatMode) ?? "auto"
        combatMode = EngineFlags.combatModes.contains(mode) ? mode : "auto"
        let travel = try values.decodeIfPresent(String.self, forKey: .travelMode) ?? EngineFlags.defaultTravelMode
        travelMode = EngineFlags.travelModes.contains(travel) ? travel : EngineFlags.defaultTravelMode
        let wait = try values.decodeIfPresent(String.self, forKey: .teamUpWaitMinutes) ?? EngineFlags.defaultTeamUpWait
        teamUpWaitMinutes = EngineFlags.teamUpWaits.contains(wait) ? wait : EngineFlags.defaultTeamUpWait
    }

    /// The live switch is sent only with its feature: there is no dry run in the app any more.
    private var trainingArguments: [String] {
        guard spellTraining else { return [] }
        return spellTrainingDryRun ? ["--spell-training"] : ["--spell-training", "--spell-training-live"]
    }

    private var equipArguments: [String] {
        guard autoEquip else { return [] }
        return autoEquipDryRun ? ["--auto-equip"] : ["--auto-equip", "--auto-equip-live"]
    }

    /// Starting values for `Engine/engine.py`. The control file carries later changes.
    public var launchArguments: [String] {
        (questing ? ["--questing"] : []) + (combat ? ["--combat"] : []) + (dialogue ? ["--dialogue"] : [])
            + (sideQuests ? [] : ["--no-side-quests"]) + (potions ? [] : ["--no-potions"])
            + (healthGuard ? [] : ["--no-health-guard"]) + (restartFrozenGame ? ["--restart-frozen-game"] : [])
            + (teamUpAfterLoss ? ["--team-up-after-loss"] : []) + (teamUpAlways ? [] : ["--no-team-up-always"]) + (stayInWorld ? ["--stay-in-world"] : [])
            + (stayWorld.isEmpty ? [] : ["--stay-world", stayWorld]) + (member ? ["--member"] : [])
            + trainingArguments + equipArguments
            + (smartCombat ? [] : ["--no-smart-combat"]) + (combatMode == "auto" ? [] : ["--combat-mode", combatMode])
            + (travelMode == EngineFlags.defaultTravelMode ? [] : ["--travel-mode", travelMode])
            + (teamUpWaitMinutes == EngineFlags.defaultTeamUpWait ? [] : ["--team-up-wait-minutes", teamUpWaitMinutes])
    }
}

/// A world "Side quests in this world only" can point at, as the engine lists them in
/// `worlds.json`: the game's own world order and names (Root.wad OrderedWorlds.lang and
/// WorldNames.lang), first story arc only for now.
public struct WorldChoice: Codable, Equatable, Sendable, Identifiable {
    public var key: String
    public var name: String
    public var id: String { key }
    public init(key: String, name: String) { self.key = key; self.name = name }

    /// The worlds in a `worlds.json` file (`{"worlds": [{"key": ..., "name": ...}]}`), or [] when unreadable.
    public static func load(from url: URL) -> [WorldChoice] {
        struct File: Decodable { var worlds: [WorldChoice] }
        guard let data = try? Data(contentsOf: url) else { return [] }
        return (try? JSONDecoder().decode(File.self, from: data))?.worlds ?? []
    }
}

/// A line the engine wants shown as a macOS notification. `id` changes with every new one.
public struct EngineNotice: Codable, Equatable, Sendable {
    public var id: Double
    public var text: String
    public init(id: Double, text: String) { self.id = id; self.text = text }
}

/// A pause the engine has put on questing by itself (a side-quest hunt, a world trip, the
/// membership wall, the Spiral door). The user's switch stays as it is; the window says why
/// questing waits. Written by the engine's holds (stability plan, package 6).
public struct EngineHold: Codable, Equatable, Sendable {
    /// side_quest_hunt, world_trip, membership_wall, spiral_door, objective_changed, last_resort.
    public var name: String
    /// In words, for the window: "looking for a side quest".
    public var reason: String
    /// How long the hold has been on.
    public var seconds: Double?
    /// How long it may go without progress before it counts as stuck. Lasting holds have none.
    public var limit: Double?
    /// Where or what, when it helps: the wall's street.
    public var detail: String?

    public init(name: String, reason: String, seconds: Double? = nil, limit: Double? = nil, detail: String? = nil) {
        self.name = name; self.reason = reason; self.seconds = seconds; self.limit = limit; self.detail = detail
    }
}

/// What `Engine/engine.py` reports about twice a second.
public struct EngineStatus: Codable, Equatable, Sendable {
    public var phase: String
    public var stopReason: String?
    /// The stop reason as a code both sides share: requested, time_limit, objective_changed,
    /// membership_wall, spiral_door, login_failed, client_not_started, game_closed,
    /// game_closed_during_login, closed_too_often, loops_failing, engine_error, another_engine, other.
    public var stopCode: String?
    /// Written by the engine's heartbeat every couple of seconds, busy or not.
    public var updated: Double
    /// New at every engine start (the app hands it over in WIZARDMODE_RUN_ID).
    public var runId: String?
    /// The Mac process id of the engine's launcher. `pid` is a Wine process id and means nothing to the Mac.
    public var hostPid: Int32?
    /// How late the engine's event loop is, in seconds. High while a long step blocks it.
    public var loopLag: Double?
    /// The commit the engine was built from.
    public var build: String?
    /// Tasks of an earlier set of loops that would not stop.
    public var leftovers: Int?
    /// Pauses the engine has put on questing by itself, oldest first.
    public var holds: [EngineHold]?
    public var zone: String?
    public var objective: String?
    public var battle: Bool?
    public var health: Int?
    public var maxHealth: Int?
    public var mana: Int?
    public var level: Int?
    public var questing: Bool?
    public var combat: Bool?
    public var dialogue: Bool?
    public var sideQuests: Bool?
    public var potions: Bool?
    public var healthGuard: Bool?
    public var restartFrozenGame: Bool?
    public var teamUpAfterLoss: Bool?
    public var teamUpAlways: Bool?
    public var stayInWorld: Bool?
    public var stayWorld: String?
    public var member: Bool?
    /// Set while the wizard is waiting in a Team Up queue.
    public var teamUp: String?
    /// True while the health guard is holding questing.
    public var recovering: Bool?
    /// True when this engine was given a login and will restart the game by itself.
    public var autoLogin: Bool?
    /// Set while the engine has found the wizard stuck and is restarting its loops.
    public var stuck: String?
    public var notice: EngineNotice?
    public var spellTraining: Bool?
    public var spellTrainingDryRun: Bool?
    /// The last thing spell training did or found, for display.
    public var spellTrainingNote: String?
    public var autoEquip: Bool?
    public var autoEquipDryRun: Bool?
    /// The last thing auto equip did or found, for display.
    public var autoEquipNote: String?
    public var smartCombat: Bool?
    public var combatMode: String?
    public var travelMode: String?
    public var teamUpWaitMinutes: String?

    /// The toggles a running engine reports, over `base` for any it does not report.
    public func flags(over base: EngineFlags) -> EngineFlags {
        EngineFlags(questing: questing ?? base.questing, combat: combat ?? base.combat, dialogue: dialogue ?? base.dialogue,
                    sideQuests: sideQuests ?? base.sideQuests, potions: potions ?? base.potions,
                    healthGuard: healthGuard ?? base.healthGuard, restartFrozenGame: restartFrozenGame ?? base.restartFrozenGame,
                    teamUpAfterLoss: teamUpAfterLoss ?? base.teamUpAfterLoss, teamUpAlways: teamUpAlways ?? base.teamUpAlways, stayInWorld: stayInWorld ?? base.stayInWorld,
                    stayWorld: stayWorld ?? base.stayWorld, member: member ?? base.member,
                    spellTraining: spellTraining ?? base.spellTraining,
                    spellTrainingDryRun: spellTrainingDryRun ?? base.spellTrainingDryRun,
                    autoEquip: autoEquip ?? base.autoEquip, autoEquipDryRun: autoEquipDryRun ?? base.autoEquipDryRun,
                    smartCombat: smartCombat ?? base.smartCombat, combatMode: combatMode ?? base.combatMode,
                    travelMode: travelMode ?? base.travelMode,
                    teamUpWaitMinutes: teamUpWaitMinutes ?? base.teamUpWaitMinutes)
    }

    /// A status file left behind by an engine that has exited or died is not "running".
    public func isLive(now: Date = Date(), tolerance: TimeInterval = 6) -> Bool {
        phase != "stopped" && now.timeIntervalSince1970 - updated < tolerance
    }

    /// "Paused: looking for a side quest (40 s)", from the oldest hold. Nil when nothing holds questing.
    public var pauseText: String? {
        guard let holds, let first = holds.first else { return nil }
        var text = "Paused: " + first.reason
        if let detail = first.detail, !detail.isEmpty { text += ": " + detail }
        // A lasting hold (the membership wall, the Spiral door) has no limit; its age says nothing.
        if first.limit != nil, let seconds = first.seconds { text += " (\(Int(seconds)) s)" }
        if holds.count > 1 { text += " +\(holds.count - 1) more" }
        return text
    }

    /// "WizardCity/WC_Streets/WC_Unicorn" reads better as "Wizard City · Unicorn", and
    /// "Krokotopia/KT_Hub" as "Krokotopia · Hub" (ZoneName).
    public var displayZone: String? {
        guard let zone, !zone.isEmpty else { return nil }
        let parts = zone.split(separator: "/").map(String.init)
        guard let first = parts.first, let last = parts.last else { return nil }
        return parts.count == 1 ? ZoneName.words(first) : "\(ZoneName.words(first)) · \(ZoneName.words(last))"
    }

    /// The tracker text carries layout tags such as `<Yoffset;-8><image;...>`.
    public var displayObjective: String? {
        guard let objective else { return nil }
        var text = "", depth = 0
        for character in objective {
            if character == "<" { depth += 1 } else if character == ">" { depth = max(0, depth - 1) } else if depth == 0 { text.append(character) }
        }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
}

/// Where the engine files are: inside the app bundle, or in a source checkout during development.
public struct EngineLayout: Equatable, Sendable {
    public let runner: URL
    public let script: URL
    public let runtime: URL
    public let source: URL

    public init(runner: URL, script: URL, runtime: URL, source: URL) {
        self.runner = runner; self.script = script; self.runtime = runtime; self.source = source
    }

    /// `Resources/DeimosEngine` as assembled by `scripts/build-app.sh`.
    public static func bundled(_ root: URL) -> EngineLayout {
        EngineLayout(runner: root.appendingPathComponent("Tools/DeimosRuntime/run-engine.sh"),
                     script: root.appendingPathComponent("Engine/engine.py"),
                     runtime: root.appendingPathComponent("runtime"),
                     source: root.appendingPathComponent("src"))
    }

    /// A repository checkout after `Tools/DeimosRuntime/build.py`.
    public static func checkout(_ root: URL) -> EngineLayout {
        EngineLayout(runner: root.appendingPathComponent("Tools/DeimosRuntime/run-engine.sh"),
                     script: root.appendingPathComponent("Engine/engine.py"),
                     runtime: root.appendingPathComponent(".build/deimos-runtime"),
                     source: root.appendingPathComponent(".build/deimos-src"))
    }

    public var isComplete: Bool {
        let files = FileManager.default
        return files.fileExists(atPath: runner.path) && files.fileExists(atPath: script.path)
            && files.fileExists(atPath: runtime.appendingPathComponent("pyrun.exe").path)
            && files.fileExists(atPath: source.appendingPathComponent("libs/wizwalker/wizwalker/__init__.py").path)
    }

    public static func candidates(resources: URL?, executable: URL?, environment: [String: String]) -> [EngineLayout] {
        var found: [EngineLayout] = []
        if let override = environment["WIZARDMODE_ENGINE_ROOT"], !override.isEmpty {
            found.append(.checkout(URL(fileURLWithPath: override)))
        }
        if let resources { found.append(.bundled(resources.appendingPathComponent("DeimosEngine"))) }
        // `swift run` puts the binary in <checkout>/.build/<triple>/<config>/.
        var directory = executable?.resolvingSymlinksInPath().deletingLastPathComponent()
        for _ in 0..<6 {
            guard let current = directory, current.path != "/" else { break }
            found.append(.checkout(current))
            directory = current.deletingLastPathComponent()
        }
        return found
    }

    /// A one-line file naming a source checkout. With it, engine changes in the checkout apply
    /// without rebuilding the app, and a rebuild is what makes macOS forget the saved login.
    public static var pinnedRootFile: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("WizardModeMac/engine-root")
    }

    public static func locate(resources: URL? = Bundle.main.resourceURL,
                              executable: URL? = Bundle.main.executableURL,
                              environment: [String: String] = ProcessInfo.processInfo.environment,
                              pinnedRootFile: URL? = EngineLayout.pinnedRootFile) -> EngineLayout? {
        var environment = environment
        // Only a development build (one inside a checkout's .build folder) follows the pinned
        // checkout. An installed copy (in Applications) always runs the engine it was built
        // with, so it keeps working when the checkout changes or is gone (user, 2026-11-26).
        let developmentBuild = executable?.path.contains("/.build/") ?? false
        if developmentBuild, (environment["WIZARDMODE_ENGINE_ROOT"] ?? "").isEmpty, let pinnedRootFile,
           let pinned = try? String(contentsOf: pinnedRootFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
           !pinned.isEmpty {
            environment["WIZARDMODE_ENGINE_ROOT"] = pinned
        }
        return candidates(resources: resources, executable: executable, environment: environment).first(where: \.isComplete)
    }
}

public enum EngineError: LocalizedError, Equatable {
    case notInstalled
    case gameMissing
    case alreadyRunning

    public var errorDescription: String? {
        switch self {
        case .notInstalled: return "The engine files are missing. Rebuild the app with scripts/build-app.sh."
        case .gameMissing: return "The official Wizard101 app was not found in Applications. Set WIZARD101_APP if it is somewhere else."
        case .alreadyRunning: return "The engine is already running."
        }
    }
}

/// Starts, steers and stops `Engine/engine.py`, which runs the pinned Deimos code inside the
/// official game's own runtime. All communication is three small files in `runDirectory`.
public final class DeimosEngine: @unchecked Sendable {
    public let layout: EngineLayout
    public let runDirectory: URL
    public let gameApp: URL
    private let lock = NSLock()
    private var process: Process?
    private var startedRunId: String?

    public static var defaultRunDirectory: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("WizardModeMac/run", isDirectory: true)
    }

    public init(layout: EngineLayout, runDirectory: URL = DeimosEngine.defaultRunDirectory,
                gameApp: URL = DeimosEngine.defaultGameApp()) {
        self.layout = layout; self.runDirectory = runDirectory; self.gameApp = gameApp
    }

    /// The official game: WIZARD101_APP if set, else the first Applications folder that holds it
    /// (/Applications, then ~/Applications). The engine's scripts are given the same one (`environment`).
    public static func defaultGameApp(environment: [String: String] = ProcessInfo.processInfo.environment,
                                      applications: [URL] = [URL(fileURLWithPath: "/Applications"),
                                                             FileManager.default.homeDirectoryForCurrentUser
                                                                .appendingPathComponent("Applications")]) -> URL {
        if let override = environment["WIZARD101_APP"], !override.isEmpty {
            return URL(fileURLWithPath: override)
        }
        let places = applications.map { $0.appendingPathComponent("Wizard101.app") }
        return places.first { FileManager.default.fileExists(atPath: $0.path) }
            ?? places.first ?? URL(fileURLWithPath: "/Applications/Wizard101.app")
    }

    /// The official game's own Wine, which the engine runs on and starts the game with.
    public static func gameInstalled(at gameApp: URL) -> Bool {
        FileManager.default.isExecutableFile(atPath: gameApp.appendingPathComponent("Contents/SharedSupport/wizard101/Wizard101/wine").path)
    }

    public var controlFile: URL { runDirectory.appendingPathComponent("control.json") }
    /// The worlds the engine offers for "Side quests in this world only" (written at each start).
    public var worldListFile: URL { runDirectory.appendingPathComponent("worlds.json") }
    public var statusFile: URL { runDirectory.appendingPathComponent("status.json") }
    public var stopFile: URL { runDirectory.appendingPathComponent("stop") }
    public var eventsFile: URL { runDirectory.appendingPathComponent("events.jsonl") }
    public var logFile: URL { runDirectory.appendingPathComponent("engine.log") }
    /// Written by `ScreenWatchdog`, read by the engine.
    public var screenReportFile: URL { runDirectory.appendingPathComponent("watchdog.json") }

    /// `withLogin` only says that a login will arrive on stdin. The login itself is never an argument.
    public func arguments(flags: EngineFlags, withLogin: Bool = false) -> [String] {
        [layout.runner.path, layout.script.path,
         "--events", eventsFile.path, "--stop", stopFile.path,
         "--control", controlFile.path, "--status", statusFile.path,
         "--screen-report", screenReportFile.path,
         "--max-minutes", "0"] + flags.launchArguments + (withLogin ? ["--credentials-stdin"] : [])
    }

    public func environment(base: [String: String] = ProcessInfo.processInfo.environment, withLogin: Bool = false,
                            runId: String? = nil) -> [String: String] {
        var environment = base
        // The engine writes it back in its status, so the app can tell this run from an earlier one.
        if let runId { environment["WIZARDMODE_RUN_ID"] = runId } else { environment.removeValue(forKey: "WIZARDMODE_RUN_ID") }
        environment["DEIMOS_RUNTIME"] = layout.runtime.path
        environment["DEIMOS_SRC"] = layout.source.path
        environment["WIZARD101_APP"] = gameApp.path
        if withLogin { environment["DEIMOS_STDIN"] = "pass" } else { environment.removeValue(forKey: "DEIMOS_STDIN") }
        return environment
    }

    /// True while a process we started is alive, or another instance's engine is still reporting.
    public var isRunning: Bool {
        return ownProcessRunning == true || status()?.isLive() == true
    }

    /// The run this object started last, and whether its process is still alive. Nil when this
    /// object has started nothing (the window follows an engine started earlier or elsewhere).
    public var ownRun: (runId: String, alive: Bool)? {
        lock.lock(); defer { lock.unlock() }
        guard let startedRunId, let process else { return nil }
        return (startedRunId, process.isRunning)
    }

    private var ownProcessRunning: Bool? { ownRun?.alive }

    /// Whether a Mac process with this id exists. A process owned by another user counts.
    public static func processExists(_ pid: Int32) -> Bool {
        guard pid > 0 else { return false }
        return kill(pid, 0) == 0 || errno == EPERM
    }

    public func status() -> EngineStatus? {
        guard let data = try? Data(contentsOf: statusFile) else { return nil }
        return try? JSONDecoder().decode(EngineStatus.self, from: data)
    }

    public func setFlags(_ flags: EngineFlags) throws {
        try FileManager.default.createDirectory(at: runDirectory, withIntermediateDirectories: true)
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        try encoder.encode(flags).write(to: controlFile, options: .atomic)
    }

    /// With a login the engine starts the game itself, logs in, presses Play, and recovers after a crash.
    @discardableResult
    public func start(flags: EngineFlags, login: GameLogin? = nil, runId: String = UUID().uuidString.lowercased()) throws -> String {
        guard layout.isComplete else { throw EngineError.notInstalled }
        guard Self.gameInstalled(at: gameApp) else { throw EngineError.gameMissing }
        guard !isRunning else { throw EngineError.alreadyRunning }
        let files = FileManager.default
        try files.createDirectory(at: runDirectory, withIntermediateDirectories: true)
        try? files.removeItem(at: stopFile)
        try? files.removeItem(at: statusFile)
        try setFlags(flags)
        files.createFile(atPath: logFile.path, contents: nil)
        let launch = Process()
        launch.executableURL = URL(fileURLWithPath: "/bin/sh")
        launch.arguments = arguments(flags: flags, withLogin: login != nil)
        launch.environment = environment(withLogin: login != nil, runId: runId)
        let input = login == nil ? nil : Pipe()
        launch.standardInput = input ?? FileHandle.nullDevice
        let log = try FileHandle(forWritingTo: logFile)
        launch.standardOutput = log; launch.standardError = log
        launch.terminationHandler = { _ in try? log.close() }
        try launch.run()
        if let input, let login {
            // One line through a pipe, then end of file. Nothing is written to disk.
            try? input.fileHandleForWriting.write(contentsOf: login.engineLine)
            try? input.fileHandleForWriting.close()
        }
        lock.lock(); process = launch; startedRunId = runId; lock.unlock()
        return runId
    }

    /// Asks the engine to finish its duel or dialogue, restore every hook and exit.
    /// It is never killed: a killed engine would leave its hooks in the game client.
    public func requestStop() {
        try? FileManager.default.createDirectory(at: runDirectory, withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: stopFile.path, contents: nil)
    }
}
