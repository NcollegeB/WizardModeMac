import AppKit
import SwiftUI
import WizardModeCore

@main
struct WizardModeMain {
    @MainActor static func main() async {
        if let index = CommandLine.arguments.firstIndex(of: "--watch-screen") {
            // Read-only: looks at the game window and prints what the watchdog would report.
            // `--watch-screen <folder> [minutes] [--every-seconds N]`. Sends no input and attaches nothing.
            // With --every-seconds it also keeps a plain picture that often in <folder>/watchdog/periodic.
            NSApplication.shared.setActivationPolicy(.prohibited)
            let rest = CommandLine.arguments.dropFirst(index + 1)
            let folder = URL(fileURLWithPath: rest.first ?? NSTemporaryDirectory() + "wizardmode-watch", isDirectory: true)
            let minutes = rest.dropFirst().first.flatMap(Double.init) ?? 10
            let watchdog = ScreenWatchdog(runDirectory: folder)
            if let flag = CommandLine.arguments.firstIndex(of: "--every-seconds"), flag + 1 < CommandLine.arguments.count {
                watchdog.periodicEvery = Double(CommandLine.arguments[flag + 1])
            }
            let end = Date().addingTimeInterval(minutes * 60)
            let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
            while Date() < end {
                let report = await watchdog.tick()
                let line = (try? encoder.encode(report)).flatMap { String(data: $0, encoding: .utf8) } ?? ""
                print(ISO8601DateFormatter().string(from: Date()), report.summary, line)
                fflush(stdout)
                try? await Task.sleep(nanoseconds: 3_000_000_000)
            }
            return
        }
        if let command = CommandLine.arguments.first(where: { $0.hasPrefix("--engine-") }) {
            NSApplication.shared.setActivationPolicy(.prohibited)
            exit(await EngineCommand.run(command, arguments: CommandLine.arguments))
        }
        if let command = CommandLine.arguments.first(where: { $0.hasPrefix("--deck-") }) {
            NSApplication.shared.setActivationPolicy(.prohibited)
            let result = DeckCommand.run(command, arguments: CommandLine.arguments)
            print(result.output)
            exit(result.code)
        }
        WizardModeApplication.main()
    }
}

/// The same engine control as the window, for a terminal:
/// `--engine-start [questing=off combat=off dialogue=off sideQuests=off potions=off healthGuard=off restartFrozenGame=on teamUpAfterLoss=on teamUpAlways=off stayInWorld=on stayWorld=<world key>|here member=on spellTraining=on autoEquip=on smartCombat=off travelMode=jump|hops|walk teamUpWaitMinutes=5|7|10|15 autoLogin=on]`,
/// `--engine-set <name>=on|off ...`,
/// `--engine-status`, `--engine-stop`.
enum EngineCommand {
    static func flags(from arguments: [String], base: EngineFlags) -> EngineFlags {
        var flags = base
        for argument in arguments {
            let parts = argument.split(separator: "=").map(String.init)
            if parts.count == 2, parts[0] == "combatMode", EngineFlags.combatModes.contains(parts[1]) {
                flags.combatMode = parts[1]; continue
            }
            if parts.count == 2, parts[0] == "travelMode", EngineFlags.travelModes.contains(parts[1]) {
                flags.travelMode = parts[1]; continue
            }
            if parts.count == 2, parts[0] == "teamUpWaitMinutes", EngineFlags.teamUpWaits.contains(parts[1]) {
                flags.teamUpWaitMinutes = parts[1]; continue
            }
            if parts.count >= 1, parts[0] == "stayWorld" {
                // A world's key from worlds.json ("Krokotopia"), or nothing for the world he is in.
                flags.stayWorld = parts.count == 2 && parts[1] != "here" ? parts[1] : ""; continue
            }
            guard parts.count == 2, ["on", "off"].contains(parts[1]) else { continue }
            let value = parts[1] == "on"
            switch parts[0] {
            case "questing": flags.questing = value
            case "combat": flags.combat = value
            case "dialogue": flags.dialogue = value
            case "sideQuests": flags.sideQuests = value
            case "potions": flags.potions = value
            case "healthGuard": flags.healthGuard = value
            case "restartFrozenGame": flags.restartFrozenGame = value
            case "teamUpAfterLoss": flags.teamUpAfterLoss = value
            case "teamUpAlways": flags.teamUpAlways = value
            case "stayInWorld": flags.stayInWorld = value
            case "member": flags.member = value
            case "spellTraining": flags.spellTraining = value
            case "autoEquip": flags.autoEquip = value
            case "smartCombat": flags.smartCombat = value
            default: break
            }
        }
        return flags
    }

