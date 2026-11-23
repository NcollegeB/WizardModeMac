import AppKit
import ApplicationServices
import SwiftUI
import WizardModeCore

@main
struct WizardModeMain {
    @MainActor static func main() async {
        if CommandLine.arguments.contains("--test-background-keyboard") {
            NSApplication.shared.setActivationPolicy(.prohibited)
            do { print(try await BackpackCheck.run()) }
            catch { print(error.localizedDescription) }
            return
        }
        if CommandLine.arguments.contains("--status") || CommandLine.arguments.contains("--observe") {
            NSApplication.shared.setActivationPolicy(.prohibited)
            let log = GameLogReader(); let state = try? log.poll()
            print("Zone: \(state?.zone ?? "unknown")")
            print("Local duel: \(state?.duel ?? "none"); planning: \(state?.planning ?? false); last selection: \(state?.selection ?? "none")")
            guard CommandLine.arguments.contains("--observe") else { return }
            do {
                let windows = try await WindowVision.discover(); print("Official game windows: \(windows.count)")
                for window in windows {
                    let frame = try await WindowVision.observe(window)
                    print("Game capture: \(frame.pixelWidth) × \(frame.pixelHeight); recognized lines: \(frame.lines.count)")
                    let objective = Session.trackedObjective(frame)
                    if !objective.isEmpty { print("Tracked quest: \(objective)") }
                    do { print(try BackgroundInput.inspect(window).message) }
                    catch { print("Background controls: \(error.localizedDescription)") }
                    if !frame.cards.isEmpty { print("Visible cards: " + frame.cards.map(\.name).joined(separator: ", ")) }
                    var planner = NativePlanner()
                    let enemy = frame.enemyNameplates.count == 1 ? (frame.enemyNameplates.first?.text ?? "") : ""
                    print(planner.plan(frame: frame, configuration: Session.configuration(enemyName:enemy, combat:true, dialogue:true), logState:try log.poll()).summary)
                }
            } catch { print("Observation unavailable: \(error.localizedDescription)") }
            return
        }
        WizardModeApplication.main()
    }
}

struct WizardModeApplication: App {
    @StateObject private var session = Session()
    var body: some Scene {
        Window("WizardModeMac", id: "main") {
            ControlPanel(session: session)
                .task { await session.runLoop() }
                .onDisappear { session.stop() }
        }.windowResizability(.contentSize)
    }
}

struct ControlPanel: View {
    @ObservedObject var session: Session
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("Wizard City", systemImage: "wand.and.stars").font(.title2.bold())
            Text(session.location).font(.callout.monospaced()).textSelection(.enabled)
            if !session.objective.isEmpty { Text(session.objective).font(.callout) }
            Divider()
            Toggle("Approach and talk to nearby quest NPCs", isOn: $session.quest).disabled(session.running)
            Toggle("Auto Combat (experimental)", isOn: $session.combat).disabled(session.running)
            TextField("Enemy (automatic for one opponent)", text: $session.enemyName).disabled(session.running || !session.combat)
            Toggle("Advance NPC dialogue", isOn: $session.dialogue).disabled(session.running)
            if session.dialogue { Toggle("Accept side quests", isOn: $session.acceptSideQuests).disabled(session.running) }
            Divider()
            if !session.recommendation.isEmpty {
                Text(session.recommendation).font(.callout).fixedSize(horizontal:false, vertical:true).textSelection(.enabled)
            }
            Text(session.status).font(.callout).fixedSize(horizontal:false, vertical:true).textSelection(.enabled)
            if !session.lastSelection.isEmpty { Text("Game selection · \(session.lastSelection)").font(.caption).foregroundStyle(.secondary) }
            HStack {
                Button("Inspect Game") { Task { await session.inspect() } }.disabled(session.running)
                Spacer()
                if session.running { Button("Stop") { session.stop() }.keyboardShortcut(.cancelAction) }
                else { Button("Start Actions") { session.start() }.keyboardShortcut(.defaultAction).disabled(!session.canStart) }
            }
            if !CGPreflightScreenCaptureAccess() {
                Button("Allow Screen Recording") { _ = CGRequestScreenCaptureAccess() }
            }
            DisclosureGroup("Mac permissions") {
                VStack(alignment:.leading, spacing: 6) {
                    Text("Screen Recording reads the game window. Accessibility allows actions on supported controls.").font(.caption)
                    HStack {
                        Button("Screen Recording") { _ = CGRequestScreenCaptureAccess() }
                        Button("Accessibility") { let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String; _ = AXIsProcessTrustedWithOptions([key:true] as CFDictionary) }
                    }
                }.padding(.top, 4)
            }.font(.caption)
        }.padding(22).frame(width:410)
    }
}
