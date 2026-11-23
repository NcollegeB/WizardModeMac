import AppKit

/// Exercises a reversible game control and verifies both state transitions.
public enum BackpackCheck {
    public static func run() async throws -> String {
        let log = GameLogReader()
        let initial = try log.poll()
        guard initial.inWizardCity, initial.duel == nil else { return "This check needs a wizard outside combat in Wizard City." }
        let windows = try await WindowVision.discover()
        guard windows.count == 1, let window = windows.first,
              let front = NSWorkspace.shared.frontmostApplication?.processIdentifier, front != window.pid else {
            return "Switch to another app with the game still open and the gameplay HUD visible."
        }
        _ = try await WindowVision.observe(window)
        guard try await WindowVision.observePanel(.backpack, in: window) == nil else { return "Close the backpack before testing." }
        let openReceipt = try await OfficialWindowKeys.shared.perform(.diagnosticBackpack, in: window)
        guard openReceipt.keyUpQueued, try await waitForPanel(in: window, visible: true) else {
            return "The game did not show a backpack after the key press."
        }
        let state = try log.poll()
        guard state.duel == nil, state.zone == initial.zone, WindowVision.isCurrent(window),
              NSWorkspace.shared.frontmostApplication?.processIdentifier != window.pid else {
            return "The backpack opened. The game state changed before restoration."
        }
        let closeReceipt = try await OfficialWindowKeys.shared.perform(.diagnosticBackpack, in: window)
        guard closeReceipt.keyUpQueued, try await waitForPanel(in: window, visible: false) else {
            return "The backpack opened. Closing it could not be verified."
        }
        _ = try await WindowVision.observe(window)
        return "Verified that the backpack opened and closed in the background."
    }

    private static func waitForPanel(in window: WizardWindow, visible: Bool) async throws -> Bool {
        for _ in 0..<5 {
            try await Task.sleep(nanoseconds: 180_000_000)
            let panel = try await WindowVision.observePanel(.backpack, in: window)
            if (panel != nil) == visible { return true }
        }
        return false
    }
}
