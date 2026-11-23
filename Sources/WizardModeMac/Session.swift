import AppKit
import SwiftUI
import WizardModeCore

@MainActor
final class Session: ObservableObject {
    @Published private(set) var location = "Waiting for the game"
    @Published private(set) var status = "Looking for the official Wizard101 window"
    @Published private(set) var objective = ""
    @Published private(set) var recommendation = ""
    @Published private(set) var lastSelection = ""
    @Published private(set) var running = false
    @Published private(set) var actionableControls: Int?
    @Published var quest = true
    @Published private(set) var sawGame = false
    @Published var combat = true
    @Published var dialogue = true
    @Published var acceptSideQuests = true
    @Published var enemyName = ""
    private let log = GameLogReader()
    private var planner = NativePlanner()
    private var guide = QuestGuide()
    private var approach = VisibleApproach()
    private let battle = CombatKeyboard()
    private var inPlanning = false
    private var keyStop: Task<Void, Never>?
    var canStart: Bool { sawGame && (quest || combat || dialogue) }
    private var generation = 0
    private var selectedWindow: WizardWindow?
    private var working = false
    private var nextPassiveRead = Date.distantPast

    func start() {
        guard !running, canStart, keyStop == nil else { return }
        generation += 1
        planner.reset()
        guide.reset()
        approach.reset()
        running = true
        status = "Checking for a supported background action"
    }

    func stop(_ reason: String = "Automatic actions stopped") {
        generation += 1
        running = false
        planner.reset()
        status = "Stopping background input…"
        guide.reset()
        guard keyStop == nil else { return }
        keyStop = Task {
            do { try await battle.stop(); status = reason }
            catch { status = error.localizedDescription }
            keyStop = nil
        }
    }

    func runLoop() async {
        while !Task.isCancelled {
            await tick()
            try? await Task.sleep(nanoseconds: running && inPlanning ? 140_000_000 : 650_000_000)
        }
    }

    func inspect() async {
        actionableControls = nil
        await cycle(perform: false)
    }

    private func tick() async {
        do {
            let state = try log.poll()
            inPlanning = state.planning
            if let zone = state.zone { location = zone }
            lastSelection = state.selection ?? ""
            if running { await cycle(perform: true) }
            else if Date() >= nextPassiveRead {
                nextPassiveRead = Date().addingTimeInterval(state.planning ? 2 : 6)
                await cycle(perform: false)
            }
        } catch {
            location = "Looking for the official game log"
            objective = ""
            recommendation = ""
            if running { stop("Load your wizard in the official Mac game.") }
        }
    }