    static func describe(_ status: EngineStatus?) -> String {
        guard let status else { return "No engine status yet" }
        func mark(_ value: Bool?) -> String { value == true ? "on" : "off" }
        var lines = ["Engine: \(status.phase)" + (status.recovering == true ? ", recovering health" : "") + (status.stopReason.map { " (\($0))" } ?? "") + (status.isLive() ? "" : " [not running]")]
        lines.append("Questing \(mark(status.questing)) · Combat \(mark(status.combat)) · Dialogue \(mark(status.dialogue)) · Side quests \(mark(status.sideQuests)) · Potions \(mark(status.potions))"
                     + (status.teamUpAlways == true ? " · Team Up first" : status.teamUpAfterLoss == true ? " · Team Up after a loss" : ""))
        if let teamUp = status.teamUp { lines.append(teamUp) }
        // The dry runs left the app (user, 2026-11-26), so they are neither offered nor shown here.
        if status.autoEquip == true {
            lines.append("Auto equip on" + (status.autoEquipNote.flatMap { $0.isEmpty ? nil : " · \($0)" } ?? ""))
        }
        if status.spellTraining == true {
            lines.append("Spell training on" + (status.spellTrainingNote.flatMap { $0.isEmpty ? nil : " · \($0)" } ?? ""))
        }
        if let zone = status.displayZone { lines.append("Zone: \(zone)") }
        if let pause = status.pauseText { lines.append(pause) }
        if let build = status.build, !build.isEmpty { lines.append("Engine build \(build.prefix(7)); this app: \(BuildInfo.current.label())") }
        if let objective = status.displayObjective { lines.append("Objective: \(objective)") }
        if let health = status.health, let maximum = status.maxHealth { lines.append("Health \(health)/\(maximum)" + (status.battle == true ? " · in a duel" : "")) }
        return lines.joined(separator: "\n")
    }

    static func run(_ command: String, arguments: [String]) async -> Int32 {
        guard let layout = EngineLayout.locate() else { print(EngineError.notInstalled.localizedDescription); return 1 }
        let engine = DeimosEngine(layout: layout)
        do {
            switch command {
            case "--engine-start":
                // autoLogin=on uses the login saved from the app window; the terminal never sees it.
                let login = arguments.contains("autoLogin=on") ? LoginKeychain().load() : nil
                if arguments.contains("autoLogin=on"), login == nil { print("No saved login. Save one in the app window first."); return 1 }
                try engine.start(flags: flags(from: arguments, base: EngineFlags()), login: login)
                // Detach: the engine keeps running after this command returns and stops on --engine-stop.
                for _ in 0..<40 where engine.status()?.phase != "running" && engine.status()?.phase != "stopped" {
                    try? await Task.sleep(nanoseconds: 500_000_000)
                }
            case "--engine-set":
                guard engine.isRunning, let status = engine.status() else { print("The engine is not running"); return 1 }
                let current = status.flags(over: EngineFlags(questing: false, combat: false, dialogue: false))
                try engine.setFlags(flags(from: arguments, base: current))
                try? await Task.sleep(nanoseconds: 1_500_000_000)
            case "--engine-stop":
                engine.requestStop()
                for _ in 0..<1300 where engine.isRunning { try? await Task.sleep(nanoseconds: 500_000_000) }
            case "--engine-status": break
            default: print("Unknown command \(command)"); return 2
            }
        } catch { print(error.localizedDescription); return 1 }
        print(describe(engine.status()))
        return 0
    }
}

struct WizardModeApplication: App {
    @StateObject private var session = EngineSession()
    var body: some Scene {
        Window("WizardModeMac", id: "main") {
            EnginePanel(session: session)
                .task { await WindowSnapshot.runIfAsked() }
        }
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentMinSize)
        .defaultSize(width: 1140, height: 760)
    }
}
