import XCTest
import ImageIO
@testable import WizardModeCore

final class BattleCaptureTests: XCTestCase {
    private func line(_ text: String, x: Double = 0.31, y: Double = 0.38, w: Double = 0.30) -> WizardTextLine {
        .init(text: text, confidence: 1, bounds: CGRect(x: x, y: y, width: w, height: 0.021))
    }

    func testLocalizedIndividualAndTeamPromptsAreDistinct() {
        XCTAssertEqual(WindowVision.targetMode(in: [line("highlighted players to select target.")]), .players)
        XCTAssertEqual(WindowVision.targetMode(in: [line("Q highlighted team to select target.")]), .team)
        XCTAssertEqual(WindowVision.targetMode(in: [line("Select a target.")]), .generic)
        XCTAssertNil(WindowVision.targetMode(in: [line("to Select, to Discard.")]))
        XCTAssertNil(WindowVision.targetMode(in: [line("I said highlighted players to select target.")]))
        XCTAssertNil(WindowVision.targetMode(in: [line("highlighted players to select target.", y: 0.91)]))
        XCTAssertNil(WindowVision.targetMode(in: [line("highlighted players to select target."),line("highlighted team to select target.")]))
    }

    func testSplitPrintedPromptRequiresAdjacentTextOnOneBaseline() {
        let first = line("highlighted players", x: 0.32, w: 0.15)
        XCTAssertEqual(WindowVision.targetMode(in: [first,line("to select target",x:0.477,w:0.18)]),.players)
        XCTAssertNil(WindowVision.targetMode(in: [first,line("to select target",x:0.61,w:0.18)]))
        XCTAssertNil(WindowVision.targetMode(in: [first,line("to select target",x:0.477,y:0.64,w:0.18)]))
    }

    func testRegionalOCRReadsVisiblePlateAndNeverInfersTargetFocusFromRaisedCards() throws {
        guard let path = ProcessInfo.processInfo.environment["WIZARDMODE_FOCUSED_CARDS_FIXTURE"] else {
            throw XCTSkip("Set WIZARDMODE_FOCUSED_CARDS_FIXTURE to a local enlarged-hand image.")
        }
        let source = try XCTUnwrap(CGImageSourceCreateWithURL(URL(fileURLWithPath:path) as CFURL,nil))
        let image = try XCTUnwrap(CGImageSourceCreateImageAtIndex(source,0,nil))
        let quick = try RapidBattleReader.read(image)
        XCTAssertEqual(quick.enemyNameplates.map { $0.text.lowercased() }, ["lost soul"])
        let hp = try XCTUnwrap(quick.uniqueEnemyHealth(named: "Lost Soul"))
        XCTAssertEqual(hp.text, "55/55")
        XCTAssertGreaterThan(hp.bounds.midY, quick.enemyNameplates[0].bounds.midY)
        XCTAssertNil(quick.uniqueEnemyHealth(named: "Skeletal Pirate"))
        XCTAssertEqual(quick.visibleEnlargedTitles.map(\.text), ["Dark Sprite","Dark Sprite"])
        XCTAssertNil(quick.targetMode)
    }
}
