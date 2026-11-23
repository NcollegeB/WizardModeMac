// SPDX-License-Identifier: GPL-3.0-only
import CoreGraphics
import Foundation
import Vision

public struct VisibleApproachSight {
    public let windowID: CGWindowID
    public let capturedAt: Date
    public let npc: String
    public let label: CGRect
    public let body: CGRect
    public let clearGround: Bool
}

public struct VisibleApproachPulse {
    public let id: UUID
    public let key: OfficialKeyAction
    public let npc: String
    public let window: WizardWindow
    public let capturedAt: Date
    fileprivate let objective: String
    fileprivate let distance: Int
    fileprivate let center: CGFloat
}

public struct VisibleApproachDecision {
    public let summary: String
    public let pulse: VisibleApproachPulse?
}

/// Proposes one bounded addressed pulse at a time. No input is sent here.
public struct VisibleApproach {
    private struct Sample {
        let sight: VisibleApproachSight
        let objective: String
        let distance: Int
        var center: CGFloat { sight.body.midX }
    }
    private var samples: [Sample] = []
    private var window: WizardWindow?
    private var objective: String?
    private var pending: VisibleApproachPulse?
    private var proposed: VisibleApproachPulse?
    private var blocked = false

    public init() {}
    public mutating func reset() { self = VisibleApproach() }

    public mutating func observe(frame: WizardFrame, logState: GameLogState?, now: Date = Date()) -> VisibleApproachDecision {
        if let pending, frame.window != pending.window || logState?.zone != QuestGuide.unicornWay {
            return stop("The window or zone changed after the movement pulse.")
        }
        if blocked { return hold("Approach stopped. Check the route before restarting.") }
        guard let s = Self.sample(frame, logState, now) else {
            samples.removeAll()
            proposed = nil
            if pending != nil { return stop("Approach stopped because the NPC, path, distance, or game state changed.") }
            return hold("Approach manually until one named quest NPC, a clear path and a short quest distance are visible.")
        }
        if window != frame.window || objective != s.objective {
            if pending != nil { return stop("The objective changed during approach.") }
            samples.removeAll(); proposed = nil
            window = frame.window; objective = s.objective
        }
        if let previous = pending {
            let elapsed = frame.capturedAt.timeIntervalSince(previous.capturedAt)
            guard elapsed > 0 else { return hold("Waiting for a new view after the pulse.") }
            let oldError = abs(previous.center - 0.5), newError = abs(s.center - 0.5)
            if s.distance > previous.distance || newError > oldError + 0.012 {
                return stop("Approach stopped because distance or alignment worsened.")
            }
            let improved = previous.key == .forward ? s.distance < previous.distance :
                newError < oldError - 0.006 && (previous.key == .turnLeft ? s.center > previous.center : s.center < previous.center)
            guard improved else {
                return elapsed <= 1.5 ? hold("Waiting for visual progress after the pulse.") : stop("No visual progress followed the movement pulse.")
            }
            pending = nil
            samples.removeAll()
        }
        if let last = samples.last {
            let spacing = s.sight.capturedAt.timeIntervalSince(last.sight.capturedAt)
            if spacing < 0.15 { return hold("Waiting for a distinct approach observation.") }
            if spacing > 1.5 || !Self.close(last, s) { samples.removeAll(); proposed = nil }
        }
        samples.append(s)
        samples = Array(samples.suffix(3))
        guard samples.count == 3, Self.close(samples[0], s) else { return hold("Confirming the NPC and path in three fresh views.") }
        let key = Self.direction(s.center)
        let pulse = VisibleApproachPulse(id: UUID(), key: key, npc: s.sight.npc, window: frame.window,
                                        capturedAt: frame.capturedAt, objective: s.objective, distance: s.distance, center: s.center)
        proposed = pulse
        return .init(summary: "\(s.sight.npc) is visible, \(s.distance) units away. One \(key.rawValue) pulse is supported.", pulse: pulse)
    }

    public func validate(_ pulse: VisibleApproachPulse, in frame: WizardFrame, logState: GameLogState?, now: Date = Date()) -> Bool {
        guard !blocked, pending == nil, proposed?.id == pulse.id, pulse.window == frame.window,
              frame.capturedAt >= pulse.capturedAt, now.timeIntervalSince(pulse.capturedAt) <= 1.5,
              let sample = Self.sample(frame, logState, now), sample.objective == pulse.objective,
              let latest = samples.last, Self.close(latest, sample) else { return false }
        return sample.distance == pulse.distance && Self.direction(sample.center) == pulse.key
    }

