import SwiftUI
import WizardModeCore

/// The deck settings and the last deck result, kept in step with the engine's run folder.
@MainActor
final class DeckSession: ObservableObject {
    @Published var settings: DeckSettings { didSet { if settings != oldValue, !adopting { save() } } }
    @Published var keepField: String
    @Published private(set) var status: DeckStatus?
    @Published private(set) var problem = ""
    private let control = DeckControl()
    private var adopting = false
    private var lastLocalEdit = Date.distantPast

    init() {
        let saved = control.settings()
        settings = saved
        keepField = saved.keep.joined(separator: ", ")
        status = control.status()
    }

    func poll() async {
        while !Task.isCancelled {
            status = control.status()
            let onDisk = control.settings()
            if onDisk != settings, Date().timeIntervalSince(lastLocalEdit) > 2 {
                // Changed from a terminal: show what the engine is using.
                adopting = true; settings = onDisk; keepField = onDisk.keep.joined(separator: ", "); adopting = false
            }
            try? await Task.sleep(nanoseconds: 1_000_000_000)
        }
    }

    func commitKeep() { settings.keep = DeckSettings.cardList(keepField) }

    func updateNow() {
        commitKeep()
        settings.updateNow = max(Date().timeIntervalSince1970, settings.updateNow + 1)
    }

    private func save() {
        lastLocalEdit = Date()
        do { try control.save(settings); problem = "" } catch { problem = error.localizedDescription }
    }
}

struct DeckSection: View {
    @StateObject private var session = DeckSession()
    let engineRunning: Bool

    var body: some View {
        Card(title: "Deck", systemImage: nil) {
            Toggle(isOn: $session.settings.auto) {
                OptionLabel(title: "Update the deck", detail: "Rebuilds it when a new spell is learned",
                            systemImage: "rectangle.stack.fill", school: .balance)
            }
            Toggle(isOn: $session.settings.dryRun) {
                Text("Dry run: only report the deck it would build").font(Theme.body(12.5, .semibold)).foregroundStyle(Theme.ink)
            }
            .padding(.leading, 38)
            TextField("Keep these cards (comma separated)", text: $session.keepField)
                .onSubmit { session.commitKeep() }
            HStack(alignment: .firstTextBaseline) {
                Label(session.problem.isEmpty ? (session.status?.headline ?? "No deck result yet") : session.problem, systemImage: "sparkles")
                    .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                Spacer()
                Button("Update now") { session.updateNow() }.disabled(!engineRunning)
            }
            if let deck = session.status?.deckLine {
                Text((session.status?.lastRun?.applied == true ? "Deck: " : "Deck it would build: ") + deck)
                    .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
        .task { await session.poll() }
    }
}
