// SPDX-License-Identifier: GPL-3.0-only
import CoreGraphics
import Foundation

/// Observation-only quest guidance. No route, collision map or arrow-to-key calibration
/// is available, so this component never proposes movement, portals or battle entry.
/// The one supported input is the visible same-NPC Talk prompt after three stable frames.
public struct QuestInteraction: Equatable {
    public let id: UUID
    public let npc: String
    public let objective: String
    public let zone: String
    public let windowID: CGWindowID
    public let capturedAt: Date
    public let normalizedPromptBounds: CGRect
    /// A semantic request; the caller must have a separately verified addressed transport.
    public let key = "x"
    fileprivate let window: WizardWindow
    fileprivate let npcBounds: CGRect
    fileprivate let context: String
}

public enum QuestDistanceTrend: String { case closer, farther, steady, unknown }

public struct QuestGuidance {
    public let summary: String
    public let objective: String?
    public let distance: Int?
    public let distanceTrend: QuestDistanceTrend
    public let consistentFrames: Int
    public let interaction: QuestInteraction?
}

public struct QuestGuide {
    public static let unicornWay = "WizardCity/WC_Streets/WC_Unicorn"

    // Verified from installed public assets on 2026-11-22, not inferred from spelling:
    // Root.wad Locale/en-US/WC-NPCs.lang 00000024 -> Private Connelly;
    // 00000027 -> Ceren Nightchant. ObjectData/WC/WC-ST01-NPC04.xml and
    // WC-ST01-NPC01.xml reference those keys, respectively. Both actor instance
    // names occur in WizardCity-WC_Streets-WC_Unicorn.wad:gamedata.bin.
    // Root.wad Locale/en-US/GUI.lang NPCInteractNoClick says
    // "Press &InputBindings_NPCInteract& to Talk"; NPCInteractText adds a mouse icon.
    private static let unicornNPCs = ["Private Connelly", "Ceren Nightchant"]
    // Skeletal Pirate: Root.wad WizardMobs.lang key 00000330, referenced by
    // ObjectData/WC/Skeleton-Pirate-L01.xml. WizQst1625C9.lang key 00000000
    // explicitly locates the quest's Skeletal Pirates in Unicorn Way.
    // Lost Soul was observed in the local player's logged Unicorn Way duel.
    private static let unicornEnemies = ["Lost Soul", "Skeletal Pirate"]
    private let maxAge: TimeInterval = 1.5
    private var context: String?
    private var lastWindow: WizardWindow?
    private var lastTime: Date?
    private var count = 0
    private var talkCount = 0
    private var lastTalk: TalkEvidence?
    private var distances: [Int] = []
    private var proposal: QuestInteraction?
    private var consumedContext: String?

    public init() {}

