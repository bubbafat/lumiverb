import SwiftUI

/// The app icon's drawing (the hermit crab on its dark tile), for the two
/// places the brand shows inside the app: signing in, and a server with no
/// library yet. Nowhere a photo is, and never beside a wait or a problem.
///
/// The pictures in `Mark.imageset` are made from `Design/AppIcon.svg`, as the
/// icon is (`AppIcon.appiconset/README.md`), at 96, 192 and 288 pixels.
struct BrandMark: View {
    var size: CGFloat = 84

    var body: some View {
        Image("Mark")
            .resizable()
            .interpolation(.high)
            .frame(width: size, height: size)
            // The corner an app icon has.
            .clipShape(RoundedRectangle(cornerRadius: size * 0.2237, style: .continuous))
            // Decoration: the words beside it say everything.
            .accessibilityHidden(true)
    }
}
