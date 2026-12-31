import LumiverbKit
import Photos
import SwiftUI

/// A small picture of a photo or video that's on this phone, from Photos itself.
struct PhoneThumbnail: View {
    let id: String
    @State private var picture: UIImage?
    @Environment(\.displayScale) private var scale
    private let side: CGFloat = 44

    var body: some View {
        ZStack {
            Theme.placeholder
            if let picture { Image(uiImage: picture).resizable().scaledToFill() }
        }
        .frame(width: side, height: side)
        .clipShape(RoundedRectangle(cornerRadius: Theme.Corner.small))
        .accessibilityHidden(true)
        .task(id: id) { picture = await load() }
    }

    private func load() async -> UIImage? {
        guard let asset = PhonePhotos.asset(id) else { return nil }
        let options = PHImageRequestOptions()
        // One answer, from what's on the phone: a small picture isn't worth fetching from iCloud.
        options.deliveryMode = .highQualityFormat
        options.resizeMode = .fast
        let size = CGSize(width: side * scale, height: side * scale)
        return await withCheckedContinuation { done in
            PHImageManager.default().requestImage(for: asset, targetSize: size, contentMode: .aspectFill, options: options) { image, _ in
                done.resume(returning: image)
            }
        }
    }
}
