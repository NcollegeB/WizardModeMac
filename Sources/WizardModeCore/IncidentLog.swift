import Foundation

/// A record of something that stopped unexpectedly: the engine, the game, Wine or this app.
/// The user asked (2026-11-26) that every "quit unexpectedly" be logged with what quit and why,
/// so each one can be traced and fixed. Records are JSON lines in `run/incidents.jsonl`.
public struct Incident: Codable, Equatable, Sendable {
    public var time: Double
    /// "engine", "game", "wine" or "app"
    public var component: String
    public var summary: String
    public var details: [String: String]
    public var lines: [String]

    public init(time: Double = Date().timeIntervalSince1970, component: String, summary: String,
                details: [String: String] = [:], lines: [String] = []) {
        self.time = time; self.component = component; self.summary = summary; self.details = details; self.lines = lines
    }
}

public enum IncidentLog {
    public static func file(in runDirectory: URL) -> URL { runDirectory.appendingPathComponent("incidents.jsonl") }

    /// Appends one record. Never throws: logging must not take anything else down.
    public static func record(_ incident: Incident, runDirectory: URL) {
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        guard var data = try? encoder.encode(incident) else { return }
        data.append(0x0A)
        let url = file(in: runDirectory)
        try? FileManager.default.createDirectory(at: runDirectory, withIntermediateDirectories: true)
        if let handle = try? FileHandle(forWritingTo: url) {
            defer { try? handle.close() }
            _ = try? handle.seekToEnd()
            try? handle.write(contentsOf: data)
        } else {
            try? data.write(to: url)
        }
    }

    public static func recent(runDirectory: URL, limit: Int = 50) -> [Incident] {
        guard let text = try? String(contentsOf: file(in: runDirectory), encoding: .utf8) else { return [] }
        let decoder = JSONDecoder()
        return text.split(separator: "\n").suffix(limit).compactMap { try? decoder.decode(Incident.self, from: Data($0.utf8)) }
    }

    /// The last `count` lines of a text file (the engine log, the events), or [] when unreadable.
    public static func tail(of url: URL, count: Int) -> [String] {
        guard let text = try? String(contentsOf: url, encoding: .utf8) else { return [] }
        return Array(text.split(separator: "\n", omittingEmptySubsequences: true).suffix(count).map(String.init))
    }

    /// What an engine that went away without saying why left behind.
    public static func engineStop(status: EngineStatus?, runDirectory: URL) -> Incident {
        var details: [String: String] = [:]
        if let status {
            details["phase"] = status.phase
            details["stopReason"] = status.stopReason ?? ""
            details["statusAge"] = String(format: "%.1f", Date().timeIntervalSince1970 - status.updated)
            details["objective"] = status.objective ?? ""
            details["zone"] = status.zone ?? ""
        }
        let lines = tail(of: runDirectory.appendingPathComponent("engine.log"), count: 30)
            + tail(of: runDirectory.appendingPathComponent("events.jsonl"), count: 10).map { String($0.prefix(300)) }
        return Incident(component: "engine", summary: "The engine stopped without a reason", details: details, lines: lines)
    }

    /// Process names whose macOS crash reports belong to this setup.
    public static let watchedProcesses = ["WizardModeMac", "wine", "wineloader", "WizardGraphicalClient", "pyrun"]

    /// Crash reports in `directory` newer than `since` for the watched processes, oldest first.
    public static func newCrashReports(in directory: URL, since: Date) -> [URL] {
        let keys: [URLResourceKey] = [.contentModificationDateKey]
        guard let items = try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: keys) else { return [] }
        return items.filter { url in
            let name = url.lastPathComponent
            guard name.hasSuffix(".ips"), watchedProcesses.contains(where: { name.lowercased().hasPrefix($0.lowercased()) }) else { return false }
            let date = (try? url.resourceValues(forKeys: Set(keys)).contentModificationDate) ?? .distantPast
            return date > since
        }.sorted { a, b in
            ((try? a.resourceValues(forKeys: Set(keys)).contentModificationDate) ?? .distantPast)
                < ((try? b.resourceValues(forKeys: Set(keys)).contentModificationDate) ?? .distantPast)
        }
    }

    /// Process, exception and the top of the crashed thread from a macOS .ips crash report
    /// (a JSON header line, then a JSON body).
    public static func crash(fromReport text: String) -> Incident? {
        let parts = text.split(separator: "\n", maxSplits: 1, omittingEmptySubsequences: false)
        guard parts.count == 2,
              let header = try? JSONSerialization.jsonObject(with: Data(parts[0].utf8)) as? [String: Any],
              let body = try? JSONSerialization.jsonObject(with: Data(parts[1].utf8)) as? [String: Any] else { return nil }
        let process = (header["app_name"] as? String) ?? (header["name"] as? String) ?? (body["procName"] as? String) ?? "?"
        let exception = body["exception"] as? [String: Any]
        let type = (exception?["type"] as? String) ?? ""
        let signal = (exception?["signal"] as? String) ?? ""
        var frames: [String] = []
        if let threads = body["threads"] as? [[String: Any]], let faulting = body["faultingThread"] as? Int,
           faulting >= 0, faulting < threads.count, let list = threads[faulting]["frames"] as? [[String: Any]] {
            frames = list.prefix(8).compactMap { $0["symbol"] as? String }
        }
        let lower = process.lowercased()
        let component = lower.hasPrefix("wizardmodemac") ? "app" : lower.hasPrefix("wizardgraphicalclient") ? "game" : "wine"
        let first = frames.first.map { " · \($0)" } ?? ""
        return Incident(component: component, summary: "\(process) quit unexpectedly: \(type) \(signal)\(first)",
                        details: ["process": process, "exception": type, "signal": signal,
                                  "time": (header["timestamp"] as? String) ?? ""],
                        lines: frames)
    }
}
