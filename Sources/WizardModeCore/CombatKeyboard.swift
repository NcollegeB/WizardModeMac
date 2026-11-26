// SPDX-License-Identifier: GPL-3.0-only
import CoreGraphics
import Foundation

public struct CombatKeyboardSnapshot {
    public let frame: WizardFrame
    public let logState: GameLogState
    public init(frame: WizardFrame, logState: GameLogState) {
        self.frame = frame; self.logState = logState
    }
}

public struct CombatKeyboardUpdate {
    public let summary: String
    public let sentKey: OfficialKeyAction?
    /// True only once the ordinary local duel log records a new Cast Spell move.
    public let acceptedCast: Bool
    public let waitingForObservation: Bool
}

/// One observed step at a time, retaining its turn reservation across Stop/Start.
/// The native planner supplies the Deimos rule intent; this coordinator supplies
/// keyboard focus/acknowledgement sequencing. A queued key is never a cast receipt.
@MainActor
public final class CombatKeyboard {
    private enum Stage { case seeking, navigation, targeting, targetNavigation, done, blocked }
    private struct Turn: Equatable {
        let window: WizardWindow
        let duel: String
        let round: Int
        let zone: String
    }
    private let performKey: (OfficialKeyAction, WizardWindow, OfficialKeyEvidence) async throws -> OfficialKeyReceipt
    private let stopKeys: () async throws -> Void
    private let clock: () -> Date
    private var turn: Turn?
    private var stage = Stage.seeking
    private var blockedReason = ""
    private var busy = false
    private var generation = 0
    private var sentAnyKey = false
    private var navigationCount = 0
    private var keyboardFocusProven = false
    private var lastFocus: WizardCardFocus?
    private var focusFrames = 0
    private var lastFocusTime: Date?
    private var navigationFrom: WizardCardFocus?
    private var sentAt: Date?
    private var selectedSpell: String?
    private var selectedEnemy: String?
    private var targetModeFrames = 0
    private var lastTargetModeAt: Date?
    private var baselineCasts = 0
    private var lastObservedAt: Date?
    private let responseTimeout: TimeInterval = 5
    private let observationGap: TimeInterval = 2.5

    public init() {
        performKey = { action, window, evidence in
            try await OfficialWindowKeys.shared.perform(action, in: window, evidence: evidence)
        }
        stopKeys = { try await OfficialWindowKeys.shared.stop() }
        clock = Date.init
    }

    init(performKey: @escaping (OfficialKeyAction, WizardWindow, OfficialKeyEvidence) async throws -> OfficialKeyReceipt,
         stopKeys: @escaping () async throws -> Void, clock: @escaping () -> Date = Date.init) {
        self.performKey = performKey; self.stopKeys = stopKeys; self.clock = clock
    }

