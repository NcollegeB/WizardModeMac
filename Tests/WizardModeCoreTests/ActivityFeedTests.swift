import XCTest
@testable import WizardModeCore

final class ActivityFeedTests: XCTestCase {
    private var directory: URL!

    override func setUpWithError() throws {
        directory = FileManager.default.temporaryDirectory.appendingPathComponent("activity-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: directory)
    }

    private func append(_ text: String, to name: String) throws {
        let url = directory.appendingPathComponent(name)
        if !FileManager.default.fileExists(atPath: url.path) { FileManager.default.createFile(atPath: url.path, contents: nil) }
        let handle = try FileHandle(forWritingTo: url)
        try handle.seekToEnd()
        try handle.write(contentsOf: Data(text.utf8))
        try handle.close()
    }

    private func utc(_ text: String) -> Date { ISO8601DateFormatter().date(from: text)! }

    func testParsesFlightRecorderLines() throws {
        let parsed = try XCTUnwrap(ActivityText.parseAction(
            "19:37:11.831 teleport zone=WizardCity/WC_Hub start=(-584,472,-28) to=(1391,-3650,-30) distance=4571"))
        XCTAssertEqual(parsed.seconds, 19 * 3600 + 37 * 60 + 11.831, accuracy: 0.0001)
        XCTAssertEqual(parsed.kind, "teleport")
        XCTAssertEqual(parsed.fields.map(\.0), ["zone", "start", "to", "distance"])
        let line = ActivityText.describeAction(kind: parsed.kind, fields: parsed.fields)
        XCTAssertEqual(line.category, .movement)
        XCTAssertEqual(line.title, "Teleport to (1391, -3650, -30)")
        XCTAssertEqual(line.detail, "Hub · 4571 units · from (-584, 472, -28)")
        XCTAssertNil(ActivityText.parseAction("not a line"))
        XCTAssertNil(ActivityText.parseAction("25:00:00.000 key key=S"))
    }

    func testDescribesKeysClicksAndTrouble() {
        let key = ActivityText.describeAction(kind: "key", fields: [("key", "X"), ("seconds", "0.1")])
        XCTAssertEqual(key.category, .input)
        XCTAssertEqual(key.title, "Key X (interact)")
        XCTAssertEqual(key.detail, "held 0.1 s")
        XCTAssertNotNil(key.foldKey)
        let refused = ActivityText.describeAction(kind: "teleport_refused", fields: [("hold_seconds", "8.0")])
        XCTAssertEqual(refused.category, .problem)
        XCTAssertEqual(refused.detail, "Holding teleports for 8 s")
        let failed = ActivityText.describeAction(kind: "code_write", fields: [("address", "0x1"), ("size", "5"), ("ok", "False")])
        XCTAssertEqual(failed.category, .problem)
        // Kinds added to the engine later still get a readable line.
        let unknown = ActivityText.describeAction(kind: "spell_training_visit", fields: [("trainer", "Malorn Ashthorn")])
        XCTAssertEqual(unknown.title, "Spell training visit")
        XCTAssertEqual(unknown.category, .quest)
    }

    func testGarbageCoordinatesDoNotCrash() throws {
        // 2026-11-25: a quest position read mid-load put -1.2e38 into the action log, and the
        // app trapped converting it to Int as soon as it opened.
        XCTAssertEqual(ActivityText.point("(-121434092329827946050451296851337412608,-121434092329827946050451296851337412608,5)"), "(?, ?, 5)")
        XCTAssertEqual(ActivityText.number("171733740307309301878171218014810144768"), "1.71734e+38")
        XCTAssertEqual(ActivityText.number("8.0"), "8")
        let line = "23:22:24.335 teleport_too_far distance=171733740307309301878171218014810144768 to=(-121434092329827946050451296851337412608,-121434092329827946050451296851337412608,-121434092329827946050451296851337412608)"
        let parsed = try XCTUnwrap(ActivityText.parseAction(line))
        _ = ActivityText.describeAction(kind: parsed.kind, fields: parsed.fields)
    }

    func testEventsDescribeCombatAndQuestSteps() throws {
        var memory = ActivityText.Memory()
        let plan = try XCTUnwrap(ActivityText.parseEvent(#"{"action": "attack", "card": "Dark Sprite", "target": "Haunted Minion", "pips": 1, "health": 702, "reason": "best plan, looking 3 rounds ahead", "kind": "combat_plan", "t": "2026-11-24T19:38:57.665Z"}"#))
        let cast = try XCTUnwrap(ActivityText.describeEvent(plan.object, memory: &memory))
        XCTAssertEqual(cast.category, .combat)
        XCTAssertEqual(cast.title, "Cast Dark Sprite → Haunted Minion")
        XCTAssertEqual(cast.detail, "attack · 1 pip · health 702 · best plan, looking 3 rounds ahead")

        let pass = try XCTUnwrap(ActivityText.describeEvent(["kind": "combat_plan", "action": "pass", "card": NSNull(), "target": NSNull()], memory: &memory))
        XCTAssertEqual(pass.title, "Pass this round")

        // A heartbeat that changes nothing makes no line; a new objective or zone does.
        let state: [String: Any] = ["kind": "state", "zone": "WizardCity/WC_Streets/WC_OldeTown",
                                    "objective": "Defeat Foulgaze in Olde Town <Yoffset;-8><image;x.dds;32;32;FFFFFFFF>"]
        let first = try XCTUnwrap(ActivityText.describeEvent(state, memory: &memory))
        XCTAssertEqual(first.title, "Quest step: Defeat Foulgaze in Olde Town")
        XCTAssertEqual(first.detail, "Entered Olde Town")
        XCTAssertNil(ActivityText.describeEvent(state, memory: &memory))
        XCTAssertNil(ActivityText.describeEvent(["kind": "state", "zone": NSNull(), "objective": NSNull(), "health": 500], memory: &memory))
        XCTAssertNil(ActivityText.describeEvent(state, memory: &memory), "a loading screen in between is not a change")
        let moved = try XCTUnwrap(ActivityText.describeEvent(["kind": "state", "zone": "WizardCity/WC_Hub"], memory: &memory))
        XCTAssertEqual(moved.title, "Entered Hub")
        XCTAssertEqual(moved.category, .movement)

        let error = try XCTUnwrap(ActivityText.describeEvent(["kind": "task_error", "task": "combat_loop", "error": "MemoryInvalidated()"], memory: &memory))
        XCTAssertEqual(error.category, .problem)
        XCTAssertEqual(error.title, "Error in combat_loop")

        let wall = try XCTUnwrap(ActivityText.describeEvent(["kind": "membership_wall", "place": "The Pyramid of the Sun",
                                                             "zone": "Krokotopia/KT_Hub", "closed_with": "btnNoThanks"], memory: &memory))
        XCTAssertEqual(wall.category, .problem)
        XCTAssertEqual(wall.title, "Membership paywall reached at The Pyramid of the Sun. Questing stopped.")
        XCTAssertEqual(wall.detail, "Nothing was bought. Get a membership or switch to side quests.")
    }

    func testEventsDescribeHealingNearTheFight() throws {
        var memory = ActivityText.Memory()
        let rest = try XCTUnwrap(ActivityText.describeEvent(["kind": "heal_choice", "way": "rest here", "seconds": 133, "health": 475],
                                                            memory: &memory))
        XCTAssertEqual(rest.category, .health)
        XCTAssertEqual(rest.title, "Resting here, no mobs near")
        XCTAssertEqual(rest.detail, "about 133 s · health 475")
        let trip = try XCTUnwrap(ActivityText.describeEvent(["kind": "heal_choice", "way": "mark and hub", "seconds": 149], memory: &memory))
        XCTAssertEqual(trip.title, "Marking this spot, then resting in the hub")
        let kept = try XCTUnwrap(ActivityText.describeEvent(["kind": "potion_kept", "potions": 1, "health": 280], memory: &memory))
        XCTAssertEqual(kept.title, "Keeping the last potion for a duel")
        XCTAssertEqual(kept.detail, "health 280")
        let left = try XCTUnwrap(ActivityText.describeEvent(["kind": "heal_rest_here_left", "reason": "a mob came near"], memory: &memory))
        XCTAssertEqual(left.title, "Stopped resting here")
        let marked = try XCTUnwrap(ActivityText.describeEvent(["kind": "waypoint_marked", "why": "health", "zone": "Krokotopia/KT_Hub"], memory: &memory))
        XCTAssertEqual(marked.title, "Marked this spot to come back to")
        let back = try XCTUnwrap(ActivityText.describeEvent(["kind": "waypoint_recalled", "why": "health", "zone": "Krokotopia/KT_Hub"], memory: &memory))
        XCTAssertEqual(back.title, "Recalled back to the marked spot")
        let failed = try XCTUnwrap(ActivityText.describeEvent(["kind": "waypoint_recall_failed", "zone": "Krokotopia/KT_Hub",
                                                               "reason": "not back at the mark"], memory: &memory))
        XCTAssertEqual(failed.category, .problem)
        XCTAssertNil(ActivityText.describeEvent(["kind": "waypoint_left", "reason": "another world"], memory: &memory))
        let start = try XCTUnwrap(ActivityText.describeEvent(["kind": "health_recovery_start", "health": 475, "max": 879, "until": 615],
                                                             memory: &memory))
        XCTAssertTrue(start.detail.hasSuffix("back to 615"), start.detail)
        XCTAssertNil(ActivityText.describeEvent(["kind": "fight_cost", "zone": "Krokotopia/KT_Hub", "heal_to": 0.7], memory: &memory))
        let costly = try XCTUnwrap(ActivityText.describeEvent(["kind": "fight_cost", "zone": "Krokotopia/KT_Hub", "heal_to": 0.82],
                                                              memory: &memory))
        XCTAssertEqual(costly.title, "Duels here cost more: he heals to 82% before going on")
    }

    func testEventsDescribeGearChanges() throws {
        var memory = ActivityText.Memory()
        let equipped = try XCTUnwrap(ActivityText.parseEvent(#"{"changes": ["Death flat damage 2 \u2192 5", "Resist 0.3% \u2192 0.4%"], "gain": 46.0, "item": "Helm of Nightmares", "page": 0, "presses": 1, "replaced": "Martyr's Hat", "row": 3, "slot": "Hat", "kind": "gear_equipped", "t": "2026-11-24T20:36:35.960Z", "verdict": "better"}"#))
        let line = try XCTUnwrap(ActivityText.describeEvent(equipped.object, memory: &memory))
        XCTAssertEqual(line.title, "Equipped Helm of Nightmares")
        XCTAssertEqual(line.detail, "instead of Martyr's Hat · Death flat damage 2 → 5, Resist 0.3% → 0.4%")
        let plan = try XCTUnwrap(ActivityText.describeEvent(["kind": "gear_plan", "swaps": [["equip": "Helm of Nightmares"], ["equip": "Sturdy Blade"]]], memory: &memory))
        XCTAssertEqual(plan.title, "Gear check: better gear found")
        XCTAssertEqual(plan.detail, "Helm of Nightmares, Sturdy Blade")
        XCTAssertEqual(ActivityText.describeEvent(["kind": "gear_plan", "swaps": [[String: Any]]()], memory: &memory)?.title, "Gear check: best gear is already on")
        let undone = try XCTUnwrap(ActivityText.describeEvent(["kind": "gear_undone", "item": "New Hat", "why": "nothing in the game's totals went up with New Hat on"], memory: &memory))
        XCTAssertEqual(undone.category, .problem)
        XCTAssertEqual(undone.title, "Took New Hat off again")
        XCTAssertNil(ActivityText.describeEvent(["kind": "gear_stats", "item": "New Hat"], memory: &memory))
        let done = try XCTUnwrap(ActivityText.describeEvent(["kind": "auto_equip_done", "complete": true, "changes": ["Health 702 → 732"]], memory: &memory))
        XCTAssertEqual(done.title, "Gear change finished")
        XCTAssertEqual(done.detail, "Health 702 → 732")
    }

    func testHookWritesAreInstallsAtAttachAndRemovalsAtDetach() throws {
        var memory = ActivityText.Memory()
        let write: [(String, String)] = [("address", "0x1417f0cd0"), ("size", "816"), ("ok", "True")]
        let attach = ActivityText.describeAction(kind: "code_write", fields: write, memory: memory, date: utc("2026-11-24T19:37:04Z"))
        XCTAssertEqual(attach.title, "Hook installed (816 bytes)")
        XCTAssertEqual(attach.category, .hook)
        _ = ActivityText.describeEvent(["kind": "engine_start"], memory: &memory, date: utc("2026-11-24T19:37:09Z"))
        _ = ActivityText.describeEvent(["kind": "stop_requested", "reason": "stop file"], memory: &memory, date: utc("2026-11-24T19:46:16Z"))
        let detach = ActivityText.describeAction(kind: "code_write", fields: write, memory: memory, date: utc("2026-11-24T19:47:34Z"))
        XCTAssertEqual(detach.title, "Hook removed (816 bytes)")
        _ = ActivityText.describeEvent(["kind": "closed"], memory: &memory, date: utc("2026-11-24T19:47:35Z"))
        // The last restore lands just after the engine says it has detached...
        XCTAssertEqual(ActivityText.describeAction(kind: "code_write", fields: write, memory: memory, date: utc("2026-11-24T19:47:36Z")).title,
                       "Hook removed (816 bytes)")
        // ...and the next attach, minutes later, installs again.
        XCTAssertEqual(ActivityText.describeAction(kind: "code_write", fields: write, memory: memory, date: utc("2026-11-24T19:50:36Z")).title,
                       "Hook installed (816 bytes)")
    }

    func testDisplayHelpers() {
        XCTAssertEqual(ActivityText.prettyZone("WizardCity/WC_Streets/WC_OldeTown"), "Olde Town")
        XCTAssertEqual(ActivityText.prettyZone("WizardCity/Interiors/WC_Housing_Dorm_Interior"), "Housing Dorm Interior")
        XCTAssertEqual(ActivityText.humanize("sideQuests"), "Side quests")
        XCTAssertEqual(ActivityText.humanize("zone_search_points"), "Zone search points")
        XCTAssertEqual(ActivityText.point("<XYZ (485.41, -397.67, 0.007)>"), "(485, -398, 0)")
        XCTAssertEqual(ActivityText.number("8.0"), "8")
        XCTAssertEqual(ActivityText.number("0.1"), "0.1")
    }

    func testRecorderTimesAreDatedAcrossMidnight() {
        // A line written at 23:59:58 UTC and read at 00:00:30 UTC is from the day before.
        let now = utc("2026-11-25T00:00:30Z")
        XCTAssertEqual(ActivityFeed.date(timeOfDay: 23 * 3600 + 59 * 60 + 58, near: now), utc("2026-11-24T23:59:58Z"))
        XCTAssertEqual(ActivityFeed.date(timeOfDay: 20, near: now), utc("2026-11-25T00:00:20Z"))
        // A minute or two out of order stays on the same day.
        XCTAssertEqual(ActivityFeed.date(timeOfDay: 95, near: now), utc("2026-11-25T00:01:35Z"))

        let lines = ["23:59:58.000 key key=S seconds=0.1", "00:00:01.000 key key=X seconds=0.1"]
        let dated = ActivityFeed.datedActions(lines, endingAt: utc("2026-11-25T00:00:01Z"))
        XCTAssertEqual(dated.map(\.date), [utc("2026-11-24T23:59:58Z"), utc("2026-11-25T00:00:01Z")])
    }

    func testFeedMergesBothFilesInOrderAndFoldsRepeats() throws {
        // The engine runs under Windows Python, so its lines end in CRLF.
        try append("19:37:11.000 teleport zone=WizardCity/WC_Hub start=(0,0,0) to=(10,10,0) distance=14\r\n", to: "actions.log")
        try append(#"{"kind": "engine_start", "zone": "WizardCity/WC_Hub", "objective": "Talk to Gamma", "t": "2026-11-24T19:37:09.000Z"}"# + "\r\n",
                   to: "events.jsonl")
        let feed = ActivityFeed(runDirectory: directory)
        feed.start(now: utc("2026-11-24T19:38:00Z"))
        XCTAssertEqual(feed.entries.map(\.title), ["Engine attached in Hub", "Teleport to (10, 10, 0)"])

        try append("19:37:12.000 key key=S seconds=0.1\r\n19:37:12.100 key key=S seconds=0.1\r\n19:37:12.200 key key=S seconds=0.1\r\n",
                   to: "actions.log")
        XCTAssertTrue(feed.poll(now: utc("2026-11-24T19:38:01Z")))
        XCTAssertEqual(feed.entries.count, 3)
        XCTAssertEqual(feed.entries.last?.title, "Key S")
        XCTAssertEqual(feed.entries.last?.count, 3)

        // Half a line waits for the rest.
        try append("19:37:13.000 click x=671", to: "actions.log")
        XCTAssertFalse(feed.poll(now: utc("2026-11-24T19:38:02Z")))
        try append(" y=724\r\n", to: "actions.log")
        XCTAssertTrue(feed.poll(now: utc("2026-11-24T19:38:03Z")))
        XCTAssertEqual(feed.entries.last?.title, "Click at (671, 724)")

        // Nothing new: no change.
        XCTAssertFalse(feed.poll(now: utc("2026-11-24T19:38:04Z")))
        feed.clear()
        XCTAssertTrue(feed.entries.isEmpty)
    }

    func testTailStartsOverWhenTheFileIsReplaced() throws {
        try append("one\ntwo\n", to: "actions.log")
        let tail = LogTail(url: directory.appendingPathComponent("actions.log"))
        XCTAssertEqual(tail.backfill(bytes: 1000).lines, ["one", "two"])
        try FileManager.default.removeItem(at: directory.appendingPathComponent("actions.log"))
        XCTAssertEqual(tail.readNew(), [])
        try append("three\n", to: "actions.log")
        XCTAssertEqual(tail.readNew(), ["three"])
    }

    func testBackfillDropsTheCutLineAndKeepsTheLimit() throws {
        var text = ""
        for index in 0..<400 { text += String(format: "19:%02d:%02d.000 click x=%d y=1\n", index / 60, index % 60, index) }
        try append(text, to: "actions.log")
        let feed = ActivityFeed(runDirectory: directory, limit: 50)
        feed.start(now: utc("2026-11-24T20:00:00Z"), actionBytes: 2000, eventBytes: 2000)
        XCTAssertEqual(feed.entries.count, 50)
        XCTAssertEqual(feed.entries.last?.title, "Click at (399, 1)")
        XCTAssertTrue(feed.entries.allSatisfy { $0.title.hasPrefix("Click at (") && $0.title.hasSuffix(", 1)") })
    }

    func testStuckDiagnosisAndWorldTripLines() {
        var memory = ActivityText.Memory()
        let stuck = ActivityText.describeEvent(["kind": "stuck_diagnosed", "cause": "wrong_world", "action": "go_home",
                                                "words": "he was in Grizzleheim Lite, taken out of Wizard City; taking him back",
                                                "objective": "Talk To Professor Winthrop in Altar of Kings"], memory: &memory)
        XCTAssertEqual(stuck?.title, "Stuck: he was in Grizzleheim Lite, taken out of Wizard City; taking him back")
        let trip = ActivityText.describeEvent(["kind": "world_trip", "world": "Krokotopia"], memory: &memory)
        XCTAssertEqual(trip?.title, "Heading to Krokotopia for its side quests")
        let failed = ActivityText.describeEvent(["kind": "world_trip_failed", "world": "DragonSpire", "name": "Dragonspyre", "why": "the Spiral door's map did not open"], memory: &memory)
        XCTAssertEqual(failed?.title, "Could not reach Dragonspyre")
    }

    func testDungeonAndDefeatLines() {
        var memory = ActivityText.Memory()
        let guardLine = ActivityText.describeEvent(["kind": "guard_first", "mob": "Wailing Wraith", "why": "small room",
                                                    "away": 370, "how": "walk"], memory: &memory)
        XCTAssertEqual(guardLine?.title, "Fighting Wailing Wraith in the way first")
        XCTAssertNil(ActivityText.describeEvent(["kind": "zone_size", "zone": "WizardCity/WC_Hub", "span": 9000], memory: &memory))
        let plan = ActivityText.describeEvent(["kind": "defeat_plan", "do": "rejoin", "why": "his team is still fighting in the dungeon"],
                                              memory: &memory)
        XCTAssertEqual(plan?.title, "Going back to the team's fight")
        let rest = ActivityText.describeEvent(["kind": "health_rest_inside", "health": 249], memory: &memory)
        XCTAssertEqual(rest?.title, "Resting where he is, inside the dungeon")
    }

    func testZonesOfOtherWorldsLoseTheirCodeToo() {
        XCTAssertEqual(ActivityText.prettyZone("Krokotopia/KT_Interiors/KT_PalaceOfFire"), "Palace Of Fire")
        XCTAssertEqual(ActivityText.prettyZone("WizardCity/WC_Streets/WC_OldeTown"), "Olde Town")
    }

    func testQuestSwitchSaysWhatAndWhy() {
        var memory = ActivityText.Memory()
        let line = ActivityText.describeEvent(["kind": "side_quest_instead", "quest": "Quest Finder", "now": "Talk To Boris Tallstaff in Wizard City Library",
                                               "how": "the game's Quest Finder picked it", "was": "Talk To Professor Winthrop in Altar of Kings"], memory: &memory)
        XCTAssertEqual(line?.title, "Switched to Quest Finder: Talk To Boris Tallstaff in Wizard City Library")
        XCTAssertTrue(line?.detail.contains("the game's Quest Finder picked it") ?? false)
        XCTAssertTrue(line?.detail.contains("instead of Talk To Professor Winthrop") ?? false)
    }
}
