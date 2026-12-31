import SwiftUI

/// One photo or video in a grid: every iPhone grid's (`DateGroupedGrid`), and
/// a person's page on the Mac. One place for its look:
/// - the thumbnail, cropped only as far as `shape` differs from its own;
/// - a video's length and a play mark in the top corner;
/// - a circle to choose it by while choosing (`showsCircle`); chosen, it
///   shrinks a little inside its cell and the circle fills (`chosen`,
///   `SelectionBadge`).
///
/// Framed first, with the image laid over: its own `.aspectRatio(.fill)`
/// would push the marks out of sight.
public struct AssetGridCell: View {
    public let assetId: String
    public let isVideo: Bool
    /// A video's length, when it's known.
    public let seconds: Double?
    /// Width / height.
    public let shape: CGFloat
    public let isSelected: Bool
    public let showsCircle: Bool
    public let client: APIClient?
    public let onToggleSelect: () -> Void

    public init(
        assetId: String,
        isVideo: Bool = false,
        seconds: Double? = nil,
        shape: CGFloat = 1,
        isSelected: Bool,
        showsCircle: Bool = true,
        client: APIClient?,
        onToggleSelect: @escaping () -> Void
    ) {
        self.assetId = assetId
        self.isVideo = isVideo
        self.seconds = seconds
        self.shape = shape
        self.isSelected = isSelected
        self.showsCircle = showsCircle
        self.client = client
        self.onToggleSelect = onToggleSelect
    }

    public var body: some View {
        Color.clear
            .aspectRatio(shape, contentMode: .fit)
            .overlay(
                AuthenticatedImageView(
                    assetId: assetId,
                    client: client,
                    type: .thumbnail
                )
            )
            .background(Theme.placeholder)
            .clipped()
            .overlay(alignment: .topTrailing) {
                if isVideo { videoMark }
            }
            .chosen(isSelected)
            // On the cell's corner, not the shrunken photo's. While choosing,
            // the whole cell is the target, so the circle needs no bigger one.
            .overlay(alignment: .topLeading) {
                if showsCircle || isSelected {
                    Button(action: onToggleSelect) {
                        SelectionBadge(isSelected: isSelected)
                            .padding(8)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(isSelected ? "Selected" : "Select")
                }
            }
            .contentShape(Rectangle())
    }

    /// Its length and a play mark, or the mark alone where the length has no
    /// room: a narrow video, larger text, a circle to choose it by.
    private var videoMark: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) {
                if let seconds {
                    Text(clipLength(seconds))
                        .font(.caption.weight(.medium).monospacedDigit())
                }
                playMark
            }
            playMark
        }
        .foregroundColor(.white)
        .shadow(color: .black.opacity(0.7), radius: 2)
        .padding(6)
        // Clear of the circle in the other corner.
        .padding(.leading, showsCircle || isSelected ? 44 : 0)
        .dynamicTypeSize(Theme.barText)
    }

    private var playMark: some View {
        Image(systemName: "play.circle")
            .font(.subheadline)
    }
}
