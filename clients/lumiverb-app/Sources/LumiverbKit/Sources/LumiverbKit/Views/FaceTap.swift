import CoreGraphics

/// Which face a tap on a photo means.
///
/// A face in a wide photo can be a few points across, far under what a
/// finger hits. So each face answers taps in an area at least `least`
/// points each way around its box. Where two areas overlap, the tap means
/// the face whose own box it's in, and otherwise the face whose centre is
/// nearest.
public enum FaceTap {
    /// The least a face's tap area measures each way, in points: the
    /// smallest size Apple's guidelines give for something to tap.
    public static let least: CGFloat = 44

    /// The area that answers taps for a face drawn at `box`: the box,
    /// grown about its centre to `least` where it's smaller.
    public static func area(of box: CGRect, least: CGFloat = least) -> CGRect {
        box.insetBy(dx: min(0, (box.width - least) / 2), dy: min(0, (box.height - least) / 2))
    }

    /// The face a tap at `point` means, of faces drawn at `boxes` (in the
    /// point's coordinates). Nil when the tap is in no face's area.
    public static func face<ID>(
        at point: CGPoint, of boxes: [(id: ID, box: CGRect)], least: CGFloat = least
    ) -> ID? {
        let near = boxes.filter { area(of: $0.box, least: least).contains(point) }
        let inside = near.filter { $0.box.contains(point) }
        return (inside.isEmpty ? near : inside)
            .min { apart($0.box, point) < apart($1.box, point) }?.id
    }

    /// How far a point is from a box's centre, squared.
    private static func apart(_ box: CGRect, _ point: CGPoint) -> CGFloat {
        let dx = box.midX - point.x, dy = box.midY - point.y
        return dx * dx + dy * dy
    }
}
