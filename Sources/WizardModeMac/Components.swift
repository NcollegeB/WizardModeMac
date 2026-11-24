import AppKit
import SwiftUI
import WizardModeCore

/// A storybook look in the spirit of the game's own interface: a night-sky backdrop, parchment
/// panels in gold frames, gem buttons and the seven school colours. Everything here is drawn in
/// code; no art, fonts or logos from the game are used.
enum Theme {
    static func hex(_ value: UInt32, _ opacity: Double = 1) -> Color {
        Color(.sRGB, red: Double((value >> 16) & 0xFF) / 255, green: Double((value >> 8) & 0xFF) / 255,
              blue: Double(value & 0xFF) / 255, opacity: opacity)
    }

    // Night sky
    static let night = hex(0x0D1636)
    static let nightMid = hex(0x1B2A63)
    static let nightViolet = hex(0x2A1C58)
    static let starlight = hex(0xF6E9C8)

    // Parchment and ink
    static let parchment = hex(0xF8EDCF)
    static let parchmentDeep = hex(0xEBD6A6)
    static let parchmentEdge = hex(0xD6B97C)
    static let ink = hex(0x3A2410)
    static let inkSoft = hex(0x6F5434)

    // Gold trim
    static let gold = hex(0xE6B44A)
    static let goldLight = hex(0xFFE39A)
    static let goldDark = hex(0x8E6119)
    static let goldTrim = LinearGradient(colors: [goldLight, gold, goldDark, gold], startPoint: .topLeading, endPoint: .bottomTrailing)

    /// The seven schools, each with a bright colour for fills and a deeper one for text on parchment.
    enum School {
        case fire, ice, storm, myth, life, death, balance

        var bright: Color {
            switch self {
            case .fire: return Theme.hex(0xEE5A2F)
            case .ice: return Theme.hex(0x4FC3F0)
            case .storm: return Theme.hex(0x9257E0)
            case .myth: return Theme.hex(0xE9B824)
            case .life: return Theme.hex(0x4DBA4F)
            case .death: return Theme.hex(0x6A7080)
            case .balance: return Theme.hex(0xC07A3C)
            }
        }

        var deep: Color {
            switch self {
            case .fire: return Theme.hex(0xB23A14)
            case .ice: return Theme.hex(0x16739F)
            case .storm: return Theme.hex(0x6431AE)
            case .myth: return Theme.hex(0x8F6300)
            case .life: return Theme.hex(0x2C7A31)
            case .death: return Theme.hex(0x464B58)
            case .balance: return Theme.hex(0x87501F)
            }
        }

        var gem: LinearGradient {
            LinearGradient(colors: [bright.mix(with: .white, by: 0.35), bright, deep], startPoint: .top, endPoint: .bottom)
        }
    }

    static let alarm = hex(0xC62F2F)

