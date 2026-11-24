import AppKit
import SwiftUI
import WizardModeCore

/// Feeds the window's live log from the engine's flight recorder (`run/actions.log`) and
/// events (`run/events.jsonl`). It only reads those files.
@MainActor
final class ActivityModel: ObservableObject {
    enum Filter: Hashable, CaseIterable {
        case all, movement, combat, quest, health, commands, engine, problems

        var label: String {
            switch self {
            case .all: return "All"
            case .movement: return "Moves"
            case .combat: return "Combat"
            case .quest: return "Quest"
            case .health: return "Health"
            case .commands: return "Keys & hooks"
            case .engine: return "Engine"
            case .problems: return "Problems"
            }
        }

        var school: Theme.School {
            switch self {
            case .all: return .myth
            case .movement: return ActivityEntry.Category.movement.school
            case .combat: return ActivityEntry.Category.combat.school
            case .quest: return ActivityEntry.Category.quest.school
            case .health: return ActivityEntry.Category.health.school
            case .commands: return ActivityEntry.Category.hook.school
            case .engine: return ActivityEntry.Category.engine.school
            case .problems: return .fire
            }
        }

        func includes(_ category: ActivityEntry.Category) -> Bool {
            switch self {
            case .all: return true
            case .movement: return category == .movement
            case .combat: return category == .combat
            case .quest: return category == .quest
            case .health: return category == .health
            case .commands: return category == .input || category == .hook
            case .engine: return category == .engine
            case .problems: return category == .problem
            }
        }
    }

    @Published private(set) var entries: [ActivityEntry] = []
    @Published private(set) var revision = 0
    @Published var follow = true
    @Published var filter: Filter = .all
    @Published var search = ""
    let runDirectory: URL
    private let feed: ActivityFeed
    private var started = false

    init(runDirectory: URL = DeimosEngine.defaultRunDirectory) {
        self.runDirectory = runDirectory
        feed = ActivityFeed(runDirectory: runDirectory)
    }

    var visible: [ActivityEntry] {
        let needle = search.trimmingCharacters(in: .whitespaces)
        return entries.filter { entry in
            filter.includes(entry.category)
                && (needle.isEmpty || entry.title.localizedCaseInsensitiveContains(needle)
                    || entry.detail.localizedCaseInsensitiveContains(needle))
        }
    }

    func count(for filter: Filter) -> Int { entries.reduce(0) { $0 + (filter.includes($1.category) ? 1 : 0) } }

    /// Twice a second, like the status readout.
    func run() async {
        if !started {
            started = true
            feed.start()
            publish()
        }
        while !Task.isCancelled {
            if feed.poll() { publish() }
            try? await Task.sleep(nanoseconds: 500_000_000)
        }
    }

    func clear() {
        feed.clear()
        publish()
    }

    func revealFiles() {
        let files = ["actions.log", "events.jsonl"].map { runDirectory.appendingPathComponent($0) }
            .filter { FileManager.default.fileExists(atPath: $0.path) }
        if files.isEmpty { NSWorkspace.shared.open(runDirectory) } else { NSWorkspace.shared.activateFileViewerSelecting(files) }
    }

    func copyVisible() {
        let text = visible.map { Self.plainLine($0) }.joined(separator: "\n")
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    static func plainLine(_ entry: ActivityEntry) -> String {
        "\(time.string(from: entry.date)) [\(entry.category.tag)] \(entry.title)" + (entry.count > 1 ? " ×\(entry.count)" : "")
            + (entry.detail.isEmpty ? "" : " · \(entry.detail)")
    }

    static let time: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss"
        return formatter
    }()

    private func publish() {
        entries = feed.entries
        revision = feed.revision
    }
}

/// The right half of the window: an adventure log on a parchment scroll. Everything the bot
/// does appears here, newest at the bottom, and it scrolls by itself.
struct ActivityLogView: View {
    @ObservedObject var model: ActivityModel
    let engineLive: Bool

