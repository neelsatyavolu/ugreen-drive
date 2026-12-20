import AppKit
import SwiftUI

/// Drive Blue (DESIGN.md, the same tokens as the Drive web app): warm off-black
/// canvas or warm paper, four text steps, one blue: filled for the one primary
/// action and progress, light for links, icons and focus. ok/danger/warn are
/// for state only. Newsreader for what people read (wordmark, headlines),
/// Geist for controls and UI copy, Geist Mono for every number and path, and
/// for section labels in tracked caps. Flat: hairlines and luminance steps,
/// 6px buttons, inputs and panels, 4px chips; one rule per edge.
enum Brand {
    /// Buttons, inputs and rows.
    static let radius: CGFloat = 6
    /// Chips and small icon buttons.
    static let chipRadius: CGFloat = 4
    /// Panels and wells.
    static let panelRadius: CGFloat = 6

    static var control: RoundedRectangle { RoundedRectangle(cornerRadius: radius, style: .continuous) }
    static var panel: RoundedRectangle { RoundedRectangle(cornerRadius: panelRadius, style: .continuous) }
    static var chip: RoundedRectangle { RoundedRectangle(cornerRadius: chipRadius, style: .continuous) }

    // Surfaces
    static let background = Color.dynamic(dark: .hex(0x0E0E0D), light: .hex(0xF7F5EF))
    static let card = Color.dynamic(dark: .hex(0x141413), light: .hex(0xFBFAF6))
    static let secondary = Color.dynamic(dark: .hex(0x1A1A18), light: .hex(0xEFECE4)) // hover
    static let deep = Color.dynamic(dark: .hex(0x090908), light: .hex(0x141413))

    // Text: ink → body → muted → stone (disabled only)
    static let foreground = Color.dynamic(dark: .hex(0xF2F0EA), light: .hex(0x16161A))
    static let body = Color.dynamic(dark: .hex(0xF2F0EA, alpha: 0.86), light: .hex(0x16161A, alpha: 0.86))
    static let muted = Color.dynamic(dark: .hex(0xF2F0EA, alpha: 0.55), light: .hex(0x16161A, alpha: 0.64))
    static let stone = Color.dynamic(dark: .hex(0xF2F0EA, alpha: 0.28), light: .hex(0x16161A, alpha: 0.28))

    // Lines
    static let border = Color.dynamic(dark: .hex(0xF2F0EA, alpha: 0.08), light: .hex(0x16161A, alpha: 0.10))
    static let borderStrong = Color.dynamic(dark: .hex(0xF2F0EA, alpha: 0.18), light: .hex(0x16161A, alpha: 0.22))
    /// Input and switch borders (3:1 against the surface).
    static let field = Color.dynamic(dark: .hex(0xF2F0EA, alpha: 0.42), light: .hex(0x16161A, alpha: 0.50))

    // Blue fill: the primary button, progress and the current choice.
    static let fill = Color.dynamic(dark: .hex(0x2A63CC), light: .hex(0x2A63CC))
    static let fillHover = Color.dynamic(dark: .hex(0x2457B8), light: .hex(0x1F4FA8))
    /// Text on the blue fill (4.9:1 dark, 5.6:1 light).
    static let onBrand = Color.dynamic(dark: .hex(0xF2F0EA), light: .hex(0xFFFFFF))

    // Light blue: links, icons, focus
    static let accent = Color.dynamic(dark: .hex(0x4C8DFF), light: .hex(0x2A63CC))
    static let accentTint = Color.dynamic(dark: .hex(0x4C8DFF, alpha: 0.10), light: .hex(0x2A63CC, alpha: 0.09))

    // State only (dots, results, errors), never surfaces
    static let ok = Color.dynamic(dark: .hex(0x4FBF85), light: .hex(0x1A7048))
    static let warn = Color.dynamic(dark: .hex(0xD9A23A), light: .hex(0x8A5E12))
    static let danger = Color.dynamic(dark: .hex(0xEE5A4B), light: .hex(0xBC2E23))
    static let dangerTint = Color.dynamic(dark: .hex(0xEE5A4B, alpha: 0.10), light: .hex(0xBC2E23, alpha: 0.08))

