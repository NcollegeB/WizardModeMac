import Foundation
import WizardModeCore

/// Every macOS notification of the app goes through here (NoticeGate folds repeats and bursts).
@MainActor
enum Notices {
    private static var gate = NoticeGate()

    /// Posted through the system's script runner, which needs no permission prompt of its own.
    static func post(_ text: String) {
        guard let notice = gate.admit(text) else { return }
        let quoted = notice.text.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"")
        let run = Process()
        run.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        run.arguments = ["-e", "display notification \"\(quoted)\" with title \"WizardModeMac\"" + (notice.sound ? " sound name \"Glass\"" : "")]
        try? run.run()
    }
}
