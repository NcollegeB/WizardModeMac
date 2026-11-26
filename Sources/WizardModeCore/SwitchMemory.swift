import Foundation

/// The user's own switches, kept apart from what a running engine reports.
///
/// The engine turns some switches off by itself: questing pauses for a side-quest hunt, at the
/// membership wall and at the Spiral door. The window shows the engine's values while it runs,
/// and it used to save whatever it showed. An engine's pause then became the user's setting, and
/// the next Start began with questing off (stability plan 2026-11-26, cause E). Now only an edit
/// made in the window is saved. What the engine reports is shown and forgotten when it stops.
public struct SwitchMemory: Equatable, Sendable {
    /// What the user chose. This is saved, and the next Start uses it.
    public private(set) var saved: EngineFlags
    /// What the window shows: the engine's values while it runs, otherwise `saved`.
    public private(set) var shown: EngineFlags

    public init(saved: EngineFlags) {
        self.saved = saved
        self.shown = saved
    }

    /// The user changed the window from `old` to `new`. Only the switches they changed are
    /// copied into `saved`. Returns true when `saved` changed and needs writing to disk.
    @discardableResult
    public mutating func userEdited(from old: EngineFlags, to new: EngineFlags) -> Bool {
        shown = new
        let merged = saved.applyingEdit(from: old, to: new)
        guard merged != saved else { return false }
        saved = merged
        return true
    }

    /// A running engine reported its switches. They are shown, never saved.
    public mutating func engineReported(_ flags: EngineFlags) {
        shown = flags
    }

    /// The engine is gone: the window goes back to the user's own switches.
    public mutating func engineGone() {
        shown = saved
    }
}

extension EngineFlags {
    /// One stored value of `EngineFlags` as it is written to JSON. Every switch is a Bool or a
    /// String today; a number is kept too so that a future setting is not lost by `applyingEdit`.
    private enum Field: Codable, Equatable {
        case bool(Bool)
        case number(Double)
        case text(String)

        init(from decoder: Decoder) throws {
            let value = try decoder.singleValueContainer()
            if let flag = try? value.decode(Bool.self) { self = .bool(flag) }
            else if let number = try? value.decode(Double.self) { self = .number(number) }
            else { self = .text(try value.decode(String.self)) }
        }

        func encode(to encoder: Encoder) throws {
            var value = encoder.singleValueContainer()
            switch self {
            case .bool(let flag): try value.encode(flag)
            case .number(let number): try value.encode(number)
            case .text(let text): try value.encode(text)
            }
        }
    }

    /// Every stored switch by its JSON name. Going through `Codable` means a switch added
    /// later is covered without a line here.
    private func fields() -> [String: Field]? {
        guard let data = try? JSONEncoder().encode(self) else { return nil }
        return try? JSONDecoder().decode([String: Field].self, from: data)
    }

    /// The names of the switches that differ between `self` and `other`, sorted.
    public func changedFields(comparedTo other: EngineFlags) -> [String] {
        guard let mine = fields(), let theirs = other.fields() else { return [] }
        return Set(mine.keys).union(theirs.keys).filter { mine[$0] != theirs[$0] }.sorted()
    }

    /// `self` with each switch that differs between `old` and `new` taken from `new`, and
    /// every other switch left as it is.
    public func applyingEdit(from old: EngineFlags, to new: EngineFlags) -> EngineFlags {
        guard var mine = fields(), let after = new.fields() else { return self }
        for key in new.changedFields(comparedTo: old) {
            if let value = after[key] { mine[key] = value }
        }
        guard let data = try? JSONEncoder().encode(mine),
              let merged = try? JSONDecoder().decode(EngineFlags.self, from: data) else { return self }
        return merged
    }
}