    /// Call only after a balanced, successful transport receipt, or pass the receipt directly.
    public mutating func didSend(_ pulse: VisibleApproachPulse) {
        guard proposed?.id == pulse.id else { return }
        pending = pulse; proposed = nil; samples.removeAll()
    }

    public mutating func record(_ receipt: OfficialKeyReceipt, for pulse: VisibleApproachPulse) {
        guard proposed?.id == pulse.id else { return }
        guard receipt.action == pulse.key, receipt.keyDownQueued, receipt.keyUpQueued,
              !receipt.cancelled, !receipt.targetChanged, !receipt.primaryDownFailed,
              (0...pulse.key.maximumPulseMilliseconds).contains(receipt.heldMilliseconds) else {
            didFail(pulse); return
        }
        didSend(pulse)
    }

    public mutating func didFail(_ pulse: VisibleApproachPulse) {
        guard proposed?.id == pulse.id || pending?.id == pulse.id else { return }
        _ = stop("Uncertain input receipt.")
    }

    private static func close(_ a: Sample, _ b: Sample) -> Bool {
        a.sight.npc == b.sight.npc && abs(a.distance - b.distance) <= 1 &&
            abs(a.center - b.center) <= 0.015 && abs(a.sight.body.midY - b.sight.body.midY) <= 0.02 &&
            abs(a.sight.label.midX - b.sight.label.midX) <= 0.015 && abs(a.sight.body.height - b.sight.body.height) <= 0.025
    }

    private static func direction(_ x: CGFloat) -> OfficialKeyAction { x < 0.45 ? .turnLeft : x > 0.55 ? .turnRight : .forward }

    private static func sample(_ f: WizardFrame, _ state: GameLogState?, _ now: Date) -> Sample? {
        guard let state, state.zone == QuestGuide.unicornWay, state.duel == nil, !state.planning,
              f.window.isOnScreen, f.cards.isEmpty, f.enemyNameplates.isEmpty, f.focusedCard == nil,
              (0...1.5).contains(now.timeIntervalSince(f.capturedAt)), let arrow = f.questArrow,
              arrow.windowID == f.window.id, arrow.capturedAt == f.capturedAt, (4..<25).contains(arrow.distance),
              arrow.confidence >= 0.9, CGRect(x: 0, y: 0, width: 1, height: 1).contains(arrow.normalizedBounds),
              arrow.normalizedBounds.width > 0, arrow.normalizedBounds.height > 0,
              (0.35...0.65).contains(arrow.normalizedBounds.midX), (0.74...0.92).contains(arrow.normalizedBounds.midY),
              let sight = f.approachSight, sight.clearGround, plausibleBody(sight.body, below: sight.label),
              sight.windowID == f.window.id, sight.capturedAt == f.capturedAt,
              let intent = intent(f.lines), sight.npc == intent.npc, sight.label == intent.title.bounds else { return nil }
        return Sample(sight: sight, objective: intent.objective, distance: arrow.distance)
    }

    private mutating func stop(_ reason: String) -> VisibleApproachDecision {
        blocked = true; pending = nil; proposed = nil; samples.removeAll()
        return hold(reason)
    }

    private func hold(_ text: String) -> VisibleApproachDecision { .init(summary: text, pulse: nil) }

