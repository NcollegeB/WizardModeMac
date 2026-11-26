import XCTest
@testable import WizardModeCore

final class SetupChecksTests: XCTestCase {
    func testEachMissingPieceHasItsFix() {
        let checks = SetupChecks.evaluate(gameFound: false, runtimeReady: false, screenRecording: false, loginSaved: false)
        XCTAssertEqual(checks.map(\.id), ["game", "runtime", "screen", "login"])
        XCTAssertTrue(checks.allSatisfy { !$0.fix.isEmpty })
        XCTAssertTrue(SetupChecks.needsAttention(checks))
    }

    func testALoginIsOptionalAndScreenRecordingOnlyWithTheScreenWatch() {
        let ready = SetupChecks.evaluate(gameFound: true, runtimeReady: true, screenRecording: nil, loginSaved: false)
        XCTAssertEqual(ready.map(\.id), ["game", "runtime", "login"], "no Screen Recording line while the screen watch is off")
        XCTAssertFalse(SetupChecks.needsAttention(ready), "a missing login does not hold the card open")
        XCTAssertTrue(SetupChecks.needsAttention(SetupChecks.evaluate(gameFound: true, runtimeReady: true, screenRecording: false, loginSaved: true)))
    }

    func testTheGameCheckLooksForTheGamesOwnWine() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("setup tests " + UUID().uuidString)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        let game = root.appendingPathComponent("Wizard101.app")
        XCTAssertFalse(DeimosEngine.gameInstalled(at: game))
        let wine = game.appendingPathComponent("Contents/SharedSupport/wizard101/Wizard101/wine")
        try FileManager.default.createDirectory(at: wine.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: wine.path, contents: Data(), attributes: [.posixPermissions: 0o755])
        XCTAssertTrue(DeimosEngine.gameInstalled(at: game))
    }
}