    static func title(_ size: CGFloat) -> Font { .custom("Luminari", size: size) }
    static func body(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font { .custom("Avenir Next", size: size).weight(weight) }
}

extension Color {
    /// Blends toward another colour; used for gem highlights.
    func mix(with other: Color, by amount: Double) -> Color {
        let a = NSColor(self).usingColorSpace(.sRGB) ?? .black, b = NSColor(other).usingColorSpace(.sRGB) ?? .white
        return Color(.sRGB, red: a.redComponent + (b.redComponent - a.redComponent) * amount,
                     green: a.greenComponent + (b.greenComponent - a.greenComponent) * amount,
                     blue: a.blueComponent + (b.blueComponent - a.blueComponent) * amount, opacity: 1)
    }
}

/// Deep blue sky with scattered stars and a few sparkles.
struct NightSky: View {
    var body: some View {
        ZStack {
            LinearGradient(colors: [Theme.night, Theme.nightMid, Theme.nightViolet], startPoint: .top, endPoint: .bottom)
            RadialGradient(colors: [Theme.hex(0x5B6FD8, 0.35), .clear], center: .topTrailing, startRadius: 10, endRadius: 520)
            Canvas { context, size in
                var seed: UInt64 = 0x5EED_CAFE
                func next() -> Double {
                    seed = seed &* 6364136223846793005 &+ 1442695040888963407
                    return Double(seed >> 33) / Double(1 << 31)
                }
                for _ in 0..<140 {
                    let x = next() * size.width, y = next() * size.height, r = 0.4 + next() * 1.3, a = 0.15 + next() * 0.6
                    context.fill(Path(ellipseIn: CGRect(x: x, y: y, width: r, height: r)), with: .color(Theme.starlight.opacity(a)))
                }
                for _ in 0..<9 {
                    let center = CGPoint(x: next() * size.width, y: next() * size.height), arm = 3 + next() * 4
                    context.fill(Sparkle(arm: arm).path(in: CGRect(x: center.x - arm, y: center.y - arm, width: arm * 2, height: arm * 2)),
                                 with: .color(Theme.goldLight.opacity(0.35 + next() * 0.4)))
                }
            }
        }
        .ignoresSafeArea()
    }
}

/// A four-pointed star.
struct Sparkle: Shape {
    var arm: CGFloat = 6
    func path(in rect: CGRect) -> Path {
        let c = CGPoint(x: rect.midX, y: rect.midY), r = min(rect.width, rect.height) / 2, w = r * 0.22
        var path = Path()
        path.move(to: CGPoint(x: c.x, y: c.y - r))
        path.addQuadCurve(to: CGPoint(x: c.x + r, y: c.y), control: CGPoint(x: c.x + w, y: c.y - w))
        path.addQuadCurve(to: CGPoint(x: c.x, y: c.y + r), control: CGPoint(x: c.x + w, y: c.y + w))
        path.addQuadCurve(to: CGPoint(x: c.x - r, y: c.y), control: CGPoint(x: c.x - w, y: c.y + w))
        path.addQuadCurve(to: CGPoint(x: c.x, y: c.y - r), control: CGPoint(x: c.x - w, y: c.y - w))
        return path
    }
}

/// Parchment inside a double gold frame with a sparkle at each corner.
struct GoldFrame: ViewModifier {
    var radius: CGFloat = 14
    var fill: AnyShapeStyle = AnyShapeStyle(LinearGradient(colors: [Theme.parchment, Theme.parchmentDeep], startPoint: .top, endPoint: .bottom))
    var corners = true

    func body(content: Content) -> some View {
        content
            .background(RoundedRectangle(cornerRadius: radius, style: .continuous).fill(fill))
            .overlay(
                RoundedRectangle(cornerRadius: radius - 4, style: .continuous)
                    .strokeBorder(Theme.goldDark.opacity(0.55), lineWidth: 1)
                    .padding(4)
            )
            .overlay(RoundedRectangle(cornerRadius: radius, style: .continuous).strokeBorder(Theme.goldTrim, lineWidth: 2.5))
            .overlay {
                if corners {
                    GeometryReader { geometry in
                        let s: CGFloat = 11
                        ForEach(0..<4, id: \.self) { index in
                            Sparkle()
                                .fill(Theme.goldTrim)
                                .overlay(Sparkle().stroke(Theme.goldDark, lineWidth: 0.6))
                                .frame(width: s, height: s)
                                .position(x: index % 2 == 0 ? 5 : geometry.size.width - 5, y: index < 2 ? 5 : geometry.size.height - 5)
                        }
                    }
                    .allowsHitTesting(false)
                }
            }
            .shadow(color: .black.opacity(0.45), radius: 8, y: 4)
            .environment(\.colorScheme, .light)
    }
}

extension View {
    func goldFrame(radius: CGFloat = 14, corners: Bool = true) -> some View { modifier(GoldFrame(radius: radius, corners: corners)) }
}

/// A parchment panel with a storybook heading.
struct Card<Content: View>: View {
    var title: String?
    var systemImage: String?
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let title { Flourish(title: title, systemImage: systemImage) }
            content
        }
        .foregroundStyle(Theme.ink)
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .goldFrame()
    }
}

/// A heading with gold rules on either side: ─── ✦ Automation ✦ ───
struct Flourish: View {
    let title: String
    var systemImage: String?
    var color: Color = Theme.ink

    var body: some View {
        HStack(spacing: 7) {
            rule
            Sparkle().fill(Theme.gold).frame(width: 8, height: 8)
            if let systemImage { Image(systemName: systemImage).font(.system(size: 11, weight: .bold)).foregroundStyle(Theme.goldDark) }
            Text(title).font(Theme.title(15)).foregroundStyle(color).fixedSize()
            Sparkle().fill(Theme.gold).frame(width: 8, height: 8)
            rule
        }
    }

    private var rule: some View {
        LinearGradient(colors: [Theme.gold.opacity(0), Theme.gold, Theme.goldDark.opacity(0.6)], startPoint: .leading, endPoint: .trailing)
            .frame(height: 1.5)
    }
}

