// SPDX-License-Identifier: GPL-3.0-only
// Portable rule ordering adapted from Deimos-Wizard101, commit
// 99194d7d053b011f2db36bcc2d2bf6635acb7d7e:
//   src/config_combat.py: default_config
//   libs/wizsprinter/wizwalker/extensions/wizsprinter/combat_backends/combat_api.py:
//     SpellType, TargetType, Condition, MoveConfig
//   src/questing.py: Quester.auto_quest_solo (observable talk/enter distinction)
//   Deimos.py: main.dialogue_loop (decline side quests unless enabled)
// The complete original default rule text is Upstream/Deimos/default-combat.txt.
// This port consumes visible evidence and the ordinary local game log only.
// It intentionally omits metadata-dependent enchant/Willcast chains and navigation.
import Foundation
import CoreGraphics

public enum CombatSpellCategory: String, Codable, CaseIterable {
    case damage, areaDamage, blade, trap, aura, global, heal
}

public struct CombatCardRule: Equatable {
    public let label: String
    public let category: CombatSpellCategory
    public init(label: String, category: CombatSpellCategory) {
        self.label = label; self.category = category
    }
    /// Visually identified basic attack names, not a claim about pip cost.
    /// Each still requires fresh, explicitly playable card evidence from vision.
    public static let basicAttacks: [CombatCardRule] = [
        "Thunder Snake", "Frost Beetle", "Scarab", "Fire Cat", "Blood Bat", "Imp", "Dark Sprite"
    ].map { CombatCardRule(label: $0, category: .damage) }
}

/// The portable suffix of Deimos's default priorities, in original order.
/// Enchantment combinations and pet actions require unavailable metadata and are
/// not silently treated as ordinary cards. Explicit visual rules may add spells.
public enum DeimosCombatPriority: String, CaseIterable {
    case bladeSelf, trapBoss, trapEnemy, aura, global, areaDamage
    case damageBoss, damageEnemy, damageEnemies, healSelfBelowQuarter
    public static let ordered: [DeimosCombatPriority] = [
        .bladeSelf, .trapBoss, .trapEnemy, .aura, .global, .areaDamage,
        .damageBoss, .damageEnemy, .damageEnemies, .healSelfBelowQuarter
    ]
}

public struct PlannerConfiguration {
    public var combatEnabled: Bool
    public var dialogueEnabled: Bool
    public var acceptSideQuests: Bool
    public var enemyName: String
    public var bossName: String?
    public var selfName: String?
    public var healthFraction: Double?
    public var cardRules: [CombatCardRule]
    public var maximumObservationAge: TimeInterval
    public init(combatEnabled: Bool = true, dialogueEnabled: Bool = false,
                acceptSideQuests: Bool = false, enemyName: String = "Lost Soul",
                bossName: String? = nil, selfName: String? = nil,
                healthFraction: Double? = nil,
                cardRules: [CombatCardRule] = CombatCardRule.basicAttacks,
                maximumObservationAge: TimeInterval = 1.5) {
        self.combatEnabled = combatEnabled; self.dialogueEnabled = dialogueEnabled
        self.acceptSideQuests = acceptSideQuests; self.enemyName = enemyName
        self.bossName = bossName; self.selfName = selfName; self.healthFraction = healthFraction
        self.cardRules = cardRules; self.maximumObservationAge = maximumObservationAge
    }
}

public enum PlannedActionKind: String {
    case selectCard, selectEnemy, selectSelf, advanceDialogue, declineQuest, acceptQuest
}

public struct PlannedAction: Equatable {
    public let id: UUID
    public let kind: PlannedActionKind
    public let label: String
    public let normalizedBounds: CGRect
    public var normalizedPoint: CGPoint { CGPoint(x: normalizedBounds.midX, y: normalizedBounds.midY) }
    public let windowID: CGWindowID
    public let capturedAt: Date
    fileprivate let windowBounds: CGRect
    fileprivate let phase: String?
    fileprivate let nextTarget: String?
    fileprivate let targetSelf: Bool
    fileprivate let dialogueFingerprint: String?
}

public struct PlannerDecision {
    public let summary: String
    public let action: PlannedAction?
    public init(summary: String, action: PlannedAction? = nil) {
        self.summary = summary; self.action = action
    }
}

/// A decision engine, not an input driver. The caller must validate against a
/// newly captured frame immediately before input, and acknowledge only successful
/// input with didExecute. Every card/target step has independent visible evidence.
public struct NativePlanner {
    private struct PendingTarget {
        let label: String
        let isSelf: Bool
        let phase: String
        let since: Date
    }
    private var windowID: CGWindowID?
    private var proposal: PlannedAction?
    private var pendingTarget: PendingTarget?
    private var committedPhase: String?
    private var lastDialogueFingerprint: String?
    private var observationAge: TimeInterval = 1.5