    var body: some View {
        VStack(spacing: 12) {
            header
            filters
            scroll
            footer
        }
        .padding(.horizontal, 18).padding(.vertical, 16)
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 9) {
                    Text("Adventure Log")
                        .font(Theme.title(22))
                        .foregroundStyle(Theme.goldTrim)
                        .shadow(color: .black.opacity(0.6), radius: 0, y: 1.5)
                    if engineLive {
                        Text("LIVE")
                            .font(.system(size: 9.5, weight: .heavy, design: .rounded)).tracking(1)
                            .foregroundStyle(.white)
                            .padding(.horizontal, 7).padding(.vertical, 2)
                            .background(Capsule().fill(Theme.School.fire.gem))
                            .overlay(Capsule().strokeBorder(Theme.goldTrim, lineWidth: 1))
                    }
                }
                Text("Every move, cast and quest step, and each key, click and hook it sends")
                    .font(Theme.body(11.5, .medium)).foregroundStyle(Theme.starlight.opacity(0.75)).lineLimit(2)
            }
            Spacer(minLength: 8)
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").foregroundStyle(Theme.inkSoft)
                TextField("Search the log", text: $model.search)
                    .textFieldStyle(.plain).font(Theme.body(12, .medium)).foregroundStyle(Theme.ink).frame(width: 130)
                if !model.search.isEmpty {
                    Button { model.search = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).foregroundStyle(Theme.inkSoft)
                }
            }
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(Capsule().fill(Theme.parchment))
            .overlay(Capsule().strokeBorder(Theme.goldTrim, lineWidth: 1.5))
            .environment(\.colorScheme, .light)
        }
    }

    private var filters: some View {
        FlowLayout(spacing: 6, lineSpacing: 6) {
            ForEach(ActivityModel.Filter.allCases, id: \.self) { filter in
                FilterChip(title: filter.label, count: model.count(for: filter), school: filter.school,
                           selected: model.filter == filter) { model.filter = filter }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var scroll: some View {
        VStack(spacing: -7) {
            ScrollRod()
            log
                .goldFrame(radius: 6, corners: false)
                .padding(.horizontal, 10)
            ScrollRod()
        }
    }

    private var log: some View {
        let rows = model.visible
        return ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(rows) { entry in
                    ActivityRow(entry: entry).id(entry.id)
                }
            }
            .padding(.vertical, 10)
            .background(LogScrollPin(follow: $model.follow))
        }
        .overlay {
            if rows.isEmpty { emptyState }
        }
        .overlay(alignment: .bottom) {
            if !model.follow && !rows.isEmpty {
                Button { model.follow = true } label: { Label("Latest", systemImage: "arrow.down") }
                    .buttonStyle(SmallGemButtonStyle(school: .storm))
                    .padding(.bottom, 12)
                    .transition(.opacity)
            }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 8) {
            Image(systemName: "scroll")
                .font(.system(size: 30)).foregroundStyle(Theme.goldDark.opacity(0.7))
            Text(model.entries.isEmpty ? "The page is blank" : "Nothing matches")
                .font(Theme.title(16)).foregroundStyle(Theme.ink)
            Text(model.entries.isEmpty ? "Press Start. Every move, cast and command the bot sends is written here as it happens."
                                       : "Try another filter or clear the search.")
                .font(Theme.body(12, .medium)).foregroundStyle(Theme.inkSoft).multilineTextAlignment(.center).frame(maxWidth: 270)
        }
        .padding()
    }

    private var footer: some View {
        HStack(spacing: 10) {
            Toggle(isOn: $model.follow) {
                Text("Auto-scroll").font(Theme.body(12, .semibold)).foregroundStyle(Theme.starlight).fixedSize()
            }
            .fixedSize()
            .help("Keep the newest line in view. Scrolling up to read turns it off; scrolling to the bottom turns it back on.")
            Text("\(model.visible.count) of \(model.entries.count) lines")
                .font(Theme.body(11.5, .medium).monospacedDigit()).foregroundStyle(Theme.starlight.opacity(0.6))
                .lineLimit(1).truncationMode(.tail)
                .layoutPriority(-1)
            Spacer(minLength: 6)
            // Names on the buttons when there is room, icons alone in a narrow window.
            ViewThatFits(in: .horizontal) {
                footerButtons(named: true)
                footerButtons(named: false)
            }
        }
    }

    @ViewBuilder
    private func footerButtons(named: Bool) -> some View {
        let buttons = HStack(spacing: 8) {
            Button { model.copyVisible() } label: { Label("Copy", systemImage: "doc.on.doc") }
                .help("Copy the lines shown")
            Button { model.clear() } label: { Label("Clear", systemImage: "eraser") }
                .help("Empty this view. The log files are kept.")
            Button { model.revealFiles() } label: { Label("Show files", systemImage: "folder") }
                .help("Show actions.log and events.jsonl in Finder")
        }
        .buttonStyle(OutlineButtonStyle())
        .lineLimit(1)
        .fixedSize()
        if named { buttons.labelStyle(.titleAndIcon) } else { buttons.labelStyle(.iconOnly) }
    }
}

