import AppKit
import SwiftUI
import WizardModeCore

/// A glossy "Aero" look: a sky-blue to emerald backdrop with a bright glare in one corner and a
/// green glow in the other, frosted glass panels with a white rim and a gloss band along the top,
/// dark text with a soft white halo, and glossy buttons whose top half catches the light.
/// Everything is drawn in code.
enum Theme {
    static func hex(_ value: UInt32, _ opacity: Double = 1) -> Color {
        Color(.sRGB, red: Double((value >> 16) & 0xFF) / 255, green: Double((value >> 8) & 0xFF) / 255,
              blue: Double(value & 0xFF) / 255, opacity: opacity)
    }

    // Backdrop
    static let sky = hex(0x00B4D8)
    static let deepSky = hex(0x0077B6)
    static let emerald = hex(0x047857)
    static let glow = hex(0x11B981)

    // Text
    static let ink = hex(0x0B1B2B)
    static let inkSoft = hex(0x2E4659)
    /// Text that sits straight on the backdrop.
    static let onSky = Color.white

    /// The thin bright edge of glass.
    static let rim = LinearGradient(colors: [.white.opacity(0.95), .white.opacity(0.55)], startPoint: .top, endPoint: .bottom)

    /// Each kind of thing has a colour. The names are kept from the game's schools.
    enum School {
        case fire, ice, storm, myth, life, death, balance

        var bright: Color {
            switch self {
            case .fire: return Theme.hex(0xE8562E)
            case .ice: return Theme.hex(0x1E9BE0)
            case .storm: return Theme.hex(0x7E57C2)
            case .myth: return Theme.hex(0xE09A12)
            case .life: return Theme.hex(0x2FB34A)
            case .death: return Theme.hex(0x5E6F82)
            case .balance: return Theme.hex(0xA8743F)
            }
        }

        var deep: Color {
            switch self {
            case .fire: return Theme.hex(0xA8341A)
            case .ice: return Theme.hex(0x0B5E9C)
            case .storm: return Theme.hex(0x4F2F94)
            case .myth: return Theme.hex(0x8A5A00)
            case .life: return Theme.hex(0x1B7A31)
            case .death: return Theme.hex(0x37444F)
            case .balance: return Theme.hex(0x6E4720)
            }
        }

        /// Glossy glass in this colour: a bright upper half with a crisp edge at the middle.
        var gem: LinearGradient {
            LinearGradient(stops: [
                .init(color: bright.mix(with: .white, by: 0.55), location: 0),
                .init(color: bright.mix(with: .white, by: 0.22), location: 0.48),
                .init(color: bright, location: 0.52),
                .init(color: bright.mix(with: deep, by: 0.55), location: 1)
            ], startPoint: .top, endPoint: .bottom)
        }
    }

    static let alarm = hex(0xD03A2A)

    static func title(_ size: CGFloat) -> Font { .system(size: size, weight: .light) }
    static func body(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font { .system(size: size, weight: weight) }
}

extension Color {
    /// Blends toward another colour; used for glass highlights.
    func mix(with other: Color, by amount: Double) -> Color {
        let a = NSColor(self).usingColorSpace(.sRGB) ?? .black, b = NSColor(other).usingColorSpace(.sRGB) ?? .white
        return Color(.sRGB, red: a.redComponent + (b.redComponent - a.redComponent) * amount,
                     green: a.greenComponent + (b.greenComponent - a.greenComponent) * amount,
                     blue: a.blueComponent + (b.blueComponent - a.blueComponent) * amount, opacity: 1)
    }
}

extension View {
    /// The soft white glow behind dark text on glass.
    func halo() -> some View { shadow(color: .white.opacity(0.75), radius: 5) }
    /// A light shadow under white text on the backdrop.
    func lift() -> some View { shadow(color: Theme.hex(0x003A5C, 0.45), radius: 2, y: 1) }
}

/// Sky blue to deep blue to emerald, with a white glare top left and a green glow bottom right.
struct AeroBackdrop: View {
    var body: some View {
        GeometryReader { geometry in
            let size = max(geometry.size.width, geometry.size.height)
            ZStack {
                LinearGradient(stops: [.init(color: Theme.sky, location: 0), .init(color: Theme.deepSky, location: 0.5),
                                       .init(color: Theme.emerald, location: 1)],
                               startPoint: .topLeading, endPoint: .bottomTrailing)
                RadialGradient(colors: [Theme.glow.opacity(0.35), Theme.glow.opacity(0)], center: UnitPoint(x: 0.85, y: 0.8),
                               startRadius: 0, endRadius: size * 0.45)
                RadialGradient(colors: [.white.opacity(0.5), .white.opacity(0)], center: UnitPoint(x: 0.15, y: 0.2),
                               startRadius: 0, endRadius: size * 0.35)
            }
        }
        .ignoresSafeArea()
    }
}

/// Frosted glass: a white wash, a gloss band along the top, a bright rim, a lit top edge and a
/// faint sky-blue glow inside the bottom edge.
struct GlassPanel: ViewModifier {
    var radius: CGFloat = 22
    /// How milky the glass is; the log uses more so its small text stays easy to read.
    var wash: Double = 1

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        content
            .background(
                ZStack(alignment: .top) {
                    shape.fill(LinearGradient(stops: [.init(color: .white.opacity(0.40 * wash), location: 0),
                                                      .init(color: .white.opacity(0.22 * wash), location: 0.6),
                                                      .init(color: .white.opacity(0.28 * wash), location: 1)],
                                              startPoint: UnitPoint(x: 0.33, y: 0), endPoint: UnitPoint(x: 0.67, y: 1)))
                    LinearGradient(colors: [.white.opacity(0.5), .white.opacity(0)], startPoint: .top, endPoint: .bottom)
                        .frame(height: 32)
                    LinearGradient(colors: [Theme.sky.opacity(0), Theme.sky.opacity(0.22)], startPoint: .center, endPoint: .bottom)
                }
                .clipShape(shape)
            )
            .overlay(shape.strokeBorder(.white.opacity(0.7), lineWidth: 1))
            .overlay(
                shape.inset(by: 1)
                    .stroke(LinearGradient(colors: [.white.opacity(0.95), .white.opacity(0)], startPoint: .top, endPoint: UnitPoint(x: 0.5, y: 0.12)),
                            lineWidth: 1)
                    .allowsHitTesting(false)
            )
            .shadow(color: Theme.hex(0x00304D, 0.25), radius: 14, y: 6)
            .environment(\.colorScheme, .light)
    }
}

