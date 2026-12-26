import SwiftUI

/// One photo or video in a grid: every iPhone grid's (`DateGroupedGrid`), and
/// a person's page on the Mac. One place for its look:
/// - the thumbnail, cropped only as far as `shape` differs from its own;
/// - a video's length and a play mark in the top corner;
/// - a circle to choose it by while choosing (`showsCircle`), and a border
///   once it's chosen.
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
            .background(Color.gray.opacity(0.1))
            .clipped()
            .cornerRadius(2)
            .overlay(alignment: .topTrailing) {
                if isVideo { videoMark }
            }
            .overlay(alignment: .topLeading) {
                if showsCircle || isSelected {
                    Button(action: onToggleSelect) {
                        Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                            .font(.title3)
                            .foregroundColor(isSelected ? .accentColor : .white.opacity(0.85))
                            .shadow(color: .black.opacity(0.5), radius: 2)
                            .padding(8)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .overlay {
                if isSelected {
                    RoundedRectangle(cornerRadius: 2)
                        .strokeBorder(Color.accentColor, lineWidth: 3)
                }
            }
            .contentShape(Rectangle())
    }

    private var videoMark: some View {
        HStack(spacing: 4) {
            if let seconds {
                Text(clipLength(seconds))
                    .font(.caption.weight(.medium).monospacedDigit())
            }
            Image(systemName: "play.circle")
                .font(.subheadline)
        }
        .foregroundColor(.white)
        .shadow(color: .black.opacity(0.7), radius: 2)
        .padding(6)
    }
}