    public init() {}

    /// Stopping abandons an incomplete target, but never retries a card already
    /// selected in the same turn. A different window resets the session in plan().
    public mutating func reset() {
        if let pendingTarget { committedPhase = pendingTarget.phase }
        pendingTarget = nil; proposal = nil
    }

    public mutating func plan(frame: WizardFrame, configuration: PlannerConfiguration,
                              logState: GameLogState? = nil, now: Date = Date()) -> PlannerDecision {
        proposal = nil
        observationAge = min(max(configuration.maximumObservationAge, 0.1), 3)
        if windowID != frame.window.id {
            windowID = frame.window.id; pendingTarget = nil; committedPhase = nil
            lastDialogueFingerprint = nil
        }
        guard fresh(frame, now: now) else { return hold("Waiting for a fresh view of the selected game window.") }
        guard !hasBlockingMenu(frame) else { return hold("A shop, queue, travel, or confirmation menu is open. No action planned.") }
        guard logState?.inWizardCity == true else { return hold("Wizard City has not been confirmed in the local game log.") }

        if logState?.planning == true || !frame.cards.isEmpty {
            guard configuration.combatEnabled else { return hold("Combat planning is disabled.") }
            guard let log = logState, log.planning, let phase = phaseKey(log),
                  uniqueLine("Pass", in: frame, lowerHalf: true) != nil
            else { return hold("Waiting for a confirmed local planning phase and visible Pass control.") }
            if log.selection != nil {
                committedPhase = phase; pendingTarget = nil
                return hold("A move is already selected. Waiting for the next turn.")
            }
            if committedPhase == phase { return hold("This turn was already attempted. Waiting for the game's next turn; no repeated clicks.") }
            if let pending = pendingTarget {
                guard pending.phase == phase else {
                    pendingTarget = nil
                    return hold("The turn changed before targeting. Observe the new turn again.")
                }
                guard now.timeIntervalSince(pending.since) >= 0,
                      now.timeIntervalSince(pending.since) <= 3 else {
                    committedPhase = phase; pendingTarget = nil
                    return hold("Targeting was not confirmed in time. This turn will not be retried.")
                }
                guard let target = uniqueLine(pending.label, in: frame, targetSelf: pending.isSelf) else {
                    return hold("Waiting for one clearly visible target named \(pending.label).")
                }
                return propose(kind: pending.isSelf ? .selectSelf : .selectEnemy, label: target.text,
                               bounds: target.bounds, frame: frame, phase: phase,
                               summary: "Select \(target.text) for the previously selected card.")
            }
            guard !configuration.enemyName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return hold("Set the visible enemy name before planning combat.")
            }
            let playable = frame.cards.filter { $0.isPlayable == true && validCardBounds($0.bounds) }
            guard !playable.isEmpty else { return hold("No card is confidently visible as playable. Gray or uncertain cards are skipped.") }
            for priority in DeimosCombatPriority.ordered {
                guard let choice = choice(for: priority, configuration: configuration, frame: frame) else { continue }
                // Like Deimos's first matching castable card, preserve observed
                // hand order within a rule; do not invent a preference for a school.
                for card in playable {
                    let rules = configuration.cardRules.filter { normalized($0.label) == normalized(card.name) }
                    guard rules.count == 1, rules.first?.category == choice.category,
                          playable.filter({ normalized($0.name) == normalized(card.name) }).count == 1 else { continue }
                    return propose(kind: .selectCard, label: card.name, bounds: card.bounds,
                                   frame: frame, phase: phase, nextTarget: choice.target,
                                   targetSelf: choice.isSelf,
                                   summary: "Deimos priority \(priority.rawValue): select \(card.name)\(choice.target.map { " for " + $0 } ?? "").")
                }
            }
            return hold("No supported, playable spell has an unambiguous visible target.")
        }

