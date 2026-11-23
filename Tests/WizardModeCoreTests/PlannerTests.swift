import XCTest
import CoreGraphics
@testable import WizardModeCore

final class PlannerTests: XCTestCase {
    private let time = Date(timeIntervalSince1970: 1_000)
    private let cardBounds = CGRect(x: 0.25, y: 0.35, width: 0.12, height: 0.3)
    private let enemyBounds = CGRect(x: 0.096, y: 0.029, width: 0.06, height: 0.018)
    private func window(_ id: CGWindowID = 42, width: CGFloat = 1000) -> WizardWindow {
        WizardWindow(id: id, pid: 17, bundleID: "verified.test", title: "Wizard101",
                     frame: CGRect(x: 100, y: 200, width: width, height: 800), isOnScreen: true)
    }
    private func text(_ value: String, bounds: CGRect, confidence: Float = 0.99) -> WizardTextLine {
        WizardTextLine(text: value, confidence: confidence, bounds: bounds)
    }
    private func card(_ name: String = "THUNDER SNAKE", playable: Bool? = true,
                      bounds: CGRect? = nil) -> WizardCardObservation {
        WizardCardObservation(name: name, bounds: bounds ?? cardBounds, isPlayable: playable)
    }
    private func frame(cards: [WizardCardObservation]? = nil, lines: [WizardTextLine]? = nil,
                       elapsed: TimeInterval = 0, id: CGWindowID = 42, width: CGFloat = 1000) -> WizardFrame {
        WizardFrame(window: window(id, width: width), capturedAt: time.addingTimeInterval(elapsed),
                    pixelWidth: 1000, pixelHeight: 800,
                    lines: lines ?? [text("PASS", bounds: CGRect(x: 0.5, y: 0.8, width: 0.08, height: 0.04)),
                                     text("Lost Soul", bounds: enemyBounds),
                                     text("55/55", bounds: CGRect(x: 0.096, y: 0.049, width: 0.04, height: 0.02))], cards: cards ?? [card()])
    }
    private func state(round: Int = 1, planning: Bool = true, selection: String? = nil,
                       zone: String = "WizardCity/WC_Streets/WC_Unicorn") -> GameLogState {
        var state = GameLogState(); state.zone = zone; state.duel = "local-duel"
        state.roundGeneration = round; state.planning = planning; state.selection = selection
        return state
    }
    private func action(_ planner: inout NativePlanner, frame: WizardFrame? = nil,
                        config: PlannerConfiguration = .init(), state: GameLogState? = nil,
                        elapsed: TimeInterval = 0) throws -> PlannedAction {
        try XCTUnwrap(planner.plan(frame: frame ?? self.frame(elapsed: elapsed), configuration: config,
                                  logState: state ?? self.state(), now: time.addingTimeInterval(elapsed)).action)
    }

