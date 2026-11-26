import Foundation

/// Settings for automatic deck updating. Written to `deck.json` in the engine's run folder,
/// where `Engine/deck_update.py` reads them while it runs.
public struct DeckSettings: Codable, Equatable, Sendable {
    /// Rebuild the deck whenever the spellbook changes.
    public var auto: Bool
    /// Only log the deck that would be built; change nothing.
    public var dryRun: Bool
    /// Cards that are never removed or added.
    public var keep: [String]
    /// The wizard's school, only needed if the game does not report it. Empty means "ask the game".
    public var school: String
    /// How many cards the deck holds. 0 means "as many as it holds now, then fill until full".
    public var deckSize: Int
    /// Changing this number asks a running engine for one rebuild now.
    public var updateNow: Double

    public init(auto: Bool = false, dryRun: Bool = false, keep: [String] = [], school: String = "",
                deckSize: Int = 0, updateNow: Double = 0) {
        self.auto = auto; self.dryRun = dryRun; self.keep = keep; self.school = school
        self.deckSize = deckSize; self.updateNow = updateNow
    }

    public init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        auto = try values.decodeIfPresent(Bool.self, forKey: .auto) ?? false
        dryRun = try values.decodeIfPresent(Bool.self, forKey: .dryRun) ?? false   // no dry-run switch in the app since 2026-11-26
        keep = try values.decodeIfPresent([String].self, forKey: .keep) ?? []
        school = try values.decodeIfPresent(String.self, forKey: .school) ?? ""
        deckSize = try values.decodeIfPresent(Int.self, forKey: .deckSize) ?? 0
        updateNow = try values.decodeIfPresent(Double.self, forKey: .updateNow) ?? 0
    }

    /// "Ghoul,  Death Shield ," becomes ["Ghoul", "Death Shield"].
    public static func cardList(_ text: String) -> [String] {
        text.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
}

/// What `Engine/deck_update.py` reports in `deck-status.json`.
public struct DeckStatus: Codable, Equatable, Sendable {
    public struct Run: Codable, Equatable, Sendable {
        public var time: Double
        public var reason: String?
        public var dryRun: Bool
        public var summary: String
        public var deck: [String: Int]?
        public var applied: Bool?
        public var matches: Bool?
    }

    /// "off", "watching", "waiting", "working" or "failed".
    public var state: String
    public var message: String?
    public var pending: String?
    public var updated: Double?
    public var lastRun: Run?

    /// One line for the app window.
    public var headline: String {
        switch state {
        case "working": return message ?? "Updating the deck…"
        case "waiting": return "Waiting for a quiet moment" + (pending.map { " (\($0))" } ?? "")
        case "failed": return message ?? "The last deck update failed"
        default: return message ?? (state == "watching" ? "Watching the spellbook" : "Off")
        }
    }

    /// The deck from the last run, most copies first: "3 × Banshee, 1 × Ghoul".
    public var deckLine: String? {
        guard let deck = lastRun?.deck, !deck.isEmpty else { return nil }
        return deck.sorted { ($0.value, $1.key) > ($1.value, $0.key) }.map { "\($0.value) × \($0.key)" }.joined(separator: ", ")
    }
}

/// Reads and writes the deck files in the engine's run folder.
public struct DeckControl: Sendable {
    public let runDirectory: URL

    public init(runDirectory: URL = DeimosEngine.defaultRunDirectory) { self.runDirectory = runDirectory }

    public var settingsFile: URL { runDirectory.appendingPathComponent("deck.json") }
    public var statusFile: URL { runDirectory.appendingPathComponent("deck-status.json") }

    public func settings() -> DeckSettings {
        guard let data = try? Data(contentsOf: settingsFile),
              let saved = try? JSONDecoder().decode(DeckSettings.self, from: data) else { return DeckSettings() }
        return saved
    }

    public func save(_ settings: DeckSettings) throws {
        try FileManager.default.createDirectory(at: runDirectory, withIntermediateDirectories: true)
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        try encoder.encode(settings).write(to: settingsFile, options: .atomic)
    }

    public func status() -> DeckStatus? {
        guard let data = try? Data(contentsOf: statusFile) else { return nil }
        return try? JSONDecoder().decode(DeckStatus.self, from: data)
    }

    /// Asks a running engine for one rebuild now, whether or not automatic updating is on.
    public func requestUpdateNow(at time: Date = Date()) throws {
        var current = settings()
        current.updateNow = max(time.timeIntervalSince1970, current.updateNow + 1)
        try save(current)
    }
}

/// The deck settings from a terminal:
/// `--deck-set auto=on dryRun=off keep="Ghoul,Death Shield" school=Death deckSize=20`,
/// `--deck-now`, `--deck-status`.
public enum DeckCommand {
    public static func settings(from arguments: [String], base: DeckSettings) -> DeckSettings {
        var settings = base
        for argument in arguments {
            guard let split = argument.firstIndex(of: "=") else { continue }
            let name = String(argument[..<split]), value = String(argument[argument.index(after: split)...])
            switch name {
            case "auto" where ["on", "off"].contains(value): settings.auto = value == "on"
            case "dryRun" where ["on", "off"].contains(value): settings.dryRun = value == "on"
            case "keep": settings.keep = DeckSettings.cardList(value)
            case "school": settings.school = value
            case "deckSize": settings.deckSize = max(0, Int(value) ?? settings.deckSize)
            default: break
            }
        }
        return settings
    }

    public static func describe(_ settings: DeckSettings, _ status: DeckStatus?) -> String {
        var lines = ["Deck updates: \(settings.auto ? "on" : "off")" + (settings.dryRun ? ", dry run (logs only)" : ", changes the deck")]
        if !settings.keep.isEmpty { lines.append("Keeps: " + settings.keep.joined(separator: ", ")) }
        if let status {
            lines.append(status.headline)
            if let deck = status.deckLine { lines.append((status.lastRun?.applied == true ? "Deck: " : "Deck it would build: ") + deck) }
        } else {
            lines.append("No deck status yet")
        }
        return lines.joined(separator: "\n")
    }

    public static func run(_ command: String, arguments: [String], control: DeckControl = DeckControl()) -> (output: String, code: Int32) {
        do {
            switch command {
            case "--deck-set": try control.save(settings(from: arguments, base: control.settings()))
            case "--deck-now": try control.requestUpdateNow()
            case "--deck-status": break
            default: return ("Unknown command \(command)", 2)
            }
        } catch { return (error.localizedDescription, 1) }
        return (describe(control.settings(), control.status()), 0)
    }
}