        pendingTarget = nil
        if configuration.dialogueEnabled, let decision = dialogue(frame, configuration: configuration) { return decision }
        if let objective = frame.lines.first(where: {
            $0.confidence >= 0.85 && $0.bounds.midY > 0.55
            && (normalized($0.text).hasPrefix("talk to ") || normalized($0.text).hasPrefix("defeat ") || normalized($0.text).hasPrefix("collect "))
        }) {
            return hold("Objective: \(objective.text). Walking and travel require manual control; visible dialogue can be assisted.")
        }
        return hold("Observing. No supported combat or dialogue action is visible.")
    }

    /// An input proposal is invalidated by another proposal, old capture, window
    /// changes, a changed local turn, a selected move, menus, or moved/disabled UI.
    public func validate(action: PlannedAction, in frame: WizardFrame,
                         logState: GameLogState? = nil, now: Date = Date()) -> Bool {
        guard proposal?.id == action.id, frame.window.id == action.windowID,
              frame.window.frame == action.windowBounds,
              frame.capturedAt >= action.capturedAt, fresh(frame, now: now),
              now.timeIntervalSince(action.capturedAt) <= observationAge,
              logState?.inWizardCity == true, !hasBlockingMenu(frame) else { return false }
        if let phase = action.phase {
            guard let log = logState, log.planning, log.selection == nil, phaseKey(log) == phase,
                  uniqueLine("Pass", in: frame, lowerHalf: true) != nil else { return false }
        }
        if action.kind == .selectCard {
            let matches = frame.cards.filter {
                normalized($0.name) == normalized(action.label) && $0.isPlayable == true
                && validCardBounds($0.bounds) && nearby($0.bounds, action.normalizedBounds)
            }
            if let target = action.nextTarget,
               uniqueLine(target, in: frame, targetSelf: action.targetSelf) == nil { return false }
            return matches.count == 1
        }
        if action.kind == .selectEnemy {
            guard let plate = uniqueLine(action.label, in: frame, targetSelf: false) else { return false }
            return nearby(plate.bounds, action.normalizedBounds)
        }
        let matches = frame.lines.filter {
            $0.confidence >= 0.85 && normalized($0.text) == normalized(action.label)
            && validBounds($0.bounds) && nearby($0.bounds, action.normalizedBounds)
        }
        return matches.count == 1
    }

    public mutating func didExecute(_ action: PlannedAction, at date: Date = Date()) {
        guard proposal?.id == action.id else { return }
        proposal = nil
        if let phase = action.phase {
            if action.kind == .selectCard, let target = action.nextTarget {
                pendingTarget = PendingTarget(label: target, isSelf: action.targetSelf, phase: phase, since: date)
            } else {
                committedPhase = phase; pendingTarget = nil
            }
        } else {
            lastDialogueFingerprint = action.dialogueFingerprint
        }
    }

    /// A delivery error may occur after an application already received a press.
    /// Reserve that turn/panel instead of automatically repeating an uncertain action.
    public mutating func didFail(_ action: PlannedAction) {
        guard proposal?.id == action.id else { return }
        if let phase = action.phase { committedPhase = phase; pendingTarget = nil }
        else { lastDialogueFingerprint = action.dialogueFingerprint }
        proposal = nil
    }

    private struct Choice { let category: CombatSpellCategory; let target: String?; let isSelf: Bool }
    private func choice(for priority: DeimosCombatPriority, configuration c: PlannerConfiguration,
                        frame: WizardFrame) -> Choice? {
        func target(_ label: String?, category: CombatSpellCategory, selfTarget: Bool = false) -> Choice? {
            guard let label, uniqueLine(label, in: frame, targetSelf: selfTarget) != nil else { return nil }
            return Choice(category: category, target: label, isSelf: selfTarget)
        }
        switch priority {
        case .bladeSelf: return target(c.selfName, category: .blade, selfTarget: true)
        case .trapBoss: return target(c.bossName, category: .trap)
        case .trapEnemy: return target(c.enemyName, category: .trap)
        case .aura: return Choice(category: .aura, target: nil, isSelf: true)
        case .global: return Choice(category: .global, target: nil, isSelf: false)
        case .areaDamage: return Choice(category: .areaDamage, target: nil, isSelf: false)
        case .damageBoss: return target(c.bossName, category: .damage)
        case .damageEnemy: return target(c.enemyName, category: .damage)
        case .damageEnemies:
            // Multiple target selection is not portable from OCR evidence yet.
            return nil
        case .healSelfBelowQuarter:
            guard let health = c.healthFraction, health.isFinite, health >= 0, health < 0.25 else { return nil }
            return target(c.selfName, category: .heal, selfTarget: true)
        }
    }

    private mutating func dialogue(_ frame: WizardFrame, configuration: PlannerConfiguration) -> PlannerDecision? {
        let lowerLines = frame.lines.filter { $0.bounds.midY > 0.4 && $0.confidence >= 0.85 }
        // Button text alone is insufficient: also require visible dialogue prose.
        guard lowerLines.contains(where: { $0.text.count >= 35 }) else { return nil }
        let fingerprint = lowerLines.map { normalized($0.text) }.sorted().joined(separator: "|")
        guard fingerprint != lastDialogueFingerprint else { return hold("Waiting for the dialogue to change; no repeated advance.") }
        if let decline = uniqueLine("Decline", in: frame, lowerHalf: true) {
            if configuration.acceptSideQuests {
                guard let accept = uniqueLine("Accept", in: frame, lowerHalf: true) else { return hold("The quest offer is ambiguous.") }
                return propose(kind: .acceptQuest, label: accept.text, bounds: accept.bounds,
                               frame: frame, dialogueFingerprint: fingerprint, summary: "Accept the visible quest offer.")
            }
            return propose(kind: .declineQuest, label: decline.text, bounds: decline.bounds,
                           frame: frame, dialogueFingerprint: fingerprint, summary: "Decline the visible optional quest offer.")
        }
        let advances = ["More", "Next", "Continue"].compactMap { uniqueLine($0, in: frame, lowerHalf: true) }
        guard advances.count == 1, let button = advances.first else { return nil }
        return propose(kind: .advanceDialogue, label: button.text, bounds: button.bounds,
                       frame: frame, dialogueFingerprint: fingerprint, summary: "Advance the visible NPC dialogue.")
    }

    private mutating func propose(kind: PlannedActionKind, label: String, bounds: CGRect,
                                  frame: WizardFrame, phase: String? = nil,
                                  nextTarget: String? = nil, targetSelf: Bool = false,
                                  dialogueFingerprint: String? = nil, summary: String) -> PlannerDecision {
        let action = PlannedAction(id: UUID(), kind: kind, label: label, normalizedBounds: bounds,
                                   windowID: frame.window.id, capturedAt: frame.capturedAt,
                                   windowBounds: frame.window.frame, phase: phase,
                                   nextTarget: nextTarget, targetSelf: targetSelf,
                                   dialogueFingerprint: dialogueFingerprint)
        proposal = action
        return PlannerDecision(summary: summary, action: action)
    }
    private func hold(_ summary: String) -> PlannerDecision { PlannerDecision(summary: summary) }
    private func phaseKey(_ state: GameLogState) -> String? {
        state.duel.map { "\($0):\(state.roundGeneration)" }
    }
    private func fresh(_ frame: WizardFrame, now: Date) -> Bool {
        let age = now.timeIntervalSince(frame.capturedAt)
        return age >= -0.25 && age <= observationAge && frame.pixelWidth > 0 && frame.pixelHeight > 0
    }
    private func normalized(_ text: String) -> String {
        text.split(whereSeparator: \.isWhitespace).joined(separator: " ").lowercased()
    }
    private func validBounds(_ b: CGRect) -> Bool {
        [b.minX, b.minY, b.width, b.height].allSatisfy(\.isFinite)
        && b.minX >= 0 && b.minY >= 0 && b.maxX <= 1 && b.maxY <= 1 && b.width > 0 && b.height > 0
    }
    private func validCardBounds(_ b: CGRect) -> Bool {
        validBounds(b) && b.midY >= 0.2 && b.midY <= 0.9 && b.width >= 0.025 && b.width <= 0.3 && b.height <= 0.6
    }
    private func nearby(_ a: CGRect, _ b: CGRect) -> Bool {
        abs(a.midX - b.midX) < 0.01 && abs(a.midY - b.midY) < 0.01
        && abs(a.width - b.width) < 0.02 && abs(a.height - b.height) < 0.02
    }
    private func uniqueLine(_ label: String, in frame: WizardFrame,
                            lowerHalf: Bool = false, targetSelf: Bool? = nil) -> WizardTextLine? {
        let observed = targetSelf == false ? frame.enemyNameplates : frame.lines
        let matches = observed.filter {
            $0.confidence >= 0.85 && normalized($0.text) == normalized(label) && validBounds($0.bounds)
            && (!lowerHalf || $0.bounds.midY > 0.4)
            && (targetSelf == nil || (targetSelf == true ? $0.bounds.midY > 0.4 : $0.bounds.midY < 0.72))
        }
        return matches.count == 1 ? matches.first : nil
    }
    private func hasBlockingMenu(_ frame: WizardFrame) -> Bool {
        let labels: Set<String> = ["crown shop", "confirm purchase", "buy now", "team up", "teleport", "select a world", "purchase"]
        return frame.lines.contains { $0.confidence >= 0.85 && labels.contains(normalized($0.text)) }
    }
}
