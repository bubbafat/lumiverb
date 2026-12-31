import SwiftUI

/// The apps' one look: each color that means something, the shapes, the
/// timings. A view asks for a role here (`Theme.error`), never for a color
/// by name (`.red`).
///
/// What isn't here stays the system's: backgrounds, text, separators and
/// materials. They already follow light and dark, raised sheets and
/// Increase Contrast, and they keep photos on a neutral page.
///
/// Every color line below is read by `tests/test_app_theme.py`, which checks
/// its contrast against the system's backgrounds. Keep one role to a line,
/// in one of the two forms: `Color(light: 0x…, dark: 0x…)` or `Color(hex: 0x…)`.
public enum Theme {
    // MARK: - Colors that follow light and dark

    /// Links, icons, toggles, the chosen tab. The asset catalog's AccentColor
    /// holds the same two values, for the system's own controls. On a Mac
    /// the accent is the person's own, from System Settings, as in any Mac
    /// app: the system's controls there follow it, and so do the shared views.
    #if os(macOS)
    public static let accent = Color.accentColor
    #else
    public static let accent = Color(light: 0x0067DF, dark: 0x68A5FF)
    #endif
    /// Something went wrong. Always beside an icon and a sentence.
    public static let error = Color(light: 0xBA3E3C, dark: 0xF97770)
    /// It worked, or it's settled: a face that has a name.
    public static let success = Color(light: 0x006A34, dark: 0x42C070)
    /// Yours, kept: the heart on a favorite, the stars of a rating. The icon's
    /// shell has this color. A mark's color, never text's.
    public static let favorite = Color(light: 0xC67100, dark: 0xEA8A18)

    /// Paused by the person: the ring of a photo whose backup they stopped for now. A mark's color, never text's.
    public static let paused = Color(light: 0xAA8500, dark: 0xFFD60A)

    // MARK: - Fills: the same in light and dark, with white on them

    /// What a filled control is filled with: the main button, a chosen chip,
    /// the check on a chosen photo. Never `accent`: white on its dark value
    /// is 2.5 to 1.
    public static let fill = Color(hex: 0x0067DF)
    /// The main button while it's held down.
    public static let fillPressed = Color(hex: 0x0052B4)
    /// A filled mark for "settled": the name on a face.
    public static let successFill = Color(hex: 0x006A34)
    /// What's written on any fill.
    public static let onFill = Color(hex: 0xFFFFFF)

    // MARK: - On a photo: the same whatever the appearance

    /// The outline of a face that has a name.
    public static let faceNamed = Color(hex: 0x42C070)
    /// The outline of the face being named.
    public static let faceOpen = Color(hex: 0x68A5FF)
    /// The app icon's tile, behind the crab.
    public static let night = Color(hex: 0x00163B)

    /// Where a picture will be, until it's loaded.
    public static let placeholder = Color.gray.opacity(0.12)

    // MARK: - Shapes

    /// Corner radii, smallest first.
    public enum Corner {
        /// A photo in a grid.
        public static let cell: CGFloat = 2
        /// A chosen photo, a small picture, a badge.
        public static let small: CGFloat = 8
        /// A card, a banner, the notice bar.
        public static let card: CGFloat = 12
    }

    /// The least a finger needs, each way (Apple's guidelines).
    public static let minTap: CGFloat = 44

    /// How far a bar of icons grows with the text size. The system's own
    /// bars stop growing too: past this, three icons no longer fit a row.
    public static let barText: PartialRangeThrough<DynamicTypeSize> = ...DynamicTypeSize.accessibility1

    // MARK: - Motion

    /// Named timings. Whatever slides in asks `slide(from:reduceMotion:)`, and
    /// a chosen photo `chosenScale(reduceMotion:)`, so with Reduce Motion on
    /// it fades or just changes.
    public enum Motion {
        /// A small change in place: a fade, a color.
        public static let quick = Animation.easeOut(duration: 0.15)
        /// Something arriving or leaving.
        public static let standard = Animation.easeInOut(duration: 0.25)
        /// A photo being chosen: fast, and it doesn't bounce.
        public static let choose = Animation.snappy(duration: 0.2, extraBounce: 0)
        /// A spinner shows only once the wait is one you'd notice.
        public static let spinnerAfter: Duration = .milliseconds(350)
        /// A picture that took longer than this to load fades in; a faster
        /// one is simply there.
        public static let fadeAfter: Duration = .milliseconds(80)
        /// The mark while the app opens: it swells a little and settles, over
        /// and over (`breathScale(reduceMotion:)`).
        public static let breathe = Animation.easeInOut(duration: 1.1).repeatForever(autoreverses: true)
        /// A wait this long offers a way out of it.
        public static let wayOutAfter: Duration = .seconds(5)

        /// How far the mark swells. Not at all with Reduce Motion on.
        public static func breathScale(reduceMotion: Bool) -> CGFloat { reduceMotion ? 1 : 1.06 }

        /// How much a chosen photo shrinks inside its cell.
        public static func chosenScale(reduceMotion: Bool) -> CGFloat { reduceMotion ? 1 : 0.9 }

        /// In from an edge and out again, or a fade with Reduce Motion on.
        public static func slide(from edge: Edge, reduceMotion: Bool) -> AnyTransition {
            reduceMotion ? .opacity : .move(edge: edge).combined(with: .opacity)
        }
    }
}

extension Color {
    /// 0xRRGGBB, in sRGB.
    public init(hex: UInt32) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: 1
        )
    }

    /// One value on a light screen, another on a dark one.
    public init(light: UInt32, dark: UInt32) {
        #if os(iOS)
        self.init(uiColor: UIColor { traits in
            UIColor(Color(hex: traits.userInterfaceStyle == .dark ? dark : light))
        })
        #else
        self.init(nsColor: NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return NSColor(Color(hex: isDark ? dark : light))
        })
        #endif
    }
}