    /// The caller supplies an independent fresh capture and current local log in refresh.
    /// This method sends at most one fixed key and never polls or navigates blindly.
    public func advance(frame: WizardFrame, logState: GameLogState,
                        configuration: PlannerConfiguration,
                        refresh: () async throws -> CombatKeyboardSnapshot,
                        now: Date = Date()) async throws -> CombatKeyboardUpdate {
        guard !busy else { return update("A combat key is still finishing.") }
        guard configuration.combatEnabled else { return update("Combat is disabled.") }
        guard fresh(frame, now: now), logState.inWizardCity else {
            clearFocusProof()
            return update("Waiting for a fresh Wizard City combat image.")
        }
        guard let duel = logState.duel else { return update("Waiting for a local duel.") }
        if let previous = turn, previous.window.pid == frame.window.pid, previous.duel == duel,
           logState.roundGeneration < previous.round {
            return block("The local turn counter regressed; waiting for a new duel observation.")
        }
        let current = Turn(window: frame.window, duel: duel, round: logState.roundGeneration, zone: logState.zone ?? "")
        if let previous = turn, previous.window.pid == current.window.pid,
           previous.duel == current.duel, previous.round == current.round {
            guard previous == current else { return block("The combat window or zone changed within this turn.") }
        } else { begin(current) }
        if let previous = lastObservedAt, frame.capturedAt <= previous {
            return update("Waiting for an independent combat observation.")
        }
        lastObservedAt = frame.capturedAt
        if (stage == .targeting || stage == .targetNavigation),
           logState.acceptedCasts > baselineCasts, logState.selection == "Cast Spell" {
            stage = .done
            return update("The local duel recorded a new Cast Spell move.", accepted: true, waiting: false)
        }
        if stage == .done { return update("A move was accepted; waiting for the next turn.") }
        if stage == .blocked { return update(blockedReason, waiting: false) }
        guard logState.planning else { return update("Waiting for the local planning phase.") }
        if logState.selection != nil {
            return block("A move is already selected. No keyboard action will replace it.")
        }
        if stage == .targeting || stage == .targetNavigation {
            if let sentAt, now.timeIntervalSince(sentAt) > responseTimeout {
                return block("Spell selection was not acknowledged. This turn will not be retried.")
            }
            if WindowVision.hasOverlay(frame.lines) {
                return block("Another menu opened after spell selection; this turn will not be retried.")
            }
            if stage == .targetNavigation {
                return update("Sent one target-navigation key; waiting for proven enemy focus or local Cast Spell acknowledgement.")
            }
            // The game's explicit player-target prompt proves the selection phase,
            // not a focused entity. One noncommitting Up can request target focus.
            // Team/generic prompts never authorize this single-enemy branch.
            guard targetCandidate(frame) else {
                targetModeFrames = 0; lastTargetModeAt = nil
                return update("Select was sent for \(selectedSpell ?? "the card"); waiting for the visible player-target prompt.")
            }
            if let previous = lastTargetModeAt {
                let interval = frame.capturedAt.timeIntervalSince(previous)
                guard interval >= 0.15 else { return update("Waiting for another target-phase observation.") }
                targetModeFrames = interval <= observationGap ? min(2, targetModeFrames + 1) : 1
            } else { targetModeFrames = 1 }
            lastTargetModeAt = frame.capturedAt
            guard targetModeFrames >= 2 else { return update("Confirming the visible player-target phase (1/2).") }
            return try await navigateToTarget(frame: frame, current: current, refresh: refresh)
        }

        guard permittedScreen(frame, state: logState, configuration: configuration) else {
            if sentAnyKey { return block("The combat view changed; this turn will not be retried.") }
            return update("Waiting for one clear enemy, the planning controls and an unobstructed hand.")
        }
        if stage == .seeking, keyboardFocusProven, let previous = lastFocus,
           frame.focusedCard.map({ !sameFocus(previous, $0) }) ?? true {
            clearFocusProof()
        }
        observeFocus(frame)
        if stage == .navigation {
            if let sentAt, now.timeIntervalSince(sentAt) > responseTimeout {
                return block("Keyboard focus did not change clearly; this turn will not be retried.")
            }
            let changed = frame.focusedCard.map { focus in
                navigationFrom.map { !sameFocus($0, focus) } ?? true
            } ?? false
            guard changed && focusFrames >= 2 else {
                return update("Waiting for two consistent views of the changed card focus.")
            }
            stage = .seeking
            keyboardFocusProven = true
        }
        guard let intent = intendedCard(frame, state: logState, configuration: configuration, now: now) else {
            return update("No supported playable attack has a visible single enemy.")
        }
        let focus = frame.focusedCard
        let key: OfficialKeyAction
        let evidenceContext: OfficialKeyEvidence.Context
        if !keyboardFocusProven {
            // Enlargement alone can be mouse hover. Establish a causal keyboard
            // response before the first Select of each turn, even if a card looks focused.
            key = .focusNext; evidenceContext = .combatPlanning
        } else if let focus, focus.isPlayable, sameLabel(focus.name, intent.label), validFocus(focus) {
            guard focusFrames >= 2 else { return update("Confirming the playable \(focus.name) focus (\(focusFrames)/2).") }
            key = .selectFocused; evidenceContext = .focusedSpell
        } else {
            guard navigationCount < 8 else { return block("Card navigation reached its bounded limit for this turn.") }
            if let focus, validFocus(focus) {
                guard focusFrames >= 2 else { return update("Confirming the current card focus before navigation.") }
                let x = focus.candidateBounds.map(\.midX).reduce(0, +) / CGFloat(focus.candidateBounds.count)
                key = intent.normalizedBounds.midX < x ? .focusPrevious : .focusNext
            } else {
                // One ordinary navigation key may reveal focus; no Select is sent
                // unless the game then supplies two stable typed focus observations.
                key = .focusNext
            }
            evidenceContext = .combatPlanning
        }

        busy = true
        let token = generation
        defer { busy = false }
        do {
            let observed = try await refresh()
            try Task.checkCancellation()
            guard token == generation else { throw CancellationError() }
            let currentTime = clock()
            guard sameTurn(observed, current), fresh(observed.frame, now: currentTime),
                  observed.frame.capturedAt >= frame.capturedAt,
                  permittedScreen(observed.frame, state: observed.logState, configuration: configuration),
                  observed.logState.selection == nil,
                  let freshIntent = intendedCard(observed.frame, state: observed.logState, configuration: configuration, now: currentTime),
                  sameLabel(freshIntent.label, intent.label) else {
                return block("Combat changed during final verification; no key was sent.")
            }
            if let focus {
                guard let currentFocus = observed.frame.focusedCard, sameFocus(focus, currentFocus) else {
                    clearFocusProof()
                    lastObservedAt = observed.frame.capturedAt
                    return update("Card focus changed during verification; observing again.")
                }
            } else if observed.frame.focusedCard != nil {
                clearFocusProof()
                lastObservedAt = observed.frame.capturedAt
                return update("Card focus appeared during verification; observing before navigation.")
            }
            if key == .selectFocused {
                guard let confirmed = observed.frame.focusedCard, confirmed.isPlayable,
                      validFocus(confirmed), sameLabel(confirmed.name, intent.label) else {
                    return block("The focused attack is no longer clearly playable.")
                }
                selectedSpell = confirmed.name
                selectedEnemy = observed.frame.enemyNameplates.first?.text
                targetModeFrames = 0; lastTargetModeAt = nil
                baselineCasts = observed.logState.acceptedCasts
                stage = .targeting
            } else {
                navigationFrom = observed.frame.focusedCard
                navigationCount += 1
                stage = .navigation
            }
            sentAnyKey = true
            lastFocus = nil; focusFrames = 0; lastFocusTime = nil
            let evidence = OfficialKeyEvidence(frame: observed.frame, context: evidenceContext, label: intent.label)
            let receipt = try await performKey(key, observed.frame.window, evidence)
            guard receipt.action == key, receipt.keyDownQueued, receipt.keyUpQueued,
                  !receipt.cancelled, !receipt.targetChanged, !receipt.gameEffectConfirmed,
                  !key.usesModifier || (receipt.modifierDownQueued && receipt.modifierUpQueued) else {
                return block("The key was not fully acknowledged; this turn will not be retried.")
            }
            guard token == generation else { throw CancellationError() }
            try Task.checkCancellation()
            sentAt = clock()
            return update(key == .selectFocused ? "Sent Select for \(intent.label); waiting for game evidence."
                          : "Sent one card-navigation key; waiting for visible focus.", sent: key)
        } catch {
            stage = .blocked
            blockedReason = "Combat input stopped: " + error.localizedDescription
            throw error
        }
    }