    private static func normalize(_ text: String) -> String {
        text.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    private static func intent(_ lines: [WizardTextLine]) -> (npc: String, title: WizardTextLine, objective: String)? {
        guard !WindowVision.hasOverlay(lines) else { return nil }
        let excluded = ["press ", "team up", "teleport", "travel", "enter ", "to enter", "to talk", "open door",
                        "dialogue", "collect reward", "purchase", "confirm", "choose a wizard"]
        guard !lines.contains(where: {
            let t = normalize($0.text)
            let words = Set(t.split(whereSeparator: { !$0.isLetter }).map(String.init))
            let doorway = !words.isDisjoint(with: ["door", "doors", "doorway", "gate", "sigil", "dungeon", "portal"])
            return $0.confidence >= 0.65 && (doorway || excluded.contains(where: t.contains) ||
                ["pass","draw","flee","more","next","continue","done","accept","decline"].contains(t))
        }) else { return nil }
        let objectives = lines.filter {
            $0.confidence >= 0.90 && $0.bounds.midY > 0.72 && (0.2...0.8).contains($0.bounds.midX) &&
                ["talk to ", "defeat ", "collect ", "go to ", "find "].contains(where: normalize($0.text).hasPrefix)
        }
        guard objectives.count == 1, let objective = objectives.first else { return nil }
        let text = normalize(objective.text)
        guard let npc = QuestGuide.unicornNPCs.first(where: {
            let base = "talk to " + normalize($0)
            return text == base || text == base + " in unicorn way"
        }) else { return nil }
        let labels = lines.filter { $0.confidence >= 0.90 && normalize($0.text) == normalize(npc) }
        guard labels.count == 1, let label = labels.first, (0.14...0.86).contains(label.bounds.midX),
              (0.12...0.60).contains(label.bounds.midY), (0.008...0.065).contains(label.bounds.height) else { return nil }
        return (npc, label, text)
    }

    private static func plausibleBody(_ b: CGRect, below label: CGRect) -> Bool {
        CGRect(x: 0, y: 0, width: 1, height: 1).contains(b) && (0.055...0.47).contains(b.height) &&
            (0.018...0.25).contains(b.width) && b.maxY < 0.69 &&
            (0.002...0.060).contains(b.minY - label.maxY) && abs(b.midX - label.midX) <= min(0.035, b.width * 0.40)
    }

    /// On-device visual gate. Two ground samples between the body and the wizard
    /// must both resemble a walkable surface. Indeterminate artwork supplies guidance only.
    static func sight(image: CGImage, window: WizardWindow, at time: Date,
                      lines: [WizardTextLine], arrow: QuestArrowObservation) -> VisibleApproachSight? {
        guard arrow.windowID == window.id, arrow.capturedAt == time, arrow.confidence >= 0.90,
              (4..<25).contains(arrow.distance), let target = intent(lines) else { return nil }
        let humans = VNDetectHumanRectanglesRequest()
        humans.upperBodyOnly = false
        do { try VNImageRequestHandler(cgImage: image).perform([humans]) } catch { return nil }
        let people = (humans.results ?? []).filter { $0.confidence >= 0.80 }.map { WindowVision.upperLeft($0.boundingBox) }
        let label = target.title.bounds
        let matches = people.filter { plausibleBody($0, below: label) }
        guard matches.count == 1, let body = matches.first,
              !people.contains(where: { $0 != body && $0.intersects(body) }) else { return nil }
        let w = CGFloat(image.width), h = CGFloat(image.height)
        let surrounding = body.insetBy(dx: -max(body.width * 0.80, 0.05), dy: -0.055)
            .intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        guard let aroundNPC = image.cropping(to: CGRect(x: surrounding.minX * w, y: surrounding.minY * h,
                        width: surrounding.width * w, height: surrounding.height * h).integral) else { return nil }
        let surroundings = VNClassifyImageRequest()
        do { try VNImageRequestHandler(cgImage: aroundNPC).perform([surroundings]) } catch { return nil }
        guard !(surroundings.results ?? []).contains(where: { ["door", "fence", "stairs"].contains($0.identifier)
            && $0.confidence >= 0.25 }) else { return nil }
        // Use two distinct ground patches along the short segment toward screen center.
        let end = min(0.74, body.maxY + 0.19), length = end - body.maxY - 0.012
        let clear = [0.25, 0.75].allSatisfy { portion in
            let y = body.maxY + 0.012 + portion * length, x = body.midX + portion * (0.5 - body.midX)
            let patch = CGRect(x: x - 0.047, y: y - length * 0.22, width: 0.094, height: length * 0.44)
            guard !people.contains(where: { $0 != body && $0.intersects(patch) }),
                  let crop = image.cropping(to: CGRect(x: patch.minX * w, y: patch.minY * h,
                                                       width: patch.width * w, height: patch.height * h).integral) else { return false }
            let classify = VNClassifyImageRequest()
            do { try VNImageRequestHandler(cgImage: crop).perform([classify]) } catch { return false }
            let labels = classify.results ?? []
            let ground = ["sidewalk", "path", "road", "road_other", "dirt_road", "trail"]
            let blocked = ["door", "fence", "water", "water_body", "river", "stairs", "railroad"]
            return labels.contains { ground.contains($0.identifier) && $0.confidence >= 0.85 } &&
                !labels.contains { blocked.contains($0.identifier) && $0.confidence >= 0.25 }
        }
        return .init(windowID: window.id, capturedAt: time, npc: target.npc, label: label, body: body, clearGround: clear)
    }
}
