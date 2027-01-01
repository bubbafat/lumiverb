import SwiftUI

// MARK: - The main button

/// The one filled button of a screen: Connect, Try the demo, Open the web
/// page. White on `Theme.fill` in light and dark; the system's own prominent
/// style would put white on the light accent in the dark.
public struct MainButtonStyle: ButtonStyle {
    public init() {}

    public func makeBody(configuration: Configuration) -> some View {
        MainButtonFace(configuration: configuration)
    }
}

extension ButtonStyle where Self == MainButtonStyle {
    public static var main: MainButtonStyle { MainButtonStyle() }
}

/// A view of its own, to read whether the button is enabled.
private struct MainButtonFace: View {
    let configuration: ButtonStyleConfiguration
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        configuration.label
            .font(.body.weight(.semibold))
            .multilineTextAlignment(.center)
            .padding(.horizontal, 20)
            .padding(.vertical, 8)
            .frame(minHeight: Theme.minTap)
            .foregroundStyle(isEnabled ? AnyShapeStyle(Theme.onFill) : AnyShapeStyle(.tertiary))
            .background(fill, in: Capsule())
            .contentShape(Capsule())
            .animation(Theme.Motion.quick, value: configuration.isPressed)
    }

    private var fill: AnyShapeStyle {
        guard isEnabled else { return AnyShapeStyle(.quaternary) }
        return AnyShapeStyle(configuration.isPressed ? Theme.fillPressed : Theme.fill)
    }
}

// MARK: - Something went wrong

/// A problem, said the one way: a warning mark in `Theme.error`, then the
/// sentence in the text's own color, so it reads as well as any other line.
/// Held, it copies itself. Actions and links go beside it, not in it.
public struct ProblemLabel: View {
    let message: String
    let font: Font

    public init(_ message: String, font: Font = .body) {
        self.message = message
        self.font = font
    }

    public var body: some View {
        // Not a Label: a list lays those out as its own rows.
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(Theme.error)
                .accessibilityHidden(true)
            Text(message)
                .fixedSize(horizontal: false, vertical: true)
        }
        .font(font)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Problem: \(message)")
        .copiesWhenHeld(message)
    }
}

// MARK: - A chosen photo

/// The mark on a photo while choosing: a white tick on `Theme.fill` when
/// it's chosen, an empty ring over a little shade when it isn't. Two tones
/// each, so it reads on snow and on a night sky alike.
public struct SelectionBadge: View {
    let isSelected: Bool
    @ScaledMetric(relativeTo: .title3) private var size: CGFloat = 24
    /// It grows with the text size, but not until it hides a small photo.
    private var side: CGFloat { min(size, 36) }

    public init(isSelected: Bool) {
        self.isSelected = isSelected
    }

    public var body: some View {
        ZStack {
            Circle().fill(isSelected ? AnyShapeStyle(Theme.fill) : AnyShapeStyle(Color.black.opacity(0.25)))
            if isSelected {
                Image(systemName: "checkmark")
                    .font(.system(size: side * 0.46, weight: .bold))
                    .foregroundStyle(Theme.onFill)
            }
            Circle().strokeBorder(Color.white.opacity(isSelected ? 1 : 0.9), lineWidth: 1.5)
        }
        .frame(width: side, height: side)
        .shadow(color: .black.opacity(0.35), radius: 1.5, y: 0.5)
    }
}

extension View {
    /// How a photo looks once it's chosen: a little smaller inside its cell,
    /// with rounder corners, over a tint of the accent. A change of shape,
    /// so it shows on a photo of any color. Its size in the layout stays the
    /// same, so no row moves. With Reduce Motion on it keeps its size and
    /// gets a border.
    public func chosen(_ isChosen: Bool) -> some View {
        modifier(ChosenPhoto(isChosen: isChosen))
    }
}

private struct ChosenPhoto: ViewModifier {
    let isChosen: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        content
            .clipShape(RoundedRectangle(cornerRadius: isChosen && !reduceMotion ? Theme.Corner.small : Theme.Corner.cell))
            .scaleEffect(isChosen ? Theme.Motion.chosenScale(reduceMotion: reduceMotion) : 1)
            .background(isChosen ? Theme.accent.opacity(0.18) : .clear)
            .overlay {
                if isChosen && reduceMotion {
                    RoundedRectangle(cornerRadius: Theme.Corner.cell).strokeBorder(Theme.fill, lineWidth: 3)
                }
            }
            .animation(reduceMotion ? nil : Theme.Motion.choose, value: isChosen)
    }
}

