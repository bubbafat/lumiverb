import CoreGraphics

/// A photo pinched larger in the photo viewer: how large it may get, and how
/// far it may then be moved. The viewer's page does the pinching and the
/// moving (a zooming scroll view, as Apple's Photos and Google Photos have);
/// this is the arithmetic, kept apart so it can be tested.
///
/// A page is the photo fitted whole inside it, with black beside it or above
/// and below wherever their shapes differ. Larger, it is the photo's own
/// edge that stops at the page's edge, and not that black.
public enum PinchZoom {
    /// How many times the size it has when fitted whole a photo can be
    /// pinched to. Past the preview's own pixels there is nothing more to
    /// see, only larger pixels.
    public static let most: CGFloat = 5

    /// How large two taps make it.
    public static let twoTaps: CGFloat = 2.5

    /// Larger than fitted whole. A pinch that ends a hair off isn't.
    public static func isLarger(_ zoom: CGFloat) -> Bool { zoom > 1.01 }

    /// The margin to give the page, the same either side: how far its
    /// content may be moved across (`width`) and up and down (`height`).
    ///
    /// Below zero it takes the black beside a larger photo out of reach: a
    /// photo still narrower than the page stays in the middle, and one wider
    /// stops with its edge at the page's. Above zero (pinched smaller than
    /// whole, for as long as the fingers hold it there) it keeps the page in
    /// the middle. `photo` nil, its size not known yet: the whole page moves.
    public static func margin(page: CGSize, photo: CGSize?, zoom: CGFloat) -> CGSize {
        guard page.width > 0, page.height > 0, zoom > 0 else { return .zero }
        func side(_ length: CGFloat, black: CGFloat) -> CGFloat {
            let over = (length * zoom - length) / 2
            return over <= 0 ? -over : -min(black * zoom, over)
        }
        let fitted = fitted(photo, in: page)
        return CGSize(
            width: side(page.width, black: (page.width - fitted.width) / 2),
            height: side(page.height, black: (page.height - fitted.height) / 2)
        )
    }

    /// The part of the page that two taps at `point` bring up to fill it.
    public static func part(around point: CGPoint, of page: CGSize, zoom: CGFloat = twoTaps) -> CGRect {
        let size = CGSize(width: page.width / zoom, height: page.height / zoom)
        return CGRect(x: point.x - size.width / 2, y: point.y - size.height / 2, width: size.width, height: size.height)
    }

    /// The photo's size when it is fitted whole inside the page.
    static func fitted(_ photo: CGSize?, in page: CGSize) -> CGSize {
        guard let photo, photo.width > 0, photo.height > 0 else { return page }
        let scale = min(page.width / photo.width, page.height / photo.height)
        return CGSize(width: photo.width * scale, height: photo.height * scale)
    }
}