    func testSevenBasicAttackLabelsUseVisiblePlayabilityNotInferredPips() throws {
        for rule in CombatCardRule.basicAttacks {
            var planner = NativePlanner()
            let next = try action(&planner, frame: frame(cards: [card(rule.label.uppercased())]))
            XCTAssertEqual(next.kind, .selectCard); XCTAssertEqual(next.label, rule.label.uppercased())
            XCTAssertEqual(next.normalizedBounds, cardBounds)
        }
    }
    func testGrayAndUnknownCardsHoldWhilePlayableAlternativeWorks() throws {
        for availability: Bool? in [false, nil] {
            var planner = NativePlanner()
            XCTAssertNil(planner.plan(frame: frame(cards: [card(playable: availability)]), configuration: .init(),
                                      logState: state(), now: time).action)
        }
        var planner = NativePlanner()
        let next = try action(&planner, frame: frame(cards: [card(playable: false), card("Frost Beetle")]))
        XCTAssertEqual(next.label, "Frost Beetle")
    }
    func testCardThenFreshTargetThenOneAttemptPerTurn() throws {
        var planner = NativePlanner()
        let selected = try action(&planner)
        XCTAssertTrue(planner.validate(action: selected, in: frame(elapsed: 0.1), logState: state(), now: time.addingTimeInterval(0.1)))
        planner.didExecute(selected, at: time.addingTimeInterval(0.1))
        let target = try action(&planner, elapsed: 0.2)
        XCTAssertEqual(target.kind, .selectEnemy); XCTAssertEqual(target.label, "Lost Soul")
        planner.didExecute(target, at: time.addingTimeInterval(0.2))
        XCTAssertNil(planner.plan(frame: frame(elapsed: 0.3), configuration: .init(), logState: state(), now: time.addingTimeInterval(0.3)).action)
        planner.reset()
        XCTAssertNil(planner.plan(frame: frame(elapsed: 0.4), configuration: .init(), logState: state(), now: time.addingTimeInterval(0.4)).action)
        XCTAssertEqual(try action(&planner, state: state(round: 2), elapsed: 0.5).kind, .selectCard)
    }
    func testManualSelectionIsRespectedEvenIfWithdrawnInSameTurn() {
        var planner = NativePlanner()
        XCTAssertNil(planner.plan(frame: frame(), configuration: .init(), logState: state(selection: "Cast Spell"), now: time).action)
        XCTAssertNil(planner.plan(frame: frame(), configuration: .init(), logState: state(selection: nil), now: time).action)
    }
    func testStaleFutureMissingLogOrNonWizardCityCannotAct() {
        for elapsed in [-2.0, 1.0] {
            var planner = NativePlanner()
            XCTAssertNil(planner.plan(frame: frame(elapsed: elapsed), configuration: .init(), logState: state(), now: time).action)
        }
        var planner = NativePlanner()
        XCTAssertNil(planner.plan(frame: frame(), configuration: .init(), now: time).action)
        XCTAssertNil(planner.plan(frame: frame(), configuration: .init(), logState: state(zone: "Krokotopia/Hub"), now: time).action)
    }
    func testValidationRejectsMovedDisabledResizedWrongWindowAndWrongRound() throws {
        var planner = NativePlanner(); let next = try action(&planner)
        XCTAssertFalse(planner.validate(action: next, in: frame(id: 99), logState: state(), now: time))
        XCTAssertFalse(planner.validate(action: next, in: frame(width: 1200), logState: state(), now: time))
        XCTAssertFalse(planner.validate(action: next, in: frame(), logState: state(round: 2), now: time))
        XCTAssertFalse(planner.validate(action: next, in: frame(cards: [card(playable: false)]), logState: state(), now: time))
        XCTAssertFalse(planner.validate(action: next, in: frame(cards: [card(bounds: CGRect(x: 0.7, y: 0.3, width: 0.1, height: 0.3))]), logState: state(), now: time))
        XCTAssertFalse(planner.validate(action: next, in: frame(), logState: state(selection: "Pass"), now: time))
    }
    func testDuplicateCardsAndAmbiguousTargetsHold() {
        var planner = NativePlanner()
        XCTAssertNil(planner.plan(frame: frame(cards: [card(), card()]), configuration: .init(), logState: state(), now: time).action)
        let lines = frame().lines + [text("Lost Soul", bounds: CGRect(x: 0.096, y: 0.09, width: 0.06, height: 0.018)),
                                     text("55/55", bounds: CGRect(x: 0.096, y: 0.110, width: 0.04, height: 0.02))]
        XCTAssertNil(planner.plan(frame: frame(lines: lines), configuration: .init(), logState: state(), now: time).action)
    }
    func testPassAndRecognizableCardRegionAreRequired() {
        var planner = NativePlanner()
        XCTAssertNil(planner.plan(frame: frame(lines: [text("Lost Soul", bounds: enemyBounds)]), configuration: .init(), logState: state(), now: time).action)
        XCTAssertNil(planner.plan(frame: frame(cards: [card(bounds: CGRect(x: 0.01, y: 0.01, width: 0.1, height: 0.05))]), configuration: .init(), logState: state(), now: time).action)
    }
    func testPendingTargetExpiresWithoutRetryingCard() throws {
        var planner = NativePlanner(); let next = try action(&planner); planner.didExecute(next, at: time)
        XCTAssertNil(planner.plan(frame: frame(elapsed: 4), configuration: .init(), logState: state(), now: time.addingTimeInterval(4)).action)
        XCTAssertNil(planner.plan(frame: frame(elapsed: 4.1), configuration: .init(), logState: state(), now: time.addingTimeInterval(4.1)).action)
    }
    func testDeimosAoePriorityPrecedesOrdinaryDamageAndBossPrecedesEnemy() throws {
        var planner = NativePlanner()
        let config = PlannerConfiguration(cardRules: [.init(label: "Test Hit", category: .damage), .init(label: "Test Area", category: .areaDamage)])
        let next = try action(&planner, frame: frame(cards: [card("Test Hit"), card("Test Area")]), config: config)
        XCTAssertEqual(next.label, "Test Area")
        planner = NativePlanner()
        let lines = frame().lines + [text("Boss", bounds: CGRect(x: 0.096, y: 0.09, width: 0.06, height: 0.018)),
                                     text("55/55", bounds: CGRect(x: 0.096, y: 0.11, width: 0.04, height: 0.02))]
        let bossConfig = PlannerConfiguration(bossName: "Boss")
        let attack = try action(&planner, frame: frame(lines: lines), config: bossConfig)
        planner.didExecute(attack, at: time)
        XCTAssertEqual(try action(&planner, frame: frame(lines: lines, elapsed: 0.2), config: bossConfig, elapsed: 0.2).label, "Boss")
    }
    func testDeimosHealThresholdIsStrictAndAfterDamage() throws {
        let lines = frame().lines + [text("My Wizard", bounds: CGRect(x: 0.2, y: 0.7, width: 0.1, height: 0.03))]
        var config = PlannerConfiguration(selfName: "My Wizard", healthFraction: 0.25,
                                          cardRules: [.init(label: "Test Heal", category: .heal)])
        var planner = NativePlanner()
        XCTAssertNil(planner.plan(frame: frame(cards: [card("Test Heal")], lines: lines), configuration: config, logState: state(), now: time).action)
        config.healthFraction = 0.24
        XCTAssertEqual(try action(&planner, frame: frame(cards: [card("Test Heal")], lines: lines), config: config).label, "Test Heal")
        planner = NativePlanner(); config.cardRules.append(.init(label: "Thunder Snake", category: .damage))
        XCTAssertEqual(try action(&planner, frame: frame(cards: [card("Test Heal"), card()], lines: lines), config: config).label, "THUNDER SNAKE")
    }
    private func dialogueFrame(_ buttons: [String], prose: String = "Please bring back the lost book from the library.") -> WizardFrame {
        frame(cards: [], lines: [text(prose, bounds: CGRect(x: 0.2, y: 0.6, width: 0.6, height: 0.1))]
              + buttons.enumerated().map { i, value in text(value, bounds: CGRect(x: 0.25 + Double(i) * 0.2, y: 0.85, width: 0.1, height: 0.04)) })
    }
    func testDialogueRequiresProseAndDoesNotRepeatUnchangedPanel() throws {
        var planner = NativePlanner(); let config = PlannerConfiguration(combatEnabled: false, dialogueEnabled: true)
        let f = dialogueFrame(["More"])
        let next = try action(&planner, frame: f, config: config, state: state(planning: false))
        XCTAssertEqual(next.kind, .advanceDialogue); planner.didExecute(next, at: time)
        XCTAssertNil(planner.plan(frame: f, configuration: config, logState: state(planning: false), now: time).action)
        XCTAssertNil(planner.plan(frame: dialogueFrame(["More"], prose: "Short label"), configuration: config, logState: state(planning: false), now: time).action)
    }
    func testDeclineByDefaultAndAcceptOnlyWhenExplicitlyEnabled() throws {
        let f = dialogueFrame(["Accept", "Decline"])
        var config = PlannerConfiguration(combatEnabled: false, dialogueEnabled: true)
        var planner = NativePlanner()
        XCTAssertEqual(try action(&planner, frame: f, config: config, state: state(planning: false)).kind, .declineQuest)
        config.acceptSideQuests = true; planner = NativePlanner()
        XCTAssertEqual(try action(&planner, frame: f, config: config, state: state(planning: false)).kind, .acceptQuest)
    }
    func testShopQueueTravelAndObjectiveTextNeverProduceNavigation() {
        let config = PlannerConfiguration(dialogueEnabled: true)
        for menu in ["Crown Shop", "Team Up", "Select a World", "Confirm Purchase"] {
            var planner = NativePlanner()
            let f = frame(lines: frame().lines + [text(menu, bounds: CGRect(x: 0.2, y: 0.1, width: 0.2, height: 0.1))])
            XCTAssertNil(planner.plan(frame: f, configuration: config, logState: state(), now: time).action)
        }
        var planner = NativePlanner()
        let f = frame(cards: [], lines: [text("Talk To Boris Tallstaff in Wizard City Library", bounds: CGRect(x: 0.2, y: 0.9, width: 0.6, height: 0.04))])
        let decision = planner.plan(frame: f, configuration: config, logState: state(planning: false), now: time)
        XCTAssertNil(decision.action); XCTAssertTrue(decision.summary.contains("manual"))
    }
    func testActualCapturedHandAndTopEdgeEnemyGeometry() throws {
        // Normalized geometry from the provided Wizard101 screenshot fixture.
        let actualCard = CGRect(x: 0.4481, y: 0.4406, width: 0.0491, height: 0.1165)
        let actualEnemy = CGRect(x: 0.0959, y: 0.0288, width: 0.0597, height: 0.0187)
        let lines = [text("LOST SOUL", bounds: actualEnemy),
                     text("55/55", bounds: CGRect(x: 0.096, y: 0.049, width: 0.038, height: 0.021)),
                     text("LOST SOUL", bounds: CGRect(x: 0.221, y: 0.121, width: 0.090, height: 0.03)),
                     text("PASS", bounds: CGRect(x: 0.3167, y: 0.6, width: 0.0513, height: 0.0288))]
        var planner = NativePlanner()
        let first = try action(&planner, frame: frame(cards: [card("Thunder Snake", bounds: actualCard)], lines: lines))
        XCTAssertEqual(first.normalizedBounds, actualCard)
        let removedHealth = frame(cards: [card("Thunder Snake", bounds: actualCard)], lines: lines.filter { $0.text != "55/55" })
        XCTAssertFalse(planner.validate(action: first, in: removedHealth, logState: state(), now: time))
        planner.didExecute(first, at: time)
        let second = try action(&planner, frame: frame(cards: [card("Thunder Snake", bounds: actualCard)], lines: lines, elapsed: 0.2), elapsed: 0.2)
        XCTAssertEqual(second.kind, .selectEnemy); XCTAssertEqual(second.normalizedBounds, actualEnemy)
        let stillMissing = frame(cards: [card("Thunder Snake", bounds: actualCard)],
                                 lines: lines.filter { $0.text != "55/55" }, elapsed: 0.3)
        XCTAssertFalse(planner.validate(action: second, in: stillMissing, logState: state(), now: time.addingTimeInterval(0.3)))
    }
    func testUncertainDeliveryCannotRepeatAfterStopAndRestart() throws {
        var planner = NativePlanner(); let first = try action(&planner)
        planner.didFail(first); planner.reset()
        XCTAssertNil(planner.plan(frame: frame(), configuration: .init(), logState: state(), now: time).action)
        XCTAssertNotNil(planner.plan(frame: frame(), configuration: .init(), logState: state(round: 2), now: time).action)
    }
    func testAnyDamagePreservesObservedHandOrderRatherThanHardcodingASchool() throws {
        var planner = NativePlanner()
        let first = try action(&planner, frame: frame(cards: [card("Frost Beetle"), card("Thunder Snake")]))
        XCTAssertEqual(first.label, "Frost Beetle")
    }

}