// MARK: - Larger text

/// A symbol in a box of color, beside a row's name. The box grows with the
/// text, as the symbol in it does: in a box of one size, a larger symbol is
/// cut off. Both stop where a bar's icons do, so the words keep the room.
/// It says nothing to VoiceOver: the name beside it does.
public struct SignBox<Box: Shape>: View {
    let symbol: String
    let side: CGFloat
    let font: Font
    let tint: Color
    let fill: AnyShapeStyle
    let box: Box

    public init(
        _ symbol: String, side: CGFloat, font: Font = .body, tint: Color,
        fill: some ShapeStyle, in box: Box
    ) {
        self.symbol = symbol
        self.side = side
        self.font = font
        self.tint = tint
        self.fill = AnyShapeStyle(fill)
        self.box = box
    }

    public var body: some View {
        Grown(sign: self).dynamicTypeSize(Theme.barText)
    }

    private struct Grown: View {
        let sign: SignBox
        @ScaledMetric private var scale = 1.0

        var body: some View {
            Image(systemName: sign.symbol)
                .font(sign.font)
                .foregroundColor(sign.tint)
                .frame(width: sign.side * scale, height: sign.side * scale)
                .background(sign.fill, in: sign.box)
                .accessibilityHidden(true)
        }
    }
}

extension View {
    /// A name in a list: one line, or up to three at the accessibility text
    /// sizes, where one line has room for its first letters only.
    public func nameLines() -> some View { modifier(NameLines()) }

    /// A photo a tap opens, where a grid of its own (`DateGroupedGrid`) isn't
    /// used: one button to VoiceOver, saying `spoken` (`spokenPhoto`).
    public func photoButton(_ spoken: String, open: @escaping () -> Void) -> some View {
        contentShape(Rectangle())
            .onTapGesture(perform: open)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(spoken)
            .accessibilityAddTraits(.isButton)
            .accessibilityAction { open() }
    }
}

/// "2:43 PM · 45%" where that fits on one line; else each on a line of its own, without the dot: a line never begins
/// with one.
public struct DottedLine: View {
    private let parts: [String]

    public init(_ parts: [String?]) {
        self.parts = parts.compactMap { $0 }
    }

    public var body: some View {
        ViewThatFits(in: .horizontal) {
            Text(parts.joined(separator: " · ")).lineLimit(1)
            VStack(alignment: .leading, spacing: 2) {
                ForEach(parts, id: \.self) { Text($0) }
            }
        }
    }
}

private struct NameLines: ViewModifier {
    @Environment(\.dynamicTypeSize) private var textSize

    func body(content: Content) -> some View {
        content.lineLimit(textSize.isAccessibilitySize ? 3 : 1)
    }
}

// MARK: - A finger's width

extension View {
    /// Gives a small control (an icon in a bar) the 44 points a finger
    /// needs, without drawing it any bigger. On a Mac, where a pointer is
    /// exact, it changes nothing.
    @ViewBuilder
    public func finger() -> some View {
        #if os(iOS)
        frame(minWidth: Theme.minTap, minHeight: Theme.minTap).contentShape(Rectangle())
        #else
        self
        #endif
    }
}

// MARK: - Waiting

/// A spinner for a load that fills a screen or a list. It shows only once
/// the wait is one you'd notice (`Theme.Motion.spinnerAfter`), so a quick
/// load shows nothing. A wait that a tap started (Connect, Save) keeps a
/// plain `ProgressView`: there, something has to answer the tap at once.
public struct WaitingView: View {
    @State private var shows = false

    public init() {}

    public var body: some View {
        ProgressView()
            .opacity(shows ? 1 : 0)
            .accessibilityHidden(!shows)
            .task {
                try? await Task.sleep(for: Theme.Motion.spinnerAfter)
                guard !Task.isCancelled else { return }
                withAnimation(Theme.Motion.quick) { shows = true }
            }
    }
}