/// A wooden rod with gold knobs, for the top and bottom of the log scroll.
struct ScrollRod: View {
    var body: some View {
        HStack(spacing: -3) {
            knob
            Capsule()
                .fill(LinearGradient(colors: [Theme.hex(0xA8743A), Theme.hex(0xE3B46A), Theme.hex(0x8A5726), Theme.hex(0x5E3A17)],
                                     startPoint: .top, endPoint: .bottom))
                .overlay(Capsule().strokeBorder(Theme.goldDark, lineWidth: 1))
                .frame(height: 13)
            knob
        }
        .shadow(color: .black.opacity(0.5), radius: 3, y: 2)
        .zIndex(1)
    }

    private var knob: some View {
        Circle()
            .fill(RadialGradient(colors: [Theme.goldLight, Theme.gold, Theme.goldDark], center: .topLeading, startRadius: 1, endRadius: 14))
            .overlay(Circle().strokeBorder(Theme.goldDark, lineWidth: 1))
            .frame(width: 19, height: 19)
    }
}

struct FilterChip: View {
    let title: String
    let count: Int
    let school: Theme.School
    let selected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Circle().fill(school.gem).frame(width: 8, height: 8)
                    .overlay(Circle().strokeBorder(Theme.goldLight.opacity(0.8), lineWidth: 0.5))
                Text(title).font(Theme.body(11.5, selected ? .bold : .semibold))
                Text("\(count)").font(Theme.body(10, .semibold).monospacedDigit()).opacity(0.75)
            }
            .foregroundStyle(selected ? Color.white : Theme.starlight.opacity(0.85))
            .shadow(color: selected ? .black.opacity(0.4) : .clear, radius: 0, y: 1)
            .padding(.horizontal, 9).padding(.vertical, 4)
            .background(Capsule().fill(selected ? AnyShapeStyle(school.gem) : AnyShapeStyle(Color.white.opacity(0.07))))
            .overlay(Capsule().strokeBorder(selected ? AnyShapeStyle(Theme.goldTrim) : AnyShapeStyle(Theme.gold.opacity(0.35)), lineWidth: selected ? 1.5 : 1))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
    }
}

/// Small gold-outlined buttons on the night sky.
struct OutlineButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(Theme.body(11.5, .semibold))
            .foregroundStyle(Theme.goldLight)
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(Capsule().fill(Color.white.opacity(configuration.isPressed ? 0.16 : 0.06)))
            .overlay(Capsule().strokeBorder(Theme.gold.opacity(0.6), lineWidth: 1))
            .contentShape(Capsule())
    }
}

struct SmallGemButtonStyle: ButtonStyle {
    let school: Theme.School
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(Theme.body(12, .bold))
            .foregroundStyle(.white)
            .shadow(color: .black.opacity(0.4), radius: 0, y: 1)
            .padding(.horizontal, 12).padding(.vertical, 5)
            .background(Capsule().fill(school.gem))
            .overlay(Capsule().strokeBorder(Theme.goldTrim, lineWidth: 1.5))
            .shadow(color: .black.opacity(0.35), radius: 4, y: 2)
            .scaleEffect(configuration.isPressed ? 0.96 : 1)
    }
}

struct ActivityRow: View {
    let entry: ActivityEntry

    /// Title, repeat count and detail run on as one line of text, so the log stays dense.
    private var line: Text {
        let strong = entry.category == .problem || entry.category == .engine
        var text = Text(entry.title).font(Theme.body(12.5, strong ? .bold : .medium))
            .foregroundColor(entry.category == .problem ? Theme.alarm : Theme.ink)
        if entry.count > 1 {
            text = text + Text("  ×\(entry.count)").font(Theme.body(11.5, .bold).monospacedDigit()).foregroundColor(entry.category.school.deep)
        }
        if !entry.detail.isEmpty {
            text = text + Text("   " + entry.detail).font(Theme.body(11.5, .regular)).foregroundColor(Theme.inkSoft)
        }
        return text
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(ActivityModel.time.string(from: entry.date))
                .font(.system(size: 11, weight: .medium, design: .monospaced))
                .foregroundStyle(Theme.inkSoft)
            Text(entry.category.tag)
                .font(.system(size: 9, weight: .heavy, design: .rounded)).tracking(0.6)
                .foregroundStyle(.white)
                .shadow(color: .black.opacity(0.35), radius: 0, y: 0.5)
                .frame(width: 52)
                .padding(.vertical, 2)
                .background(Capsule().fill(entry.category == .problem
                                           ? AnyShapeStyle(LinearGradient(colors: [Theme.alarm.mix(with: .white, by: 0.3), Theme.alarm], startPoint: .top, endPoint: .bottom))
                                           : AnyShapeStyle(entry.category.school.gem)))
            line
                .lineLimit(3)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 18).padding(.vertical, 3.5)
        .background(entry.category == .problem ? Theme.alarm.opacity(0.09) : Color.clear)
        .contextMenu {
            Button("Copy line") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(ActivityModel.plainLine(entry), forType: .string)
            }
        }
    }
}

