import CoreGraphics
import CoreImage
import ImageIO
import XCTest
@testable import WizardModeCore

final class WindowVisionTests: XCTestCase {
    func testTopLeftCoordinatesDoNotDependOnRetinaScale() {
        let box = CGRect(x: 0.25, y: 0.625, width: 0.125, height: 0.125)
        XCTAssertEqual(WindowVision.upperLeft(box), CGRect(x: 0.25, y: 0.25, width: 0.125, height: 0.125))
    }

    func testGameWindowMustUseARecognizedExecutableInsideTheOfficialBundle() {
        let app = URL(fileURLWithPath: "/Applications/Wizard101.app", isDirectory: true)
        XCTAssertTrue(WindowVision.allowedExecutable(app.appendingPathComponent(
            "Contents/SharedSupport/wizard101/Wizard101/wine64-preloader"), in: app))
        XCTAssertFalse(WindowVision.allowedExecutable(
            URL(fileURLWithPath: "/Applications/CrossOver.app/Contents/MacOS/wine64-preloader"), in: app))
        XCTAssertFalse(WindowVision.allowedExecutable(app.appendingPathComponent("Contents/Resources/wine64-preloader"), in: app))
        XCTAssertFalse(WindowVision.allowedTitle("Wizard101 Launcher"))
        XCTAssertFalse(WindowVision.allowedTitle("Pirate101"))
        XCTAssertTrue(WindowVision.allowedTitle("Wizard101"))
    }

    func testAnOverlayOrIncompleteRailCannotIdentifyCombat() {
        func line(_ text: String, _ x: CGFloat, _ y: CGFloat) -> WizardTextLine {
            .init(text: text, confidence: 1, bounds: CGRect(x: x, y: y, width: 0.04, height: 0.02))
        }
        let rail = [line("PASS", 0.32, 0.60), line("DRAW", 0.48, 0.60), line("FLEE", 0.64, 0.60)]
        XCTAssertTrue(WindowVision.hasInGameHUD(rail + [line("SHOP", 0.01, 0.02)]))
        XCTAssertFalse(WindowVision.hasInGameHUD(rail + [line("Confirm purchase", 0.4, 0.63)]))
        XCTAssertFalse(WindowVision.hasInGameHUD(rail + [line("PASSWORD", 0.4, 0.31)]))
        XCTAssertFalse(WindowVision.hasInGameHUD([rail[0], rail[2]]))
        XCTAssertFalse(WindowVision.hasInGameHUD(rail + [rail[0]]))
        XCTAssertFalse(WindowVision.hasInGameHUD([line("Talk to Boris", 0.4, 0.91)]))
    }

    func testEnemyNameplateUsesAdjacentPositiveHealthAndRejectsWorldLabels() {
        func label(_ text: String, _ x: Double, _ y: Double) -> WizardTextLine {
            .init(text: text, confidence: 1, bounds: CGRect(x: x, y: y, width: 0.06, height: 0.018))
        }
        let target = label("Lost Soul", 0.096, 0.029)
        let worldName = label("Lost Soul", 0.221, 0.121)
        let hp = label("55/55", 0.096, 0.049)
        XCTAssertEqual(WindowVision.enemyNameplates(in: [target, worldName, hp]), [target])
        for badHP in ["0/55", "56/55", "55 of 55", "55/–"] {
            XCTAssertTrue(WindowVision.enemyNameplates(in: [target, label(badHP, 0.096, 0.049)]).isEmpty)
        }
        XCTAssertTrue(WindowVision.enemyNameplates(in: [target, worldName]).isEmpty)
        XCTAssertTrue(WindowVision.enemyNameplates(in: [target, label("55/55", 0.15, 0.049)]).isEmpty)
        XCTAssertTrue(WindowVision.enemyNameplates(in: [target, label("55/55", 0.096, 0.14)]).isEmpty)
        XCTAssertTrue(WindowVision.enemyNameplates(in: [target, label("Another Name", 0.097, 0.031), hp]).isEmpty)
    }

    func testOnlyRecognizedTitleVariantsAreCanonicalized() {
        XCTAssertEqual(WindowVision.knownTitle("THUNDER SHAKE"), "Thunder Snake")
        XCTAssertEqual(WindowVision.knownTitle("Fire Cat"), "Fire Cat")
        XCTAssertNil(WindowVision.knownTitle("Thunder"))
        XCTAssertNil(WindowVision.knownTitle("AMP"))
    }

    private func fixture(_ key: String) throws -> CGImage {
        guard let path = ProcessInfo.processInfo.environment[key] else {
            throw XCTSkip("Set \(key) to a local gameplay screenshot to run this private-image regression.")
        }
        let source = try XCTUnwrap(CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil))
        return try XCTUnwrap(CGImageSourceCreateImageAtIndex(source, 0, nil))
    }

    func testKnownCombatFixtureRecognizesHandAndEnemy() throws {
        let result = try WindowVision.analyze(fixture("WIZARDMODE_COMBAT_FIXTURE"))
        XCTAssertEqual(result.cards.map(\.name), ["Frost Beetle", "Scarab", "Thunder Snake", "Fire Cat", "Blood Bat", "Imp", "Dark Sprite"])
        XCTAssertTrue(result.cards.allSatisfy { $0.isPlayable == true })
        XCTAssertTrue(result.lines.contains { $0.text.lowercased() == "lost soul" && $0.bounds.midY < 0.1 })
        XCTAssertTrue(WindowVision.hasInGameHUD(result.lines))
        XCTAssertTrue(result.cards.allSatisfy { CGRect(x: 0, y: 0, width: 1, height: 1).contains($0.bounds) })
    }

    func testColorlessCardsCannotAppearAvailable() throws {
        let original = try fixture("WIZARDMODE_COMBAT_FIXTURE")
        let dim = CIImage(cgImage: original).applyingFilter("CIColorControls",
                   parameters: [kCIInputSaturationKey: 0.0, kCIInputBrightnessKey: -0.04])
        let gray = try XCTUnwrap(CIContext().createCGImage(dim, from: dim.extent))
        let result = try WindowVision.analyze(gray)
        XCTAssertFalse(result.cards.isEmpty)
        XCTAssertFalse(result.cards.contains { $0.isPlayable == true })
    }

    func testKnownQuestFixtureRecognizesTrackedObjective() throws {
        let result = try WindowVision.analyze(fixture("WIZARDMODE_QUEST_FIXTURE"))
        XCTAssertTrue(WindowVision.hasInGameHUD(result.lines))
        XCTAssertTrue(result.lines.contains {
            $0.text.lowercased().contains("talk to boris tallstaff in wizard city library") && $0.bounds.midY > 0.85
        })
        XCTAssertTrue(result.cards.isEmpty)
    }
}