    /// Registers the bundled Newsreader, Geist and Geist Mono (SIL OFL) for this process.
    static func registerFonts() {
        for name in ["Newsreader", "Geist", "GeistMono"] {
            if let url = Bundle.main.url(forResource: name, withExtension: "ttf", subdirectory: "Fonts") {
                CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
            }
        }
    }
}

extension Font {
    /// Newsreader for what people read: window and card headlines.
    /// The variable font's optical size follows the point size.
    static func serif(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        .custom("Newsreader", size: size).weight(weight)
    }

    /// Geist for buttons, forms and UI copy.
    static func sans(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        .custom("Geist", size: size).weight(weight)
    }

    /// Geist Mono for numbers, paths, sizes, speeds and labels.
    static func mono(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        .custom("Geist Mono", size: size).weight(weight).monospacedDigit()
    }
}

extension Color {
    init(hex: UInt32, alpha: Double = 1) {
        self.init(nsColor: .hex(hex, alpha: alpha))
    }

    static func dynamic(dark: NSColor, light: NSColor) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light
        })
    }
}

extension NSColor {
    static func hex(_ value: UInt32, alpha: Double = 1) -> NSColor {
        NSColor(srgbRed: CGFloat((value >> 16) & 0xFF) / 255,
                green: CGFloat((value >> 8) & 0xFF) / 255,
                blue: CGFloat(value & 0xFF) / 255,
                alpha: alpha)
    }
}

/// The one primary action: blue fill, light text, 6px corners.
/// Disabled: stone text on the raised-2 surface with a hairline (no opacity fade).
struct PrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.sans(13, .medium))
            .foregroundStyle(isEnabled ? Brand.onBrand : Brand.stone)
            .frame(maxWidth: .infinity, minHeight: 32)
            .background(fill(pressed: configuration.isPressed), in: Brand.control)
            .overlay(Brand.control.strokeBorder(isEnabled ? Color.clear : Brand.border))
            .contentShape(Brand.control)
    }

    private func fill(pressed: Bool) -> Color {
        guard isEnabled else { return Brand.secondary }
        return pressed ? Brand.fillHover : Brand.fill
    }
}

/// Secondary button: raised-2 fill, strong hairline, ink text; darkens on press.
struct SecondaryButtonStyle: ButtonStyle {
    var tint: Color = Brand.foreground
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.sans(13, .medium))
            .foregroundStyle(isEnabled ? tint : Brand.stone)
            .frame(maxWidth: .infinity, minHeight: 32)
            .background(configuration.isPressed ? Brand.borderStrong : Brand.secondary, in: Brand.control)
            .overlay(Brand.control.strokeBorder(isEnabled ? Brand.borderStrong : Brand.border))
            .contentShape(Brand.control)
    }
}

/// Small text-like button for footers and section headers.
struct LinkButtonStyle: ButtonStyle {
    var tint: Color = Brand.muted

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.sans(12, .medium))
            .foregroundStyle(configuration.isPressed ? Brand.foreground : tint)
            .contentShape(Rectangle())
    }
}

/// A section's label: Geist Mono 500, 11pt, uppercase, +0.08em, secondary text.
struct SectionLabel: View {
    let text: String

    var body: some View {
        Text(text.uppercased())
            .font(.mono(11, .medium))
            .tracking(0.88)
            .foregroundStyle(Brand.muted)
    }
}

/// A section rule: a strong hairline with a mono label on the left and
/// optional trailing content (real data or one small action) on the right.
struct SectionRule<Trailing: View>: View {
    let label: String
    @ViewBuilder var trailing: () -> Trailing

    init(_ label: String, @ViewBuilder trailing: @escaping () -> Trailing = { EmptyView() }) {
        self.label = label
        self.trailing = trailing
    }

    var body: some View {
        VStack(spacing: 8) {
            Rectangle().fill(Brand.borderStrong).frame(height: 1)
            HStack(alignment: .firstTextBaseline) {
                SectionLabel(text: label)
                Spacer(minLength: 8)
                trailing()
            }
        }
    }
}

/// A hairline between rows of a list.
struct Hairline: View {
    var body: some View {
        Rectangle().fill(Brand.border).frame(height: 1)
    }
}

/// The wordmark: the Drive's name alone, in Newsreader 500.
struct Wordmark: View {
    let name: String
    var size: CGFloat = 17

    var body: some View {
        Text(name)
            .font(.serif(size, .medium))
            .lineLimit(1)
            .accessibilityLabel(name)
    }
}
