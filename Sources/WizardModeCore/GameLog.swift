import Foundation

public struct GameLogState: Equatable {
    public var zone: String?
    public var duel: String?
    public var planning = false
    public var roundGeneration = 0
    public var selection: String?
    public var acceptedCasts = 0
    public var inWizardCity: Bool { zone?.hasPrefix("WizardCity/") == true }
    public init() {}

    /// Lines for other duels can be interleaved even while the local wizard is fighting.
    public mutating func accept(_ line: String) {
        if let start = line.range(of: "GameClient      Zone "),
           let end = line.range(of: " loaded in ", range: start.upperBound..<line.endIndex) {
            let name = String(line[start.upperBound..<end.lowerBound])
            if !name.isEmpty { zone = name; duel = nil; planning = false; selection = nil }
            return
        }
        guard let start = line.range(of: "ClientDuel      Duel "),
              let separator = line.range(of: ": ", range: start.upperBound..<line.endIndex) else { return }
        let id = String(line[start.upperBound..<separator.lowerBound])
        guard !id.isEmpty, id.allSatisfy(\.isNumber) else { return }
        let event = line[separator.upperBound...]
        let phasePrefix = "CombatPlanningPhaseWindow::HandleCombatPhase(kPhase_"
        if event.hasPrefix(phasePrefix), let end = event.range(of: ", Local Player's Duel)") {
            let phase = event[event.index(event.startIndex, offsetBy: phasePrefix.count)..<end.lowerBound]
            if phase == "Planning" {
                if !planning || duel != id { roundGeneration += 1; selection = nil }
                duel = id; planning = true
            } else {
                planning = false
                duel = phase == "Ended" ? nil : id
                if phase == "PrePlanning" { selection = nil }
            }
            return
        }
        let prefix = "MSG_CombatMoveSelection(Local Player, "
        guard planning, duel == id, event.hasPrefix(prefix), let end = event.firstIndex(of: ")") else { return }
        let move = String(event[event.index(event.startIndex, offsetBy: prefix.count)..<end])
        if move == "Cast Spell", selection != move { acceptedCasts += 1 }
        selection = move == "Unready" ? nil : move
    }
}

/// Keeps all data on the Mac. The offset and partial line survive short reads.
public final class GameLogReader {
    public static var officialLog: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Wizard101/Bottles/wizard101/drive_c/ProgramData/KingsIsle Entertainment/Wizard101/Bin/WizardClient.log")
    }
    public private(set) var state = GameLogState()
    private let url: URL
    private var inode: UInt64?
    private var offset: UInt64 = 0
    private var pending = Data()
    private var anchor = Data()
    private let history: UInt64 = 4 * 1024 * 1024

    public init(url: URL = GameLogReader.officialLog) { self.url = url }

    @discardableResult public func poll() throws -> GameLogState {
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        let attr = try FileManager.default.attributesOfItem(atPath: url.path)
        let identity = (attr[.systemFileNumber] as? NSNumber)?.uint64Value
        let end = try file.seekToEnd()
        var reset = inode == nil || identity != inode || offset > end || end - min(offset, end) > history
        if !reset && !anchor.isEmpty {
            try file.seek(toOffset: offset - UInt64(anchor.count))
            reset = try file.read(upToCount: anchor.count) != anchor
        }
        if reset {
            state = GameLogState(); pending.removeAll(); anchor.removeAll(); inode = identity
            offset = end > history ? end - history : 0
        }
        try file.seek(toOffset: offset)
        let byteCount = Int(end - offset)
        if byteCount == 0 { return state }
        guard let bytes = try file.read(upToCount: byteCount), !bytes.isEmpty else { return state }
        let startedMidLine = reset && offset > 0
        offset += UInt64(bytes.count)
        anchor = (anchor + bytes).suffix(64)
        pending.append(bytes)
        if let last = pending.lastIndex(of: 10) {
            var data = pending[..<last]
            if startedMidLine, let first = data.firstIndex(of: 10) { data = data.suffix(from: data.index(after: first)) }
            for part in data.split(separator: 10) {
                state.accept(String(decoding: part, as: UTF8.self))
            }
            pending = Data(pending.suffix(from: pending.index(after: last)))
        }
        return state
    }
}