/// Every toggle in the window shows two clear buttons, OFF and ON, instead of a checkbox.
/// Applied once to the whole panel, so a toggle added anywhere inside gets it too.
struct OnOffToggleStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(alignment: .center, spacing: 12) {
            configuration.label
                .frame(maxWidth: .infinity, alignment: .leading)
            OnOffSwitch(isOn: configuration.$isOn)
        }
        .accessibilityRepresentation {
            Toggle(isOn: configuration.$isOn) { configuration.label }
        }
    }
}

struct OnOffSwitch: View {
    @Binding var isOn: Bool
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        HStack(spacing: 3) {
            segment("OFF", selected: !isOn, school: .fire) { isOn = false }
            segment("ON", selected: isOn, school: .life) { isOn = true }
        }
        .padding(3)
        .background(Capsule().fill(LinearGradient(colors: [Theme.hex(0x2B1A0B, 0.85), Theme.hex(0x4A3016, 0.85)], startPoint: .top, endPoint: .bottom)))
        .overlay(Capsule().strokeBorder(Theme.goldTrim, lineWidth: 1.5))
        .saturation(isEnabled ? 1 : 0)
        .opacity(isEnabled ? 1 : 0.45)
        .animation(.easeOut(duration: 0.15), value: isOn)
        .fixedSize()
    }

    private func segment(_ title: String, selected: Bool, school: Theme.School, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 10.5, weight: .heavy, design: .rounded))
                .tracking(0.8)
                .foregroundStyle(selected ? Color.white : Theme.parchmentDeep.opacity(0.55))
                .shadow(color: selected ? .black.opacity(0.35) : .clear, radius: 0, y: 1)
                .frame(width: 40, height: 22)
                .background {
                    if selected {
                        Capsule().fill(school.gem)
                            .overlay(Capsule().fill(LinearGradient(colors: [.white.opacity(0.45), .clear], startPoint: .top, endPoint: .center)).padding(1.5))
                            .shadow(color: school.bright.opacity(0.6), radius: 3)
                    }
                }
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .help(title == "ON" ? "Turn on" : "Turn off")
    }
}

/// A toggle's title with a school-coloured gem icon and a one-line explanation.
struct OptionLabel: View {
    let title: String
    let detail: String
    let systemImage: String
    var school: Theme.School = .myth

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            Image(systemName: systemImage)
                .font(.system(size: 12, weight: .bold))
                .foregroundStyle(.white)
                .shadow(color: .black.opacity(0.3), radius: 0, y: 1)
                .frame(width: 28, height: 28)
                .background(Circle().fill(school.gem))
                .overlay(Circle().strokeBorder(Theme.goldTrim, lineWidth: 1.5))
            VStack(alignment: .leading, spacing: 0) {
                Text(title).font(Theme.body(13.5, .bold)).foregroundStyle(Theme.ink)
                Text(detail).font(Theme.body(11.5, .medium)).foregroundStyle(Theme.inkSoft).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

/// A big gem button with a gold rim, for Start and Stop.
struct GemButtonStyle: ButtonStyle {
    let school: Theme.School
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(Theme.title(17))
            .foregroundStyle(.white)
            .shadow(color: .black.opacity(0.45), radius: 0, y: 1)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 9)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous).fill(school.gem)
                    .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(LinearGradient(colors: [.white.opacity(0.4), .clear], startPoint: .top, endPoint: .center)).padding(2))
            )
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Theme.goldTrim, lineWidth: 2.5))
            .shadow(color: school.bright.opacity(configuration.isPressed ? 0.2 : 0.5), radius: 6, y: 2)
            .scaleEffect(configuration.isPressed ? 0.98 : 1)
            .saturation(isEnabled ? 1 : 0)
            .opacity(isEnabled ? 1 : 0.5)
            .contentShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

/// What the engine is doing, in one word and a school colour.
struct RunState: Equatable {
    let title: String
    let school: Theme.School
    let systemImage: String
    let live: Bool

