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
        DisclosureGroup("Deck") {
            VStack(alignment: .leading, spacing: 8) {
                Toggle("Update deck automatically", isOn: $session.settings.auto)
                Toggle("Dry run: only log the deck it would build", isOn: $session.settings.dryRun)
                TextField("Keep these cards (comma separated)", text: $session.keepField)
                    .onSubmit { session.commitKeep() }
                HStack(alignment: .firstTextBaseline) {
                    Text(session.problem.isEmpty ? (session.status?.headline ?? "No deck result yet") : session.problem)
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                    Spacer()
                    Button("Update deck now") { session.updateNow() }.disabled(!engineRunning)
                }
                if let deck = session.status?.deckLine {
                    Text((session.status?.lastRun?.applied == true ? "Deck: " : "Deck it would build: ") + deck)
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
                Text("Rebuilds the deck when the spellbook changes: your school's strongest attacks, a blade, a trap and a heal. Treasure cards and item cards are left alone. The spellbook opens for a few seconds while it works.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }.padding(.top, 6)
        }
        .task { await session.poll() }
    }
}