    private func targetCandidate(_ frame: WizardFrame) -> Bool {
        guard frame.targetMode == .players, !WindowVision.hasOverlay(frame.lines),
              frame.enemyNameplates.count == 1, let enemy = frame.enemyNameplates.first,
              let expected = selectedEnemy else { return false }
        return sameLabel(enemy.text, expected)
    }

    private func navigateToTarget(frame: WizardFrame, current: Turn,
                                  refresh: () async throws -> CombatKeyboardSnapshot) async throws -> CombatKeyboardUpdate {
        busy = true
        let token = generation
        defer { busy = false }
        do {
            let observed = try await refresh()
            try Task.checkCancellation()
            guard token == generation else { throw CancellationError() }
            guard sameTurn(observed, current), fresh(observed.frame, now: clock()),
                  observed.frame.capturedAt >= frame.capturedAt, observed.logState.selection == nil,
                  targetCandidate(observed.frame) else {
                return block("The target-selection view changed during verification; no target key was sent.")
            }
            stage = .targetNavigation
            targetModeFrames = 0; lastTargetModeAt = nil
            let evidence = OfficialKeyEvidence(frame: observed.frame, context: .combatPlanning,
                                               label: selectedEnemy ?? "")
            let receipt = try await performKey(.focusAbove, observed.frame.window, evidence)
            guard receipt.action == .focusAbove, receipt.keyDownQueued, receipt.keyUpQueued,
                  receipt.modifierDownQueued, receipt.modifierUpQueued,
                  !receipt.cancelled, !receipt.targetChanged, !receipt.gameEffectConfirmed else {
                return block("Target navigation was not fully acknowledged; this turn will not be retried.")
            }
            guard token == generation else { throw CancellationError() }
            try Task.checkCancellation()
            sentAt = clock()
            return update("Sent one Up navigation key in the player-target phase; waiting for visible target focus.", sent: .focusAbove)
        } catch {
            stage = .blocked; blockedReason = "Target navigation stopped: " + error.localizedDescription
            throw error
        }
    }