    init(running: Bool, status: EngineStatus?) {
        guard running else {
            title = "Stopped"; school = .death; systemImage = "moon.zzz.fill"; live = false; return
        }
        live = true
        switch status?.phase {
        case "running":
            if status?.stuck != nil { title = "Stuck"; school = .myth; systemImage = "exclamationmark.triangle.fill" }
            else if status?.battle == true { title = "In a duel"; school = .fire; systemImage = "flame.fill" }
            else if status?.recovering == true { title = "Recovering"; school = .ice; systemImage = "heart.fill" }
            else { title = "Running"; school = .life; systemImage = "sparkles" }
        case "stopping": title = "Detaching"; school = .balance; systemImage = "eject.fill"
        case "attaching": title = "Attaching"; school = .storm; systemImage = "link"
        case "starting the game and logging in": title = "Logging in"; school = .storm; systemImage = "key.fill"
        default: title = "Waiting"; school = .storm; systemImage = "hourglass"
        }
    }
}

struct StatusPill: View {
    let state: RunState
    @State private var glow = false

    var body: some View {
        Label(state.title, systemImage: state.systemImage)
            .font(Theme.body(12, .bold))
            .foregroundStyle(.white)
            .shadow(color: .black.opacity(0.4), radius: 0, y: 1)
            .padding(.horizontal, 11).padding(.vertical, 5)
            .background(Capsule().fill(state.school.gem))
            .overlay(Capsule().strokeBorder(Theme.goldTrim, lineWidth: 1.5))
            .shadow(color: state.school.bright.opacity(glow ? 0.9 : 0.25), radius: glow ? 9 : 3)
            .fixedSize()
            .onAppear { animate() }
            .onChange(of: state.live) { animate() }
    }

    private func animate() {
        glow = false
        guard state.live else { return }
        withAnimation(.easeInOut(duration: 1.2).repeatForever(autoreverses: true)) { glow = true }
    }
}

/// A gold-framed bar, like the health globe's numbers laid flat.
struct MeterBar: View {
    let label: String
    let value: Int
    let maximum: Int
    let systemImage: String
    var school: Theme.School = .fire

    private var fraction: Double { maximum > 0 ? min(1, max(0, Double(value) / Double(maximum))) : 0 }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Label(label, systemImage: systemImage).font(Theme.body(12, .bold)).foregroundStyle(school.deep)
                Spacer()
                Text("\(value) / \(maximum)").font(Theme.body(12, .semibold).monospacedDigit()).foregroundStyle(Theme.inkSoft)
            }
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.hex(0x2B1A0B, 0.75))
                    Capsule().fill(school.gem)
                        .overlay(Capsule().fill(LinearGradient(colors: [.white.opacity(0.45), .clear], startPoint: .top, endPoint: .center)).padding(1))
                        .frame(width: max(8, (geometry.size.width - 4) * fraction))
                        .padding(2)
                }
                .overlay(Capsule().strokeBorder(Theme.goldTrim, lineWidth: 1.5))
            }
            .frame(height: 13)
            .animation(.easeOut(duration: 0.4), value: fraction)
        }
    }
}

/// A small gold-rimmed tag such as "Level 10".
struct Chip: View {
    let text: String
    let systemImage: String
    var school: Theme.School = .myth

    var body: some View {
        Label(text, systemImage: systemImage)
            .font(Theme.body(11.5, .bold))
            .foregroundStyle(school.deep)
            .padding(.horizontal, 9).padding(.vertical, 3)
            .background(Capsule().fill(school.bright.opacity(0.16)))
            .overlay(Capsule().strokeBorder(Theme.gold.opacity(0.8), lineWidth: 1))
    }
}

extension ActivityEntry.Category {
    var label: String {
        switch self {
        case .movement: return "Moves"
        case .combat: return "Combat"
        case .quest: return "Quest"
        case .health: return "Health"
        case .input: return "Keys & clicks"
        case .hook: return "Hooks"
        case .engine: return "Engine"
        case .problem: return "Problems"
        }
    }

    var tag: String {
        switch self {
        case .movement: return "MOVE"
        case .combat: return "DUEL"
        case .quest: return "QUEST"
        case .health: return "HEALTH"
        case .input: return "INPUT"
        case .hook: return "HOOK"
        case .engine: return "ENGINE"
        case .problem: return "ALERT"
        }
    }

    /// Each kind of line wears a school's colour.
    var school: Theme.School {
        switch self {
        case .movement: return .storm
        case .combat: return .fire
        case .quest: return .myth
        case .health: return .life
        case .input: return .balance
        case .hook: return .death
        case .engine: return .ice
        case .problem: return .fire
        }
    }

    var color: Color { self == .problem ? Theme.alarm : school.bright }
}