extension View {
    func glassPanel(radius: CGFloat = 22, wash: Double = 1) -> some View { modifier(GlassPanel(radius: radius, wash: wash)) }
}

/// A glass panel with a heading.
struct Card<Content: View>: View {
    var title: String?
    var systemImage: String?
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let title {
                HStack(spacing: 6) {
                    if let systemImage { Image(systemName: systemImage) }
                    Text(title)
                }
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(Theme.ink)
                .halo()
            }
            content
        }
        .foregroundStyle(Theme.ink)
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .glassPanel()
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
        HStack(spacing: 2) {
            segment("OFF", selected: !isOn, school: .fire) { isOn = false }
            segment("ON", selected: isOn, school: .life) { isOn = true }
        }
        .padding(2)
        .background(
            Capsule().fill(LinearGradient(colors: [Theme.hex(0xC9D6E0, 0.9), Theme.hex(0xF4F8FB, 0.95)], startPoint: .top, endPoint: .bottom))
        )
        .overlay(Capsule().strokeBorder(Theme.hex(0x7F97AA, 0.8), lineWidth: 1))
        .saturation(isEnabled ? 1 : 0)
        .opacity(isEnabled ? 1 : 0.45)
        .animation(.easeOut(duration: 0.15), value: isOn)
        .fixedSize()
    }

    private func segment(_ title: String, selected: Bool, school: Theme.School, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 10.5, weight: .bold))
                .tracking(0.6)
                .foregroundStyle(selected ? Color.white : Theme.inkSoft.opacity(0.7))
                .shadow(color: selected ? school.deep.opacity(0.8) : .clear, radius: 0, y: -0.5)
                .frame(width: 40, height: 22)
                .background {
                    if selected {
                        Capsule().fill(school.gem)
                            .overlay(Capsule().strokeBorder(school.deep.opacity(0.7), lineWidth: 1))
                            .overlay(Capsule().inset(by: 1).stroke(.white.opacity(0.5), lineWidth: 0.5))
                            .shadow(color: school.bright.opacity(0.55), radius: 3)
                    }
                }
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .help(title == "ON" ? "Turn on" : "Turn off")
    }
}

/// A toggle's title with a glossy round icon and a one-line explanation.
struct OptionLabel: View {
    let title: String
    let detail: String
    let systemImage: String
    var school: Theme.School = .ice

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            Image(systemName: systemImage)
                .font(.system(size: 12, weight: .bold))
                .foregroundStyle(.white)
                .shadow(color: school.deep.opacity(0.8), radius: 0, y: -0.5)
                .frame(width: 28, height: 28)
                .background(Circle().fill(school.gem))
                .overlay(Circle().strokeBorder(school.deep.opacity(0.6), lineWidth: 1))
                .overlay(Circle().inset(by: 1).stroke(.white.opacity(0.55), lineWidth: 0.5))
                .shadow(color: school.bright.opacity(0.35), radius: 3, y: 1)
            VStack(alignment: .leading, spacing: 1) {
                Text(title).font(Theme.body(13.5, .semibold)).foregroundStyle(Theme.ink)
                Text(detail).font(Theme.body(11.5)).foregroundStyle(Theme.inkSoft).fixedSize(horizontal: false, vertical: true)
            }
            .halo()
        }
    }
}