    public mutating func observe(frame: WizardFrame, logState: GameLogState?,
                                 arrow: QuestArrowObservation? = nil,
                                 now: Date = Date()) -> QuestGuidance {
        let arrow = arrow ?? frame.questArrow
        guard let state = logState, state.inWizardCity, let zone = state.zone else {
            return hold("Waiting for the game log to confirm Wizard City.")
        }
        guard fresh(frame, now: now) else { return hold("Waiting for a fresh game image.") }
        guard peaceful(frame, state: state) else {
            return hold("Quest guidance is paused during combat or another activity.")
        }
        guard let objective = hudObjective(frame) else {
            return hold("The full tracked objective is not readable; uncover the quest text.")
        }
        if let arrow, !valid(arrow, frame: frame) {
            return hold("Waiting for quest distance from the current game image.")
        }
        let key = "\(frame.window.id)|\(frame.window.pid)|\(zone)|\(normalized(objective.text))"
        // Re-reading one image does not count as another independent observation.
        if context == key, lastWindow == frame.window, let previous = lastTime,
           frame.capturedAt <= previous {
            return result("Waiting for another fresh quest image.", objective: objective.text,
                          distance: arrow?.distance)
        }
        let continuous = context == key && lastWindow == frame.window
            && lastTime.map { frame.capturedAt.timeIntervalSince($0) <= 1.5 } == true
        if !continuous {
            clearEvidence(); context = key; lastWindow = frame.window
        }
        if let previous = lastTime, frame.capturedAt.timeIntervalSince(previous) < 0.15 {
            return result("Waiting for another quest observation.", objective: objective.text,
                          distance: arrow?.distance)
        }
        lastTime = frame.capturedAt
        count = min(3, count + 1)
        if let distance = arrow?.distance {
            distances.append(distance); distances = Array(distances.suffix(3))
        } else { distances.removeAll() }
        let npc = supportedNPC(objective.text, zone: zone)
        let talk = npc.flatMap { talkEvidence(frame, npc: $0) }
        if let talk {
            if let previous = lastTalk, nearby(previous.npc.bounds, talk.npc.bounds),
               nearby(previous.prompt.bounds, talk.prompt.bounds) { talkCount = min(3, talkCount + 1) }
            else { talkCount = 1; proposal = nil }
            lastTalk = talk
        } else { talkCount = 0; lastTalk = nil; proposal = nil }

        guard count >= 3 else {
            return result("Checking the tracked objective (\(count)/3).", objective: objective.text,
                          distance: arrow?.distance)
        }
        if let consumedContext, consumedContext != key { self.consumedContext = nil }
        guard consumedContext != key else {
            return result("Talk was attempted; waiting for dialogue or a new objective.",
                          objective: objective.text, distance: arrow?.distance)
        }
        if let npc, let talk, talkCount >= 3 {
            if let distance = arrow?.distance, distance > 25 {
                proposal = nil
                return result("The Talk prompt and quest distance disagree; waiting.",
                              objective: objective.text, distance: distance)
            }
            if proposal == nil || proposal.map({ now.timeIntervalSince($0.capturedAt) > maxAge }) == true {
                proposal = QuestInteraction(id: UUID(), npc: npc, objective: objective.text,
                    zone: zone, windowID: frame.window.id, capturedAt: frame.capturedAt,
                    normalizedPromptBounds: talk.prompt.bounds, window: frame.window,
                    npcBounds: talk.npc.bounds, context: key)
            }
            return result("\(npc) is in reach; the visible Talk prompt is stable.",
                          objective: objective.text, distance: arrow?.distance, interaction: proposal)
        }
        if let npc {
            return result("Approach \(npc) in Unicorn Way until the Talk prompt appears. "
                          + distanceSummary(arrow?.distance), objective: objective.text,
                          distance: arrow?.distance)
        }
        if zone == Self.unicornWay, let enemy = supportedEnemyObjective(objective.text) {
            return result("The objective names \(enemy) in Unicorn Way. Approach them manually; "
                          + distanceSummary(arrow?.distance), objective: objective.text,
                          distance: arrow?.distance)
        }
        return result("Tracked objective: \(objective.text). Travel for this objective is not automated.",
                      objective: objective.text, distance: arrow?.distance)
    }

    /// Call immediately before any separately supported input. This does not send input.
    public func validate(_ action: QuestInteraction, in frame: WizardFrame,
                         logState: GameLogState?, arrow: QuestArrowObservation? = nil,
                         now: Date = Date()) -> Bool {
        let arrow = arrow ?? frame.questArrow
        guard proposal?.id == action.id, consumedContext != action.context,
              action.window == frame.window, frame.capturedAt >= action.capturedAt,
              now.timeIntervalSince(action.capturedAt) <= maxAge,
              fresh(frame, now: now), let state = logState, state.inWizardCity,
              state.zone == action.zone, peaceful(frame, state: state),
              let objective = hudObjective(frame), normalized(objective.text) == normalized(action.objective),
              supportedNPC(objective.text, zone: action.zone) == action.npc,
              let talk = talkEvidence(frame, npc: action.npc),
              nearby(action.npcBounds, talk.npc.bounds),
              nearby(action.normalizedPromptBounds, talk.prompt.bounds) else { return false }
        if let arrow { return valid(arrow, frame: frame) && arrow.distance <= 25 }
        return true
    }

    /// An uncertain delivery must also be recorded to avoid repeating a possibly received X.
    public mutating func didAttempt(_ action: QuestInteraction) {
        guard proposal?.id == action.id else { return }
        consumedContext = action.context; proposal = nil
    }

    /// Stop clears observations, but cannot erase an already attempted unchanged objective.
    public mutating func reset() { clearEvidence() }