    public func stop() async throws {
        generation += 1
        if sentAnyKey {
            stage = .blocked; blockedReason = "This turn was interrupted; it will not be retried."
        }
        lastFocus = nil; focusFrames = 0; lastFocusTime = nil
        try await stopKeys()
    }

    private func begin(_ current: Turn) {
        turn = current; stage = .seeking; sentAnyKey = false; navigationCount = 0; keyboardFocusProven = false
        lastFocus = nil; focusFrames = 0; lastFocusTime = nil; navigationFrom = nil
        sentAt = nil; selectedSpell = nil; selectedEnemy = nil; lastObservedAt = nil
        targetModeFrames = 0; lastTargetModeAt = nil
        baselineCasts = 0; blockedReason = ""
    }
    private func sameTurn(_ snapshot: CombatKeyboardSnapshot, _ expected: Turn) -> Bool {
        snapshot.frame.window == expected.window && snapshot.logState.duel == expected.duel
            && snapshot.logState.roundGeneration == expected.round && snapshot.logState.planning
            && snapshot.logState.inWizardCity && snapshot.logState.zone == expected.zone
    }
    private func fresh(_ frame: WizardFrame, now: Date) -> Bool {
        (0...1.5).contains(now.timeIntervalSince(frame.capturedAt)) && frame.window.isOnScreen
            && frame.pixelWidth > 0 && frame.pixelHeight > 0
    }
    private func permittedScreen(_ frame: WizardFrame, state: GameLogState,
                                 configuration: PlannerConfiguration) -> Bool {
        guard !WindowVision.hasOverlay(frame.lines), frame.targetMode == nil,
              frame.enemyNameplates.count == 1, let enemy = frame.enemyNameplates.first,
              sameLabel(enemy.text, configuration.enemyName),
              frame.lines.filter({ $0.confidence >= 0.85 && normalized($0.text) == "pass" && $0.bounds.midY > 0.4 }).count == 1
        else { return false }
        return true
    }
    private func intendedCard(_ frame: WizardFrame, state: GameLogState,
                              configuration: PlannerConfiguration, now: Date) -> PlannedAction? {
        // Preserve the ported Deimos category priorities. Within the ordinary
        // damage priority, an already focused equivalent attack avoids extra keys.
        var seen = Set<String>()
        var cards = frame.cards.filter { $0.isPlayable == true }
        if let focus = frame.focusedCard, focus.isPlayable {
            cards.sort { sameLabel($0.name, focus.name) && !sameLabel($1.name, focus.name) }
        }
        cards = cards.filter { seen.insert(normalized($0.name)).inserted }
        let view = WizardFrame(window: frame.window, capturedAt: frame.capturedAt,
            pixelWidth: frame.pixelWidth, pixelHeight: frame.pixelHeight, lines: frame.lines,
            cards: cards, questArrow: frame.questArrow, focusedCard: frame.focusedCard)
        var config = configuration
        config.cardRules = config.cardRules.filter { $0.category == .damage }
        config.dialogueEnabled = false
        var planner = NativePlanner()
        let intent = planner.plan(frame: view, configuration: config, logState: state, now: now).action
        return intent?.kind == .selectCard ? intent : nil
    }
    private func observeFocus(_ frame: WizardFrame) {
        guard let focus = frame.focusedCard, validFocus(focus) else {
            lastFocus = nil; focusFrames = 0; lastFocusTime = frame.capturedAt; return
        }
        if let time = lastFocusTime, frame.capturedAt.timeIntervalSince(time) < 0.15 { return }
        if let previous = lastFocus, sameFocus(previous, focus),
           lastFocusTime.map({ frame.capturedAt.timeIntervalSince($0) <= observationGap }) == true {
            focusFrames = min(2, focusFrames + 1)
        } else { focusFrames = 1 }
        lastFocus = focus; lastFocusTime = frame.capturedAt
    }
    private func clearFocusProof() {
        lastFocus = nil; focusFrames = 0; lastFocusTime = nil; keyboardFocusProven = false
        targetModeFrames = 0; lastTargetModeAt = nil
    }
    private func validFocus(_ focus: WizardCardFocus) -> Bool {
        !focus.candidateBounds.isEmpty && focus.candidateBounds.count <= 2
            && focus.candidateBounds.allSatisfy { box in
                [box.minX, box.minY, box.width, box.height].allSatisfy(\.isFinite)
                    && box.minX >= 0 && box.maxX <= 1 && box.minY >= 0.1 && box.maxY <= 0.95
                    && box.width >= 0.025 && box.height >= 0.05
            }
    }
    private func sameFocus(_ lhs: WizardCardFocus, _ rhs: WizardCardFocus) -> Bool {
        sameLabel(lhs.name, rhs.name) && lhs.isPlayable == rhs.isPlayable
            && lhs.candidateBounds.count == rhs.candidateBounds.count
            && zip(lhs.candidateBounds, rhs.candidateBounds).allSatisfy { a, b in
                abs(a.midX - b.midX) <= 0.012 && abs(a.midY - b.midY) <= 0.012
                    && abs(a.width - b.width) <= 0.015 && abs(a.height - b.height) <= 0.015
            }
    }
    private func normalized(_ value: String) -> String {
        value.split(whereSeparator: \.isWhitespace).joined(separator: " ").lowercased()
    }
    private func sameLabel(_ a: String, _ b: String) -> Bool { normalized(a) == normalized(b) }
    private func block(_ reason: String) -> CombatKeyboardUpdate {
        stage = .blocked; blockedReason = reason
        return update(reason, waiting: false)
    }
    private func update(_ summary: String, sent: OfficialKeyAction? = nil,
                        accepted: Bool = false, waiting: Bool = true) -> CombatKeyboardUpdate {
        .init(summary: summary, sentKey: sent, acceptedCast: accepted, waitingForObservation: waiting)
    }
}