/// A big glossy button, for Start and Stop.
struct GemButtonStyle: ButtonStyle {
    let school: Theme.School
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        let shape = RoundedRectangle(cornerRadius: 10, style: .continuous)
        configuration.label
            .font(.system(size: 15, weight: .semibold))
            .foregroundStyle(.white)
            .shadow(color: school.deep.opacity(0.9), radius: 1, y: -0.5)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 9)
            .background(shape.fill(school.gem).brightness(configuration.isPressed ? -0.06 : 0))
            .overlay(shape.strokeBorder(school.deep.opacity(0.75), lineWidth: 1))
            .overlay(shape.inset(by: 1).stroke(.white.opacity(0.5), lineWidth: 0.5))
            .shadow(color: school.bright.opacity(configuration.isPressed ? 0.2 : 0.45), radius: 6, y: 2)
            .saturation(isEnabled ? 1 : 0)
            .opacity(isEnabled ? 1 : 0.5)
            .contentShape(shape)
    }
}

/// What the engine is doing, in one word and a colour.
struct RunState: Equatable {
    let title: String
    let school: Theme.School
    let systemImage: String
    let live: Bool

    init(running: Bool, status: EngineStatus?, liveness: EngineLiveness.State = .running) {
        guard running else {
            title = "Stopped"; school = .death; systemImage = "pause.fill"; live = false; return
        }
        live = true
        switch liveness {
        case .starting: title = "Starting"; school = .storm; systemImage = "hourglass"; return
        case .busy: title = "Busy"; school = .storm; systemImage = "hourglass"; return
        case .stopping: title = "Detaching"; school = .balance; systemImage = "eject.fill"; return
        default: break
        }
        switch status?.phase {
        case "running":
            if status?.stuck != nil { title = "Stuck"; school = .myth; systemImage = "exclamationmark.triangle.fill" }
            else if status?.battle == true { title = "In a duel"; school = .fire; systemImage = "flame.fill" }
            else if status?.pauseText != nil { title = "Paused"; school = .balance; systemImage = "pause.circle.fill" }
            else if status?.recovering == true { title = "Recovering"; school = .ice; systemImage = "heart.fill" }
            else { title = "Running"; school = .life; systemImage = "play.fill" }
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
            .font(Theme.body(12, .semibold))
            .foregroundStyle(.white)
            .shadow(color: state.school.deep.opacity(0.9), radius: 0, y: -0.5)
            .padding(.horizontal, 11).padding(.vertical, 5)
            .background(Capsule().fill(state.school.gem))
            .overlay(Capsule().strokeBorder(.white.opacity(0.8), lineWidth: 1))
            .shadow(color: state.school.bright.opacity(glow ? 0.9 : 0.3), radius: glow ? 9 : 3)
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

/// A glossy bar with its numbers.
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
                Label(label, systemImage: systemImage).font(Theme.body(12, .semibold)).foregroundStyle(school.deep)
                Spacer()
                Text("\(value) / \(maximum)").font(Theme.body(12, .medium).monospacedDigit()).foregroundStyle(Theme.inkSoft)
            }
            .halo()
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(LinearGradient(colors: [Theme.hex(0xB9C8D4, 0.9), Theme.hex(0xE8EFF4, 0.95)], startPoint: .top, endPoint: .bottom))
                    Capsule().fill(school.gem)
                        .frame(width: max(10, (geometry.size.width - 2) * fraction))
                        .padding(1)
                }
                .overlay(Capsule().strokeBorder(Theme.hex(0x7F97AA, 0.8), lineWidth: 1))
            }
            .frame(height: 12)
            .animation(.easeOut(duration: 0.4), value: fraction)
        }
    }
}

/// A small glassy tag such as "Level 10".
struct Chip: View {
    let text: String
    let systemImage: String
    var school: Theme.School = .ice

    var body: some View {
        Label(text, systemImage: systemImage)
            .font(Theme.body(11.5, .semibold))
            .foregroundStyle(school.deep)
            .padding(.horizontal, 9).padding(.vertical, 3)
            .background(Capsule().fill(LinearGradient(colors: [.white.opacity(0.85), school.bright.opacity(0.18)], startPoint: .top, endPoint: .bottom)))
            .overlay(Capsule().strokeBorder(school.bright.opacity(0.55), lineWidth: 1))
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

    /// The colour each kind of line wears.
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