    private struct TalkEvidence { let npc: WizardTextLine; let prompt: WizardTextLine }
    private func fresh(_ frame: WizardFrame, now: Date) -> Bool {
        let age = now.timeIntervalSince(frame.capturedAt)
        return age >= -0.25 && age <= maxAge && frame.window.isOnScreen
    }
    private func peaceful(_ frame: WizardFrame, state: GameLogState) -> Bool {
        guard state.duel == nil, !state.planning, frame.cards.isEmpty else { return false }
        let excluded = ["crown shop", "confirm purchase", "buy now", "team up", "teleport",
                        "select a world", "purchase", "press x to enter", "press x to travel",
                        "pass", "flee", "unready"]
        return !frame.lines.contains { line in
            line.confidence >= 0.8 && excluded.contains(normalized(line.text))
        }
    }
    private func hudObjective(_ frame: WizardFrame) -> WizardTextLine? {
        let candidates = frame.lines.filter {
            guard $0.confidence >= 0.9, validBounds($0.bounds), $0.bounds.midY >= 0.72,
                  $0.bounds.midX >= 0.2, $0.bounds.midX <= 0.8 else { return false }
            let text = normalized($0.text)
            return text.hasPrefix("talk to ") || text.hasPrefix("defeat ")
                || text.hasPrefix("go to ") || text.hasPrefix("collect ")
        }
        return candidates.count == 1 ? candidates[0] : nil
    }
    private func supportedNPC(_ objective: String, zone: String) -> String? {
        guard zone == Self.unicornWay else { return nil }
        let text = normalized(objective)
        return Self.unicornNPCs.first { npc in
            ["talk to \(normalized(npc))", "talk to \(normalized(npc)) in unicorn way"].contains(text)
        }
    }
    private func supportedEnemyObjective(_ objective: String) -> String? {
        let text = normalized(objective)
        return Self.unicornEnemies.first { enemy in
            let name = NSRegularExpression.escapedPattern(for: normalized(enemy))
            return text.range(of: "^defeat " + name + #"s?(?: in unicorn way)?(?: \(?[0-9]+ ?/ ?[0-9]+\)?)?$"#,
                              options: .regularExpression) != nil
        }
    }
    private func talkEvidence(_ frame: WizardFrame, npc: String) -> TalkEvidence? {
        let prompts = frame.lines.filter {
            $0.confidence >= 0.9 && validBounds($0.bounds) && (0.45...0.90).contains($0.bounds.midY)
                && normalized($0.text) == "press x to talk"
        }
        guard prompts.count == 1, let prompt = prompts.first else { return nil }
        let titles = frame.lines.filter {
            $0.confidence >= 0.9 && validBounds($0.bounds) && normalized($0.text) == normalized(npc)
                && $0.bounds.maxY <= prompt.bounds.minY + 0.015
                && prompt.bounds.minY - $0.bounds.maxY <= 0.12
                && abs($0.bounds.midX - prompt.bounds.midX) <= 0.15
        }
        guard titles.count == 1 else { return nil }
        return TalkEvidence(npc: titles[0], prompt: prompt)
    }
    private func valid(_ arrow: QuestArrowObservation, frame: WizardFrame) -> Bool {
        arrow.windowID == frame.window.id && arrow.capturedAt == frame.capturedAt
            && arrow.confidence >= 0.9 && (0...99_999).contains(arrow.distance)
            && validBounds(arrow.normalizedBounds)
            && (0.35...0.65).contains(arrow.normalizedBounds.midX)
            && (0.74...0.92).contains(arrow.normalizedBounds.midY)
    }
    private func validBounds(_ rect: CGRect) -> Bool {
        !rect.isNull && !rect.isInfinite && rect.width > 0 && rect.height > 0
            && rect.minX >= 0 && rect.minY >= 0 && rect.maxX <= 1 && rect.maxY <= 1
    }
    private func nearby(_ first: CGRect, _ second: CGRect) -> Bool {
        abs(first.midX - second.midX) <= 0.015 && abs(first.midY - second.midY) <= 0.015
            && abs(first.width - second.width) <= 0.02 && abs(first.height - second.height) <= 0.02
    }
    private func normalized(_ value: String) -> String {
        value.lowercased().replacingOccurrences(of: "’", with: "'")
            .replacingOccurrences(of: "'", with: "")
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }
    private var trend: QuestDistanceTrend {
        guard distances.count == 3 else { return .unknown }
        if distances[0] - distances[2] >= 2 && distances[1] <= distances[0] && distances[2] <= distances[1] { return .closer }
        if distances[2] - distances[0] >= 2 && distances[1] >= distances[0] && distances[2] >= distances[1] { return .farther }
        return .steady
    }
    private func distanceSummary(_ distance: Int?) -> String {
        guard let distance else { return "The arrow distance is not readable." }
        let progress = trend == .closer ? " (getting closer)" : trend == .farther ? " (getting farther)" : ""
        return "Quest distance: \(distance)\(progress)."
    }
    private func result(_ summary: String, objective: String? = nil, distance: Int? = nil,
                        interaction: QuestInteraction? = nil) -> QuestGuidance {
        QuestGuidance(summary: summary, objective: objective, distance: distance,
                      distanceTrend: trend, consistentFrames: count, interaction: interaction)
    }
    private mutating func hold(_ summary: String) -> QuestGuidance {
        clearEvidence(); return result(summary)
    }
    private mutating func clearEvidence() {
        context = nil; lastWindow = nil; lastTime = nil; count = 0; talkCount = 0
        lastTalk = nil; distances.removeAll(); proposal = nil
    }
}