/// Keeps the log pinned to its newest line while auto-scroll is on, and works the switch for the
/// person: scrolling up to read turns auto-scroll off, scrolling back to the bottom turns it on.
/// It works on the scroll view under SwiftUI, because the lazy list only learns the real height
/// of its rows once it draws them, and a SwiftUI scroll-to then stops short of the end.
struct LogScrollPin: NSViewRepresentable {
    @Binding var follow: Bool

    func makeNSView(context: Context) -> PinView {
        let view = PinView()
        update(view)
        return view
    }

    func updateNSView(_ view: PinView, context: Context) { update(view) }

    private func update(_ view: PinView) {
        view.onUserScroll = { atBottom in if follow != atBottom { follow = atBottom } }
        let turnedOn = follow && !view.follow
        view.follow = follow
        if turnedOn { view.pinSoon() }
    }

    final class PinView: NSView {
        var follow = true
        var onUserScroll: ((Bool) -> Void)?
        private var observers: [NSObjectProtocol] = []
        private var wheelMonitor: Any?
        private var pinQueued = false

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            stopWatching()
            guard window != nil, let scrollView = enclosingScrollView, let document = scrollView.documentView else { return }
            document.postsFrameChangedNotifications = true
            observers.append(NotificationCenter.default.addObserver(forName: NSView.frameDidChangeNotification, object: document, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { if self?.follow == true { self?.pinSoon() } }
            })
            // Dragging the scroller.
            for name in [NSScrollView.didLiveScrollNotification, NSScrollView.didEndLiveScrollNotification] {
                observers.append(NotificationCenter.default.addObserver(forName: name, object: scrollView, queue: .main) { [weak self] _ in
                    MainActor.assumeIsolated { self?.reportPosition() }
                })
            }
            // A wheel or trackpad over the log, read after the scroll view has moved.
            wheelMonitor = NSEvent.addLocalMonitorForEvents(matching: .scrollWheel) { [weak self, weak scrollView] event in
                if let self, let scrollView, event.window === self.window,
                   scrollView.bounds.contains(scrollView.convert(event.locationInWindow, from: nil)), event.scrollingDeltaY != 0 {
                    DispatchQueue.main.async { self.reportPosition() }
                }
                return event
            }
            pinSoon()
        }

        private func stopWatching() {
            observers.forEach(NotificationCenter.default.removeObserver)
            observers = []
            if let wheelMonitor { NSEvent.removeMonitor(wheelMonitor) }
            wheelMonitor = nil
        }

        private var isAtBottom: Bool {
            guard let scrollView = enclosingScrollView, let document = scrollView.documentView else { return true }
            let visible = scrollView.contentView.documentVisibleRect
            return document.isFlipped ? visible.maxY >= document.frame.height - 30 : visible.minY <= 30
        }

        private func reportPosition() { onUserScroll?(isAtBottom) }

        /// Once per run of the main loop, however many rows arrived.
        func pinSoon() {
            guard !pinQueued else { return }
            pinQueued = true
            DispatchQueue.main.async { [weak self] in
                self?.pinQueued = false
                self?.pin()
            }
        }

        private func pin() {
            guard follow, let scrollView = enclosingScrollView, let document = scrollView.documentView else { return }
            let clip = scrollView.contentView
            let bottom = document.isFlipped ? max(0, document.frame.height - clip.bounds.height + scrollView.contentInsets.bottom) : 0
            guard abs(clip.bounds.origin.y - bottom) > 0.5 else { return }
            clip.scroll(to: NSPoint(x: clip.bounds.origin.x, y: bottom))
            scrollView.reflectScrolledClipView(clip)
        }

        deinit {
            observers.forEach(NotificationCenter.default.removeObserver)
            if let wheelMonitor { NSEvent.removeMonitor(wheelMonitor) }
        }
    }
}

/// Lays chips out left to right and wraps them onto a new line when the row is full.
struct FlowLayout: Layout {
    var spacing: CGFloat = 6
    var lineSpacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, lineHeight: CGFloat = 0, widest: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x > 0, x + size.width > width { x = 0; y += lineHeight + lineSpacing; lineHeight = 0 }
            x += size.width + spacing
            lineHeight = max(lineHeight, size.height)
            widest = max(widest, x - spacing)
        }
        return CGSize(width: proposal.width ?? widest, height: y + lineHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, lineHeight: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x > bounds.minX, x + size.width > bounds.maxX { x = bounds.minX; y += lineHeight + lineSpacing; lineHeight = 0 }
            view.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            lineHeight = max(lineHeight, size.height)
        }
    }
}
