import SwiftUI

/// The app icon's drawing (the hermit crab on its dark tile), for the three
/// places the brand shows inside the app: while it opens (`OpeningView`),
/// signing in, and a server with no library yet. Nowhere a photo is, and
/// never beside a problem.
///
/// The launch screen shows the same picture (`UILaunchScreen` in Info.plist),
/// before any of the app runs. That decides two things about it. Its files
/// are in `Sources/iOS/Launch`, loose in the app and not in the asset
/// catalog, where the launch screen doesn't reliably find a picture. And the
/// corner an app icon has is drawn into them, as a launch screen can't round
/// one.
///
/// They are made from `Design/AppIcon.svg`, as the icon is
/// (`AppIcon.appiconset/README.md`), at 96, 192 and 288 pixels. After
/// changing the drawing, make them again (from `clients/lumiverb-app`):
///
///     for size in 96:Mark 192:Mark@2x 288:Mark@3x; do
///       s=${size%%:*}; r=$((s * 2237 / 10000))
///       rsvg-convert -w $s -h $s Design/AppIcon.svg | magick - -alpha set \
///         \( -size ${s}x${s} xc:none -fill white -draw "roundrectangle 0,0 $((s - 1)),$((s - 1)) $r,$r" \) \
///         -compose DstIn -composite -strip PNG32:Sources/iOS/Launch/${size##*:}.png
///     done
///
/// `tests/test_app_theme.py` checks that each is there, square and has its
/// corners, and that the launch screen and the opening screen draw it alike.
struct BrandMark: View {
    var size: CGFloat = 84

    /// `Image("Mark")` looks only in asset catalogs, and draws nothing for a
    /// loose file.
    private static let picture = UIImage(named: "Mark") ?? UIImage()

    var body: some View {
        Image(uiImage: Self.picture)
            .resizable()
            .interpolation(.high)
            .frame(width: size, height: size)
            // Decoration: the words beside it say everything.
            .accessibilityHidden(true)
    }
}
