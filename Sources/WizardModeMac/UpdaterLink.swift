import AppKit
import Foundation
import WizardModeCore

/// The window's side of the automatic updater (Tools/AutoUpdate/update.sh): what it last did,
/// and its two buttons, "Install and reopen" and "Go back to the previous version". Both only
/// run while the engine is stopped, and the script itself refuses while an engine or the game runs.
@MainActor
final class UpdaterLink: ObservableObject {
    @Published private(set) var state: UpdaterState?
    @Published private(set) var working = false
    /// What the last button press answered, when it did not end in a relaunch.
    @Published private(set) var answer: String?

    private let folder = UpdaterState.folder
    private var script: URL { folder.appendingPathComponent("update.sh") }

    init() {
        refreshScript()
    }

    /// Only the copy the updater installed has an updater to talk to.
    var isManagedCopy: Bool { state?.manages(appAt: Bundle.main.bundlePath) ?? false }

    func poll() async {
        while !Task.isCancelled {
            let latest = UpdaterState.load(from: folder)
            if latest != state { state = latest }
            try? await Task.sleep(nanoseconds: 5_000_000_000)
        }
    }

    func install() { run("--install") }
    func goBack() { run("--rollback") }

    private func run(_ mode: String) {
        guard !working, FileManager.default.isExecutableFile(atPath: "/bin/bash"),
              FileManager.default.fileExists(atPath: script.path) else { return }
        working = true; answer = nil
        let script = self.script
        Task.detached {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/bash")
            process.arguments = [script.path, mode]
            let output = Pipe()
            process.standardOutput = output; process.standardError = output
            var text = ""
            var ok = false
            do {
                try process.run()
                let data = output.fileHandleForReading.readDataToEndOfFile()
                process.waitUntilExit()
                text = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                ok = process.terminationStatus == 0
            } catch { text = error.localizedDescription }
            await MainActor.run { [text, ok] in self.finished(ok: ok, text: text) }
        }
    }

    private func finished(ok: Bool, text: String) {
        working = false
        state = UpdaterState.load(from: folder)
        guard ok else { answer = text.isEmpty ? "The updater did not finish." : text; return }
        // The copy at this path has just been swapped; open it and let this one go.
        let open = Process()
        open.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        open.arguments = ["-n", Bundle.main.bundleURL.path]
        try? open.run()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { NSApp.terminate(nil) }
    }

    /// The updater runs its own copy of update.sh, which an older updater never replaced. This
    /// app carries the copy from its own commit (scripts/build-app.sh) and puts it in place when it
    /// differs, so the updater's safety checks arrive with the app that needs them. Replaced by a
    /// rename, so a run in progress carries on with the copy it has read.
    private func refreshScript() {
        let files = FileManager.default
        guard files.fileExists(atPath: script.path),
              let bundled = Bundle.main.resourceURL?.appendingPathComponent("AutoUpdate/update.sh"),
              let fresh = try? Data(contentsOf: bundled), !fresh.isEmpty,
              (try? Data(contentsOf: script)) != fresh else { return }
        let next = folder.appendingPathComponent("update.sh.new")
        do {
            try fresh.write(to: next)
            try files.setAttributes([.posixPermissions: 0o755], ofItemAtPath: next.path)
            if rename(next.path, script.path) != 0 { try? files.removeItem(at: next) }
        } catch { try? files.removeItem(at: next) }
    }
}
