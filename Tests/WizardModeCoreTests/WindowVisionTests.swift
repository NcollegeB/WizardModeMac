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

    func testBackpackNeedsAnInventoryTitleAndCounter() throws {
        let image = try fixture("WIZARDMODE_BACKPACK_FIXTURE")
        let time = Date()
        let proof = try XCTUnwrap(WindowVision.panelEvidence(.backpack, image: image, windowID: 17, capturedAt: time))
        XCTAssertEqual(proof.title.text, "Backpack")
        XCTAssertEqual(proof.windowID, 17)
        XCTAssertEqual(proof.capturedAt, time)
        XCTAssertLessThan(proof.title.bounds.midY, proof.supportingBounds.midY)
        XCTAssertFalse(WindowVision.hasInGameHUD(try WindowVision.recognize(image)))
        let battle = try fixture("WIZARDMODE_COMBAT_FIXTURE")
        XCTAssertNil(try WindowVision.panelEvidence(.backpack, image: battle, windowID: 17, capturedAt: time))
    }

    func testBattleChangeDistinguishesTargetPromptHoverAndReplacedHand() {
        let time = Date()
        let window = WizardWindow(id: 1, pid: 2, bundleID: "fixture", title: "Wizard101",
                                  frame: CGRect(x: 0, y: 0, width: 1000, height: 650), isOnScreen: true)
        func line(_ text: String, _ x: Double, _ y: Double, _ w: Double = 0.06, _ h: Double = 0.018) -> WizardTextLine {
            .init(text: text, confidence: 1, bounds: CGRect(x: x, y: y, width: w, height: h))
        }
        let names = ["Dark Sprite", "Fire Cat", "Imp"]
        let rail = [line("Lost Soul", 0.096, 0.029), line("55/55", 0.096, 0.049), line("PASS", 0.32, 0.61),
                    line("DRAW", 0.48, 0.61), line("FLEE", 0.64, 0.61)]
        let original = line("Dark Sprite", 0.41, 0.442, 0.04, 0.012)
        func frame(_ names: [String], _ extra: [WizardTextLine], _ elapsed: Double) -> WizardFrame {
            let cards = names.enumerated().map { (index, title) in
                WizardCardObservation(name: title, bounds: CGRect(x: 0.40 + 0.06 * Double(index), y: 0.44,
                                                                 width: 0.06, height: 0.12), isPlayable: true)
            }
            return WizardFrame(window: window, capturedAt: time.addingTimeInterval(elapsed), pixelWidth: 1000,
                               pixelHeight: 650, lines: rail + extra, cards: cards)
        }
        let before = frame(names, [original], 0)
        let unchanged = frame(names, [original, line("to Select", 0.42, 0.60)], 0.5)
        XCTAssertEqual(WindowVision.battleChange(before: before, after: unchanged, card: "Dark Sprite"), .unchanged)
        let targeting = frame([], [line("Select a target", 0.40, 0.60)], 0.5)
        XCTAssertEqual(WindowVision.battleChange(before: before, after: targeting, card: "Dark Sprite"), .targetPrompt)
        let hover = frame(names, [line("Dark Sprite", 0.40, 0.395, 0.06, 0.019)], 0.5)
        XCTAssertEqual(WindowVision.battleChange(before: before, after: hover, card: "Dark Sprite"), .enlargedCard)
        let newHand = frame(["Scarab", "Fire Cat", "Imp"], [], 0.5)
        XCTAssertEqual(WindowVision.battleChange(before: before, after: newHand, card: "Dark Sprite"), .changedHand)
        let dropout = frame(["Fire Cat", "Imp"], [], 0.5)
        XCTAssertEqual(WindowVision.battleChange(before: before, after: dropout, card: "Dark Sprite"), .indeterminate)
        XCTAssertEqual(WindowVision.battleChange(before: before, after: frame(names, [original], 8), card: "Dark Sprite"), .indeterminate)
    }

    func testKeyboardLensAcceptsTheObservedPairOfIdenticalAttacks() throws {
        let image = try fixture("WIZARDMODE_FOCUSED_CARDS_FIXTURE")
        let frame = try WindowVision.analyze(image)
        let focus = try XCTUnwrap(frame.focusedCard)
        XCTAssertEqual(focus.name, "Dark Sprite")
        XCTAssertTrue(focus.isPlayable)
        XCTAssertEqual(focus.candidateBounds.count, 2)
        XCTAssertLessThan(focus.candidateBounds[0].midX, focus.candidateBounds[1].midX)
        XCTAssertTrue(WindowVision.hasInGameHUD(frame.lines, image: image))
        XCTAssertFalse(frame.lines.contains { $0.text.lowercased() == "draw" })
        let ordinary = try WindowVision.analyze(fixture("WIZARDMODE_COMBAT_FIXTURE"))
        XCTAssertNil(ordinary.focusedCard)

        // Cover one title in the same image. A single visible off-center card
        // cannot authorize a keyboard action for a pair with unknown contents.
        let bounds = try XCTUnwrap(frame.lines.filter {
            $0.text.lowercased() == "dark sprite" && $0.bounds.midY < 0.43
        }.max { $0.bounds.midX < $1.bounds.midX }).bounds
        let w = CGFloat(image.width), h = CGFloat(image.height)
        let box = CGRect(x: bounds.minX * w - 4, y: (1 - bounds.maxY) * h - 4,
                         width: bounds.width * w + 8, height: bounds.height * h + 8)
        let mask = CIImage(color: .black).cropped(to: box)
        let altered = mask.composited(over: CIImage(cgImage: image))
        let oneTitle = try XCTUnwrap(CIContext().createCGImage(altered, from: altered.extent))
        XCTAssertNil(try WindowVision.analyze(oneTitle).focusedCard)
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

    func testRotatedHUDRemainsRecognizableWhenChatObscuresTheQuest() throws {
        let image = try fixture("WIZARDMODE_ROTATED_FIXTURE")
        let lines = try WindowVision.analyze(image).lines
        XCTAssertTrue(WindowVision.hasInGameHUD(lines, image: image))
        XCTAssertTrue(lines.contains { $0.text.lowercased().contains("defeat skeletal pirate") })
        let withoutObjective = lines.filter { !($0.bounds.midX > 0.20 && $0.bounds.midX < 0.80 && $0.bounds.midY > 0.70) }
        XCTAssertTrue(WindowVision.hasInGameHUD(withoutObjective, image: image))
        let login = WizardTextLine(text: "Password", confidence: 1, bounds: CGRect(x: 0.4, y: 0.4, width: 0.1, height: 0.03))
        XCTAssertFalse(WindowVision.hasInGameHUD(withoutObjective + [login], image: image))
        let shop = WizardTextLine(text: "Crown Shop", confidence: 1, bounds: CGRect(x: 0.4, y: 0.12, width: 0.1, height: 0.03))
        XCTAssertFalse(WindowVision.hasInGameHUD(withoutObjective + [shop], image: image))
        let gray = CIImage(color: CIColor.gray).cropped(to: CGRect(x: 0, y: 0, width: 640, height: 400))
        let empty = try XCTUnwrap(CIContext().createCGImage(gray, from: gray.extent))
        XCTAssertFalse(WindowVision.hasInGameHUD(withoutObjective, image: empty))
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
