import XCTest
@testable import WizardModeCore

final class GameLogTests: XCTestCase {
    let planning = "[STAT] ClientDuel      Duel 18: CombatPlanningPhaseWindow::HandleCombatPhase(kPhase_Planning, Local Player's Duel)"
    let cast = "[STAT] ClientDuel      Duel 18: MSG_CombatMoveSelection(Local Player, Cast Spell)"
    func testLocalPlanningAndCasts() {
        var state = GameLogState()
        state.accept("[STAT] GameClient      Zone WizardCity/WC_Hub loaded in 0.42 seconds.")
        XCTAssertTrue(state.inWizardCity)
        state.accept(planning); state.accept(planning)
        XCTAssertEqual(state.roundGeneration, 1)
        state.accept(cast.replacingOccurrences(of: "18", with: "8"))
        state.accept(cast.replacingOccurrences(of: "Local Player", with: "Non-local Player"))
        XCTAssertNil(state.selection)
        state.accept(cast.replacingOccurrences(of: "Cast Spell", with: "Unready"))
        XCTAssertNil(state.selection)
        state.accept(cast); state.accept(cast)
        XCTAssertEqual(state.acceptedCasts, 1)
        state.accept(planning.replacingOccurrences(of: "kPhase_Planning", with: "kPhase_Ended")); XCTAssertNil(state.duel)
    }
    func testStartupAndCatchupRetainTheLastZoneAcrossLongIdlePeriods() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: file) }
        let zone = "[STAT] GameClient      Zone WizardCity/WC_Hub loaded in 0.5 seconds.\n"
        try Data((zone + planning + "\n").utf8).write(to: file)
        let reader = GameLogReader(url: file)
        XCTAssertTrue(try reader.poll().inWizardCity)

        let handle = try FileHandle(forWritingTo: file)
        try handle.seekToEnd()
        let line = Data((String(repeating: "x", count: 4095) + "\n").utf8)
        for _ in 0..<1100 { try handle.write(contentsOf: line) }
        try handle.write(contentsOf: Data((cast + "\n").utf8))
        try handle.close()

        let cold = try GameLogReader(url: file).poll()
        XCTAssertEqual(cold, try reader.poll())
        XCTAssertEqual(cold.zone, "WizardCity/WC_Hub")
        XCTAssertEqual(cold.selection, "Cast Spell")
    }

    func testPartialWritesAndReplacement() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("game.log")
        try Data((planning + "\n" + cast).utf8).write(to: file)
        let reader = GameLogReader(url: file)
        XCTAssertTrue(try reader.poll().planning); XCTAssertNil(reader.state.selection)
        let handle = try FileHandle(forWritingTo: file); try handle.seekToEnd(); try handle.write(contentsOf: Data([10])); try handle.close()
        XCTAssertEqual(try reader.poll().selection, "Cast Spell")
        try Data("new game\n".utf8).write(to: file, options: .atomic)
        XCTAssertNil(try reader.poll().duel)
    }
}
