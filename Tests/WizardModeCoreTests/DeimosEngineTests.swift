import XCTest
@testable import WizardModeCore

final class DeimosEngineTests: XCTestCase {
    private func temporaryDirectory() throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("engine tests " + UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: url) }
        return url
    }

    private func install(_ layout: EngineLayout) throws {
        let files = FileManager.default
        for file in [layout.runner, layout.script, layout.runtime.appendingPathComponent("pyrun.exe"),
                     layout.source.appendingPathComponent("libs/wizwalker/wizwalker/__init__.py")] {
            try files.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            files.createFile(atPath: file.path, contents: Data())
        }
    }

    func testLaunchArgumentsCarryTheStartingToggles() {
        let start = ["--questing", "--combat", "--dialogue"]
        let learnAndWear = ["--spell-training", "--spell-training-live", "--auto-equip", "--auto-equip-live"]   // on by default
        XCTAssertEqual(EngineFlags().launchArguments, start + learnAndWear)
        XCTAssertEqual(EngineFlags(spellTraining: false, autoEquip: false).launchArguments, start)
        XCTAssertEqual(EngineFlags(questing: false, combat: true, dialogue: false, sideQuests: false, potions: false, healthGuard: false,
                                   spellTraining: false, autoEquip: false).launchArguments,
                       ["--combat", "--no-side-quests", "--no-potions", "--no-health-guard"])
        XCTAssertEqual(EngineFlags(restartFrozenGame: true, spellTraining: false, autoEquip: false).launchArguments.last, "--restart-frozen-game")
        XCTAssertEqual(EngineFlags(teamUpAfterLoss: true).launchArguments, start + ["--team-up-after-loss"] + learnAndWear)
        XCTAssertEqual(EngineFlags(teamUpAlways: false).launchArguments, start + ["--no-team-up-always"] + learnAndWear)
        XCTAssertTrue(EngineFlags().teamUpAlways, "Always use Team Up first is on by default")
        XCTAssertEqual(EngineFlags(spellTraining: true, autoEquip: false).launchArguments, start + ["--spell-training", "--spell-training-live"],
                       "no dry run: the app has no dry-run switch")
        XCTAssertEqual(EngineFlags(spellTraining: true, spellTrainingDryRun: false, autoEquip: false).launchArguments,
                       start + ["--spell-training", "--spell-training-live"])
        XCTAssertEqual(EngineFlags(spellTraining: false, autoEquip: true).launchArguments, start + ["--auto-equip", "--auto-equip-live"],
                       "no dry run: the app has no dry-run switch")
        XCTAssertEqual(EngineFlags(spellTraining: false, autoEquip: true, autoEquipDryRun: false).launchArguments,
                       start + ["--auto-equip", "--auto-equip-live"])
        XCTAssertEqual(EngineFlags(smartCombat: false).launchArguments, start + learnAndWear + ["--no-smart-combat"])
        XCTAssertEqual(EngineFlags(combatMode: "boss").combatMode, "auto", "the combat styles were taken out; an old saved one falls back")
        XCTAssertEqual(EngineFlags(combatMode: "nonsense").combatMode, "auto")
        XCTAssertEqual(EngineFlags(travelMode: "walk").launchArguments, start + learnAndWear + ["--travel-mode", "walk"])
        XCTAssertEqual(EngineFlags(travelMode: EngineFlags.defaultTravelMode).launchArguments, start + learnAndWear,
                       "the engine starts with the same default")
        XCTAssertEqual(EngineFlags(travelMode: "fly").travelMode, EngineFlags.defaultTravelMode)
        XCTAssertEqual(EngineFlags(teamUpWaitMinutes: "10").launchArguments, start + learnAndWear + ["--team-up-wait-minutes", "10"])
        XCTAssertEqual(EngineFlags(teamUpWaitMinutes: "7").launchArguments, start + learnAndWear, "the default is the engine's own")
        XCTAssertEqual(EngineFlags(teamUpWaitMinutes: "99").teamUpWaitMinutes, EngineFlags.defaultTeamUpWait)
        XCTAssertEqual(EngineFlags(stayInWorld: true, stayWorld: "Krokotopia").launchArguments,
                       start + ["--stay-in-world", "--stay-world", "Krokotopia"] + learnAndWear)
        XCTAssertEqual(EngineFlags(stayInWorld: true).launchArguments, start + ["--stay-in-world"] + learnAndWear,
                       "the world he is in needs no argument")
    }

    func testAutoEquipIsOnAndLiveByDefault() throws {
        XCTAssertTrue(EngineFlags().autoEquip, "the user, 2026-11-28: wear best gear on by default")
        XCTAssertFalse(EngineFlags().autoEquipDryRun)
        let older = try JSONDecoder().decode(EngineFlags.self, from: Data(#"{"questing": true, "healthGuard": false}"#.utf8))
        XCTAssertEqual(older, EngineFlags(healthGuard: false), "settings saved before auto equip existed still load, with it on")
        XCTAssertTrue(older.autoEquip)
        let text = #"{"phase": "running", "updated": 1795400000.5, "questing": true, "combat": false, "autoEquip": true, "autoEquipDryRun": true, "autoEquipNote": "Dry run: would equip Hat: Helm of Nightmares"}"#
        let status = try JSONDecoder().decode(EngineStatus.self, from: Data(text.utf8))
        XCTAssertEqual(status.autoEquipNote, "Dry run: would equip Hat: Helm of Nightmares")
        XCTAssertEqual(status.flags(over: EngineFlags(potions: false)),
                       EngineFlags(questing: true, combat: false, potions: false, autoEquip: true, autoEquipDryRun: true))
    }

    func testTeamUpAlwaysIsOnByDefaultAndRoundTrips() throws {
        let older = try JSONDecoder().decode(EngineFlags.self, from: Data(#"{"questing": true, "teamUpAfterLoss": true}"#.utf8))
        XCTAssertEqual(older, EngineFlags(teamUpAfterLoss: true), "settings saved before the option existed load with it on")
        XCTAssertTrue(older.teamUpAlways)
        let text = #"{"phase": "running", "updated": 1795400000.5, "questing": true, "teamUpAfterLoss": false, "teamUpAlways": false}"#
        let status = try JSONDecoder().decode(EngineStatus.self, from: Data(text.utf8))
        XCTAssertEqual(status.flags(over: EngineFlags()), EngineFlags(teamUpAlways: false))
        let saved = try JSONDecoder().decode(EngineFlags.self, from: JSONEncoder().encode(EngineFlags(teamUpAlways: false)))
        XCTAssertFalse(saved.teamUpAlways, "turning it off is remembered")
    }

    func testSpellTrainingIsOnAndLiveByDefault() throws {
        XCTAssertTrue(EngineFlags().spellTraining, "the user, 2026-11-28: learn school spells on by default")
        XCTAssertFalse(EngineFlags().spellTrainingDryRun)
        let older = try JSONDecoder().decode(EngineFlags.self, from: Data(#"{"questing": true, "healthGuard": false}"#.utf8))
        XCTAssertEqual(older, EngineFlags(healthGuard: false), "settings saved before spell training existed still load, with it on")
        XCTAssertTrue(older.spellTraining)
        let text = #"{"phase": "running", "updated": 1795400000.5, "questing": true, "combat": false, "spellTraining": true, "spellTrainingDryRun": true, "spellTrainingNote": "Dry run: would learn Ghoul from Malorn Ashthorn (free)"}"#
        let status = try JSONDecoder().decode(EngineStatus.self, from: Data(text.utf8))
        XCTAssertEqual(status.spellTrainingNote, "Dry run: would learn Ghoul from Malorn Ashthorn (free)")
        XCTAssertEqual(status.flags(over: EngineFlags(potions: false)),
                       EngineFlags(questing: true, combat: false, potions: false, spellTraining: true, spellTrainingDryRun: true))
    }

    func testSwitchesSavedUnderTheOldDefaultsTurnBothOnOnce() throws {
        let saved = try JSONDecoder().decode(EngineFlags.self, from: JSONEncoder().encode(
            EngineFlags(potions: false, spellTraining: false, autoEquip: false)))
        let upgraded = saved.upgradedSaved(from: 0)
        XCTAssertEqual(upgraded, EngineFlags(potions: false), "both on, everything else as saved")
        XCTAssertEqual(saved.upgradedSaved(from: EngineFlags.defaultsVersion), saved,
                       "saved under the current defaults: an off is the user's own choice and stays")
        XCTAssertEqual(EngineFlags.defaultsVersion, 2)
    }

    func testControlFileUsesTheKeysTheEngineReads() throws {
        let root = try temporaryDirectory()
        let engine = DeimosEngine(layout: .checkout(root), runDirectory: root.appendingPathComponent("run"))
        try engine.setFlags(EngineFlags(questing: true, combat: false, dialogue: true, sideQuests: false))
        let object = try JSONSerialization.jsonObject(with: Data(contentsOf: engine.controlFile)) as? [String: Any]
        XCTAssertEqual(object?.filter { !["combatMode", "travelMode", "stayWorld", "teamUpWaitMinutes"].contains($0.key) } as? [String: Bool],
                       ["questing": true, "combat": false, "dialogue": true, "sideQuests": false, "potions": true, "healthGuard": true,
                        "restartFrozenGame": false, "teamUpAfterLoss": false, "teamUpAlways": true, "stayInWorld": false, "member": false, "spellTraining": true, "spellTrainingDryRun": false,
                        "autoEquip": true, "autoEquipDryRun": false, "smartCombat": true])
        XCTAssertEqual(object?["combatMode"] as? String, "auto")
        XCTAssertEqual(object?["travelMode"] as? String, EngineFlags.defaultTravelMode)
        XCTAssertEqual(object?["teamUpWaitMinutes"] as? String, "7", "the engine reads teamUpWaitMinutes; 7 unless the user picks another")
        XCTAssertEqual(object?["stayWorld"] as? String, "", "the engine reads stayWorld; empty is the world he is in")
        let older = try JSONDecoder().decode(EngineFlags.self, from: Data(#"{"questing": false, "combat": true, "dialogue": true, "sideQuests": true}"#.utf8))
        XCTAssertEqual(older, EngineFlags(questing: false), "settings saved before the potion toggle existed still load")
    }

    func testWorldListWrittenByTheEngine() throws {
        let root = try temporaryDirectory()
        let file = root.appendingPathComponent("worlds.json")
        try Data(#"{"worlds": [{"key": "WizardCity", "name": "Wizard City"}, {"key": "DragonSpire", "name": "Dragonspyre"}]}"#.utf8).write(to: file)
        XCTAssertEqual(WorldChoice.load(from: file), [WorldChoice(key: "WizardCity", name: "Wizard City"),
                                                      WorldChoice(key: "DragonSpire", name: "Dragonspyre")])
        XCTAssertEqual(WorldChoice.load(from: root.appendingPathComponent("missing.json")), [])
        let status = try JSONDecoder().decode(EngineStatus.self, from: Data(#"{"phase": "running", "updated": 1, "stayInWorld": true, "stayWorld": "Krokotopia"}"#.utf8))
        XCTAssertEqual(status.flags(over: EngineFlags()).stayWorld, "Krokotopia")
    }

    func testStatusWrittenByTheEngineDecodes() throws {
        let text = #"{"phase": "running", "stopReason": null, "updated": 1795400000.5, "pid": 812, "questing": true, "combat": true, "dialogue": true, "sideQuests": true, "zone": "WizardCity/WC_Streets/Interiors/WC_Unicorn_HedgeMaze", "objective": "Open Bone Cage in Unicorn Way <Yoffset;-8><image;GUI/QuestButtons/Art_HD_WC_BoneCage.dds;32;32;FFFFFFFF>", "battle": false, "health": 386, "maxHealth": 503, "mana": 19, "level": 3}"#
        let status = try JSONDecoder().decode(EngineStatus.self, from: Data(text.utf8))
        XCTAssertEqual(status.displayZone, "Wizard City · Unicorn Hedge Maze")
        XCTAssertEqual(status.displayObjective, "Open Bone Cage in Unicorn Way")
        XCTAssertEqual(status.health, 386)
        XCTAssertTrue(status.isLive(now: Date(timeIntervalSince1970: 1795400003)))
        XCTAssertFalse(status.isLive(now: Date(timeIntervalSince1970: 1795400030)), "a stale file is not a running engine")
    }

    func testStatusBeforeAttachHasNoGameFields() throws {
        let status = try JSONDecoder().decode(EngineStatus.self, from: Data(#"{"phase": "waiting for the game", "stopReason": null, "updated": 10, "questing": true, "combat": true, "dialogue": true, "sideQuests": true}"#.utf8))
        XCTAssertNil(status.displayZone); XCTAssertNil(status.displayObjective)
        var stopped = status; stopped.phase = "stopped"
        XCTAssertFalse(stopped.isLive(now: Date(timeIntervalSince1970: 10)))
    }

    func testLocatePrefersOverrideThenBundleThenCheckout() throws {
        let root = try temporaryDirectory()
        let checkout = root.appendingPathComponent("checkout"), resources = root.appendingPathComponent("App.app/Contents/Resources")
        let executable = checkout.appendingPathComponent(".build/arm64-apple-macosx/debug/WizardModeMac")
        XCTAssertNil(EngineLayout.locate(resources: resources, executable: executable, environment: [:], pinnedRootFile: nil))
        try install(.checkout(checkout))
        XCTAssertEqual(EngineLayout.locate(resources: resources, executable: executable, environment: [:], pinnedRootFile: nil), .checkout(checkout))
        try install(.bundled(resources.appendingPathComponent("DeimosEngine")))
        XCTAssertEqual(EngineLayout.locate(resources: resources, executable: executable, environment: [:], pinnedRootFile: nil),
                       .bundled(resources.appendingPathComponent("DeimosEngine")))
        let other = root.appendingPathComponent("other"); try install(.checkout(other))
        XCTAssertEqual(EngineLayout.locate(resources: resources, executable: executable, environment: ["WIZARDMODE_ENGINE_ROOT": other.path]),
                       .checkout(other))
        let pin = root.appendingPathComponent("engine-root"); try (other.path + "\n").write(to: pin, atomically: true, encoding: .utf8)
        XCTAssertEqual(EngineLayout.locate(resources: resources, executable: executable, environment: [:], pinnedRootFile: pin), .checkout(other))
        // An installed app ignores the pinned checkout and runs its own bundled engine.
        let installed = URL(fileURLWithPath: "/Applications/WizardModeMac.app/Contents/MacOS/WizardModeMac")
        XCTAssertEqual(EngineLayout.locate(resources: resources, executable: installed, environment: [:], pinnedRootFile: pin),
                       .bundled(resources.appendingPathComponent("DeimosEngine")))
    }

    func testProcessArgumentsAndEnvironment() throws {
        let root = try temporaryDirectory()
        let layout = EngineLayout.bundled(root.appendingPathComponent("DeimosEngine"))
        let engine = DeimosEngine(layout: layout, runDirectory: root.appendingPathComponent("run"),
                                  gameApp: URL(fileURLWithPath: "/Applications/Wizard101.app"))
        let arguments = engine.arguments(flags: EngineFlags(questing: true, combat: true, dialogue: false, sideQuests: true))
        XCTAssertEqual(Array(arguments.prefix(2)), [layout.runner.path, layout.script.path])
        // Learning school spells and wearing the best gear are on by default, and live.
        XCTAssertEqual(arguments.suffix(8), ["--max-minutes", "0", "--questing", "--combat",
                                             "--spell-training", "--spell-training-live", "--auto-equip", "--auto-equip-live"])
        for (flag, file) in [("--events", engine.eventsFile), ("--stop", engine.stopFile), ("--control", engine.controlFile), ("--status", engine.statusFile), ("--screen-report", engine.screenReportFile)] {
            let index = try XCTUnwrap(arguments.firstIndex(of: flag))
            XCTAssertEqual(arguments[index + 1], file.path)
        }
        let environment = engine.environment(base: ["PATH": "/usr/bin"])
        XCTAssertEqual(environment["DEIMOS_RUNTIME"], layout.runtime.path)
        XCTAssertEqual(environment["DEIMOS_SRC"], layout.source.path)
        XCTAssertEqual(environment["WIZARD101_APP"], "/Applications/Wizard101.app")
        XCTAssertEqual(environment["PATH"], "/usr/bin")
    }

    func testGameAppIsSetByEnvironmentOrFoundInEitherApplicationsFolder() throws {
        let root = try temporaryDirectory()
        let system = root.appendingPathComponent("Applications"), mine = root.appendingPathComponent("home/Applications")
        XCTAssertEqual(DeimosEngine.defaultGameApp(environment: [:], applications: [system, mine]).path,
                       system.appendingPathComponent("Wizard101.app").path, "not installed anywhere: the usual place")
        try FileManager.default.createDirectory(at: mine.appendingPathComponent("Wizard101.app"), withIntermediateDirectories: true)
        XCTAssertEqual(DeimosEngine.defaultGameApp(environment: [:], applications: [system, mine]).path,
                       mine.appendingPathComponent("Wizard101.app").path)
        XCTAssertEqual(DeimosEngine.defaultGameApp(environment: ["WIZARD101_APP": "/Games/Wizard101.app"], applications: [system, mine]).path,
                       "/Games/Wizard101.app")
    }

    func testLoginTravelsOnlyThroughStdin() throws {
        let root = try temporaryDirectory()
        let engine = DeimosEngine(layout: .checkout(root), runDirectory: root.appendingPathComponent("run"))
        let secret = "pa\"ss\\word é"
        let login = GameLogin(username: "someone", password: secret)
        let arguments = engine.arguments(flags: EngineFlags(), withLogin: true)
        XCTAssertEqual(arguments.last, "--credentials-stdin")
        XCTAssertFalse(arguments.contains { $0.contains("someone") || $0.contains("word") })
        XCTAssertEqual(engine.environment(base: [:], withLogin: true)["DEIMOS_STDIN"], "pass")
        XCTAssertNil(engine.environment(base: ["DEIMOS_STDIN": "pass"], withLogin: false)["DEIMOS_STDIN"])
        XCTAssertFalse(engine.environment(base: [:], withLogin: true).values.contains { $0.contains("word") })
        XCTAssertEqual(login.engineLine.last, 0x0A)
        XCTAssertEqual(login.engineLine.filter { $0 == 0x0A }.count, 1, "exactly one line")
        let decoded = try JSONSerialization.jsonObject(with: login.engineLine) as? [String: String]
        XCTAssertEqual(decoded, ["username": "someone", "password": secret])
    }

    func testKeychainRoundTripInAScratchService() throws {
        let keychain = LoginKeychain(service: "io.github.NcollegeB.WizardModeMac.tests." + UUID().uuidString, readsThroughSecurityTool: false)
        defer { keychain.delete() }
        XCTAssertNil(keychain.savedUsername()); XCTAssertNil(keychain.load())
        do { try keychain.save(GameLogin(username: "first", password: "one")) }
        catch { throw XCTSkip("Keychain is not available in this environment: \(error)") }
        try keychain.save(GameLogin(username: "second", password: "two"))
        XCTAssertEqual(keychain.savedUsername(), "second")
        XCTAssertEqual(keychain.load(), GameLogin(username: "second", password: "two"))
        keychain.delete()
        XCTAssertNil(keychain.load())
    }

    func testPasswordReadThroughTheSecurityTool() throws {
        // A stand-in for /usr/bin/security that answers only the exact question the app asks.
        let root = try temporaryDirectory()
        let tool = root.appendingPathComponent("security")
        try Data("""
        #!/bin/sh
        [ "$1 $2 $3 $4 $5 $6" = "find-generic-password -s the.service -a someone -w" ] || exit 44
        printf 'p@ss word\\n'
        """.utf8).write(to: tool)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool.path)
        XCTAssertEqual(LoginKeychain.passwordThroughSecurityTool(service: "the.service", account: "someone", tool: tool.path), "p@ss word")
        XCTAssertNil(LoginKeychain.passwordThroughSecurityTool(service: "other", account: "someone", tool: tool.path))
        XCTAssertNil(LoginKeychain.passwordThroughSecurityTool(service: "the.service", account: "someone", tool: root.appendingPathComponent("missing").path))
        XCTAssertEqual(LoginKeychain.passwordLine(Data("two\n\n".utf8)), "two\n", "only the tool's own newline is taken off")
    }

    func testStartRefusesWithoutEngineFilesAndStopOnlyWritesAFile() throws {
        let root = try temporaryDirectory()
        let engine = DeimosEngine(layout: .checkout(root), runDirectory: root.appendingPathComponent("run"))
        XCTAssertThrowsError(try engine.start(flags: EngineFlags())) { XCTAssertEqual($0 as? EngineError, .notInstalled) }
        XCTAssertFalse(engine.isRunning)
        engine.requestStop()
        XCTAssertTrue(FileManager.default.fileExists(atPath: engine.stopFile.path))
    }
}
