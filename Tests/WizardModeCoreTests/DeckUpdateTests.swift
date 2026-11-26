import XCTest
@testable import WizardModeCore

final class DeckUpdateTests: XCTestCase {
    private func control() throws -> DeckControl {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("deck tests " + UUID().uuidString)
        addTeardownBlock { try? FileManager.default.removeItem(at: url) }
        return DeckControl(runDirectory: url.appendingPathComponent("run"))
    }

    func testDefaultsAreOffAndDryRun() throws {
        let control = try control()
        XCTAssertEqual(control.settings(), DeckSettings(auto: false, dryRun: false))
        XCTAssertNil(control.status())
    }

    func testSettingsFileUsesTheKeysTheEngineReads() throws {
        let control = try control()
        try control.save(DeckSettings(auto: true, dryRun: false, keep: ["Death Shield"], school: "Death", deckSize: 20, updateNow: 7))
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: control.settingsFile)) as? [String: Any])
        XCTAssertEqual(Set(object.keys), ["auto", "dryRun", "keep", "school", "deckSize", "updateNow"])
        XCTAssertEqual(object["auto"] as? Bool, true)
        XCTAssertEqual(object["dryRun"] as? Bool, false)
        XCTAssertEqual(object["keep"] as? [String], ["Death Shield"])
        XCTAssertEqual(object["deckSize"] as? Int, 20)
        XCTAssertEqual(control.settings().school, "Death")
    }

    func testPartialOrOlderSettingsStillLoad() throws {
        let partial = try JSONDecoder().decode(DeckSettings.self, from: Data(#"{"auto": true}"#.utf8))
        XCTAssertEqual(partial, DeckSettings(auto: true, dryRun: false), "no dry run unless asked for (the app has no dry-run switch)")
    }

    func testCardListParsing() {
        XCTAssertEqual(DeckSettings.cardList("Ghoul,  Death Shield ,, "), ["Ghoul", "Death Shield"])
        XCTAssertEqual(DeckSettings.cardList("  "), [])
    }

    func testUpdateNowAlwaysChangesTheToken() throws {
        let control = try control()
        try control.save(DeckSettings(auto: true, updateNow: 5_000_000_000))
        try control.requestUpdateNow(at: Date(timeIntervalSince1970: 100))
        XCTAssertEqual(control.settings().updateNow, 5_000_000_001, "a clock that went backwards still makes a new request")
        XCTAssertTrue(control.settings().auto, "asking for an update keeps the other settings")
        try control.requestUpdateNow(at: Date(timeIntervalSince1970: 6_000_000_000))
        XCTAssertEqual(control.settings().updateNow, 6_000_000_000)
    }

    func testStatusWrittenByTheEngineDecodes() throws {
        // Produced by Engine/deck_update.py in its offline tests.
        let text = #"{"auto": true, "dryRun": true, "lastRun": {"applied": false, "changes": [{"card": "Banshee", "have": 0, "want": 3}, {"card": "Dark Sprite", "have": 4, "want": 0}], "deck": {"Banshee": 3, "Death Trap": 1, "Deathblade": 1, "Ghoul": 1, "Pixie": 1}, "dryRun": true, "matches": false, "reason": "first look at this deck", "summary": "Deck for 7 cards: 3 x Banshee", "time": 1795422951.112211}, "message": "Dry run. Deck for 7 cards: 3 x Banshee", "pending": null, "state": "watching", "updated": 1795422951.112368}"#
        let control = try control()
        try FileManager.default.createDirectory(at: control.runDirectory, withIntermediateDirectories: true)
        try Data(text.utf8).write(to: control.statusFile)
        let status = try XCTUnwrap(control.status())
        XCTAssertEqual(status.state, "watching")
        XCTAssertEqual(status.headline, "Dry run. Deck for 7 cards: 3 x Banshee")
        XCTAssertEqual(status.lastRun?.deck?["Banshee"], 3)
        XCTAssertEqual(status.lastRun?.applied, false)
        XCTAssertEqual(status.deckLine, "3 × Banshee, 1 × Death Trap, 1 × Deathblade, 1 × Ghoul, 1 × Pixie")
    }

    func testHeadlines() throws {
        func status(_ json: String) throws -> DeckStatus { try JSONDecoder().decode(DeckStatus.self, from: Data(json.utf8)) }
        XCTAssertEqual(try status(#"{"state": "off"}"#).headline, "Off")
        XCTAssertEqual(try status(#"{"state": "watching"}"#).headline, "Watching the spellbook")
        XCTAssertEqual(try status(#"{"state": "waiting", "pending": "the spellbook changed", "message": "old"}"#).headline,
                       "Waiting for a quiet moment (the spellbook changed)")
        XCTAssertEqual(try status(#"{"state": "failed", "message": "Deck update failed: the spellbook did not open"}"#).headline,
                       "Deck update failed: the spellbook did not open")
        XCTAssertNil(try status(#"{"state": "off"}"#).deckLine)
    }

    func testTerminalCommands() throws {
        let control = try control()
        var result = DeckCommand.run("--deck-set", arguments: ["WizardModeMac", "--deck-set", "auto=on", "dryRun=off", "keep=Ghoul, Death Shield", "deckSize=20", "school=Death", "auto=maybe", "nonsense"], control: control)
        XCTAssertEqual(result.code, 0)
        XCTAssertEqual(control.settings(), DeckSettings(auto: true, dryRun: false, keep: ["Ghoul", "Death Shield"], school: "Death", deckSize: 20))
        XCTAssertTrue(result.output.contains("Deck updates: on, changes the deck"))
        XCTAssertTrue(result.output.contains("Keeps: Ghoul, Death Shield"))
        XCTAssertTrue(result.output.contains("No deck status yet"))
        result = DeckCommand.run("--deck-set", arguments: ["dryRun=on"], control: control)
        XCTAssertTrue(result.output.contains("dry run (logs only)"))
        XCTAssertTrue(control.settings().auto, "settings that were not named stay as they were")
        let before = control.settings().updateNow
        XCTAssertEqual(DeckCommand.run("--deck-now", arguments: [], control: control).code, 0)
        XCTAssertGreaterThan(control.settings().updateNow, before)
        XCTAssertEqual(DeckCommand.run("--deck-status", arguments: [], control: control).code, 0)
        XCTAssertEqual(DeckCommand.run("--deck-what", arguments: [], control: control).code, 2)
    }

    func testVisibleTextDoesNotNameTheUpstreamProject() throws {
        let control = try control()
        let shown = DeckCommand.run("--deck-status", arguments: [], control: control).output
            + (try JSONDecoder().decode(DeckStatus.self, from: Data(#"{"state": "working"}"#.utf8))).headline
        XCTAssertFalse(shown.lowercased().contains("deimos"))
    }
}