    private func cycle(perform: Bool) async {
        guard !working else { return }
        working = true
        defer { working = false }
        let token = generation
        do {
            let window: WizardWindow
            if let previous = selectedWindow, WindowVision.isCurrent(previous) {
                window = previous
            } else {
                let windows = try await WindowVision.discover()
                guard token == generation else { return }
                guard windows.count == 1, let current = windows.first else {
                    selectedWindow = nil
                    sawGame = false
                    actionableControls = nil
                    objective = ""
                    recommendation = ""
                    location = "Waiting for a gameplay window"
                    let reason = windows.isEmpty ? "Open Wizard101 and enter the world with your wizard." : "More than one verified game window is open."
                    if running { stop(reason) } else { status = reason }
                    return
                }
                selectedWindow = current
                approach.reset()
                guide.reset()
                actionableControls = nil
                planner.reset()
                window = current
            }

            let frame = try await WindowVision.observe(window)
            guard generation == token, !Task.isCancelled else { return }
            let state = try log.poll()
            location = state.zone ?? "Waiting for a zone load"
            sawGame = true
            objective = Self.trackedObjective(frame)
            let movement = approach.observe(frame: frame, logState: state)
            let questDecision = guide.observe(frame: frame, logState: state, arrow: frame.questArrow)
            let automaticEnemy = frame.enemyNameplates.count == 1 ? (frame.enemyNameplates.first?.text ?? "") : ""
            var config = Self.configuration(enemyName: enemyName.isEmpty ? automaticEnemy : enemyName, combat: combat, dialogue: dialogue)
            config.acceptSideQuests = acceptSideQuests
            let decision = planner.plan(frame: frame, configuration: config, logState: state)
            if state.duel == nil && decision.action == nil && quest && !objective.isEmpty {
                recommendation = questDecision.summary
            } else { recommendation = decision.summary }
            if actionableControls == nil {
                do {
                    let input = try BackgroundInput.inspect(window)
                    actionableControls = input.actionableElements
                    status = input.actionableElements > 0 ? input.message : "Background keyboard available. This game window exposes no Accessibility buttons."
                } catch {
                    actionableControls = 0
                    status = error.localizedDescription
                }
            }
            guard perform, running, generation == token else { return }
            guard state.inWizardCity else { stop("Paused outside Wizard City"); return }
            guard NSWorkspace.shared.frontmostApplication?.processIdentifier != window.pid else {
                status = "Background actions pause while you are using Wizard101."
                return
            }
            if state.duel != nil, combat {
                let update = try await battle.advance(frame: frame, logState: state, configuration: config) {
                    let observed = try await WindowVision.observe(window)
                    guard self.running, self.generation == token else { throw CancellationError() }
                    return CombatKeyboardSnapshot(frame: observed, logState: try self.log.poll())
                }
                guard running, generation == token else { return }
                status = update.summary
                if !update.waitingForObservation && !update.acceptedCast && update.sentKey == nil {
                    stop(update.summary)
                }
                return
            }
            if quest, let interaction = questDecision.interaction {
                let fresh = try await WindowVision.observe(window)
                guard token == generation, running,
                      guide.validate(interaction, in: fresh, logState: try log.poll(), arrow: fresh.questArrow) else { return }
                guide.didAttempt(interaction)
                _ = try await OfficialWindowKeys.shared.perform(.interact, in: window)
                if token == generation { status = "Sent the Talk key to " + interaction.npc + ". Waiting for dialogue." }
                return
            }
            if quest, let pulse = movement.pulse {
                let fresh = try await WindowVision.observe(window)
                guard running, generation == token, approach.validate(pulse, in: fresh, logState: try log.poll()) else { return }
                do {
                    let receipt = try await OfficialWindowKeys.shared.perform(pulse.key, in: window)
                    approach.record(receipt, for: pulse)
                } catch {
                    approach.didFail(pulse)
                    throw error
                }
                if running, generation == token { status = movement.summary }
                return
            }
            guard let action = decision.action else { return }
            let keyboardDialogue = action.kind == .advanceDialogue && dialogue &&
                !Self.hasDialogueChoice(in: frame)
            guard keyboardDialogue || (actionableControls ?? 0) > 0 else { return }
            let fresh = try await WindowVision.observe(window)
            guard generation == token, running, !Task.isCancelled,
                  planner.validate(action: action, in: fresh, logState: try log.poll(), now: Date()) else { return }
            do {
                if keyboardDialogue {
                    guard !Self.hasDialogueChoice(in: fresh) else { return }
                    let evidence = OfficialKeyEvidence(frame: fresh, context: .dialogueAdvance, label: action.label)
                    _ = try await OfficialWindowKeys.shared.perform(.selectFocused, in: window, evidence: evidence)
                } else {
                    try BackgroundInput.press(action.label, bounds: action.normalizedBounds, in: window)
                }
            } catch {
                planner.didFail(action)
                throw error
            }
            planner.didExecute(action, at: Date())
            status = "Sent " + action.label + ". Waiting for the game."
        } catch {
            guard generation == token else { return }
            if let error = error as? WindowVisionError, case .unreadable = error {
                objective = ""
                recommendation = ""
                status = "Waiting for the game HUD to return."
                return
            }
            actionableControls = nil
            objective = ""
            recommendation = ""
            selectedWindow = nil
            sawGame = false
            if perform { stop(error.localizedDescription) } else { status = error.localizedDescription }
        }
    }

    private static func hasDialogueChoice(in frame: WizardFrame) -> Bool {
        let choices = ["accept", "decline", "cancel", "buy", "yes", "no"]
        return frame.lines.contains { line in
            line.bounds.midY > 0.40 && choices.contains(line.text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
        }
    }

    static func trackedObjective(_ frame: WizardFrame) -> String {
        frame.lines.first { line in
            let label = line.text.lowercased()
            return line.bounds.midY > 0.70 && ["talk to ", "defeat ", "go to ", "collect ", "use ", "find ", "explore "].contains(where: label.hasPrefix)
        }?.text ?? ""
    }

    static func configuration(enemyName: String, combat: Bool, dialogue: Bool) -> PlannerConfiguration {
        var config = PlannerConfiguration()
        config.enemyName = enemyName
        config.combatEnabled = combat
        config.dialogueEnabled = dialogue
        return config
    }
}
