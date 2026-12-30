import SwiftUI

/// Loads and displays an authenticated image (thumbnail or proxy) from the API.
///
/// Resolution order:
/// 1. In-memory cache (`ImageCache.shared`) — instant, on main actor
/// 2. Disk/memory cache from the injected `CacheBundle` (per platform)
/// 3. Server download — authenticated fetch, written back to both cache layers
///
/// Steps 2–3 run on a **detached Task** so disk I/O and `PlatformImage(data:)`
/// decoding stay off the main actor. Only the final assignment of
/// `self.image` (and bookkeeping flags) hops back to main. Without this,
/// 20 thumbnails landing in parallel after a library switch trigger 20
/// back-to-back image decodes on main, each one a few tens of milliseconds.
/// Cumulative hundreds of ms of main-thread churn is what made the sidebar
/// feel locked during a library switch.
///
/// **Cache injection.** The view reads `@Environment(\.cacheBundle)` to get
/// the right pair of caches for the current platform. macOS installs
/// `MacProxyDiskCache.shared` + `MacThumbnailDiskCache.shared`; iOS
/// installs `MemoryImageCache(name: "ios.proxies")` +
/// `IOSThumbnailDiskCache()`. Tests/previews get a default pair of
/// in-memory `MemoryImageCache`s — see `CacheEnvironment.swift`.
public struct AuthenticatedImageView: View {
    public let assetId: String
    public let client: APIClient?
    public let type: ImageType

    public enum ImageType: Sendable {
        case thumbnail
        case proxy

        /// The file it shows, by its name (`ClipFile`).
        var file: ClipFile {
            switch self {
            case .thumbnail: return .thumbnail
            case .proxy: return .preview
            }
        }
    }

    @State private var image: PlatformImage?
    @State private var isLoading = false
    @State private var failed = false

    @Environment(\.cacheBundle) private var cacheBundle
    @Environment(\.isRushing) private var isRushing

    private var cacheKey: String { ClipPicture.cacheKey(assetId, type) }

    public init(assetId: String, client: APIClient?, type: ImageType) {
        self.assetId = assetId
        self.client = client
        self.type = type
        // Already in memory: there from the first frame, with no blank one
        // before it (scrolling back, or coming back from the photo viewer).
        _image = State(initialValue: ImageCache.shared.image(forKey: ClipPicture.cacheKey(assetId, type)))
    }

    public var body: some View {
        Group {
            if let image {
                // Thumbnails: `.fill` because grid cells now pre-size
                // their frames to the asset's natural aspect ratio
                // (justified-row layout — see `MediaLayout`), so
                // `.fill` and `.fit` produce identical pixel output
                // when the frame matches and `.fill` does the right
                // thing if the frame happens to be slightly off.
                // Proxies: `.fit` so the lightbox letterboxes instead
                // of cropping — proxies live in a maxed-out frame.
                #if canImport(AppKit)
                Image(nsImage: image)
                    .resizable()
                    .aspectRatio(contentMode: type == .thumbnail ? .fill : .fit)
                #elseif canImport(UIKit)
                Image(uiImage: image)
                    .resizable()
                    .aspectRatio(contentMode: type == .thumbnail ? .fill : .fit)
                #endif
            } else if isLoading && type == .proxy {
                // A photo being opened. A grid's cell waits on its plain
                // placeholder: a screenful of small spinners is busier than
                // the wait is long.
                WaitingView()
            } else if failed {
                Image(systemName: "photo")
                    .foregroundColor(.secondary)
                    .font(.title2)
            } else {
                Color.clear
            }
        }
        .task(id: cacheKey) {
            await loadImage()
        }
    }

    private func loadImage() async {
        // 1. In-memory cache — fast path, runs on main actor. NSCache
        // lookups are thread-safe and cheap, no reason to dispatch.
        // What this view showed until now may be another clip's (a view kept
        // for the next one): it goes, even when this one has to be waited
        // for, or can't be had.
        let cached = ImageCache.shared.image(forKey: cacheKey)
        if image !== cached { image = cached }
        if failed { failed = false }
        if cached != nil { return }

        guard let client else {
            failed = true
            return
        }

        // Rushing by under a finger: only those that stay are asked for.
        if isRushing {
            try? await Task.sleep(for: .milliseconds(150))
            if Task.isCancelled { return }
        }

        isLoading = true
        failed = false

        // 2+3. Disk-check, network fetch, and image decode, off main
        // (`ClipPicture`), shared with whoever else wants this picture.
        let started = ContinuousClock.now
        let loaded = await ClipPicture.load(assetId: assetId, type: type, client: client, caches: cacheBundle)
        // This view shows another clip by now: that load sets its picture.
        if Task.isCancelled { return }

        if let loaded {
            // A thumbnail that was waited for fades in; a quick one, or one
            // rushing by under a finger, is simply there. A whole grid of
            // fades would shimmer. An opened photo never waits on a fade.
            let waited = ContinuousClock.now - started
            if type == .thumbnail, waited > Theme.Motion.fadeAfter, !isRushing {
                withAnimation(Theme.Motion.quick) { self.image = loaded }
            } else {
                self.image = loaded
            }
        } else {
            failed = true
        }
        isLoading = false
    }
}

/// Loads a clip's picture into the caches `AuthenticatedImageView` reads:
/// for the view itself, and ahead of it (the photo viewer loads the
/// pages either side of the open one, so a swipe drags in a picture and
/// not a blank).
@MainActor
public enum ClipPicture {
    /// The loads under way, by cache key: asked for twice at once, a
    /// picture is fetched once.
    private static var loading: [String: Task<LoadedImage?, Never>] = [:]

    static func cacheKey(_ assetId: String, _ type: AuthenticatedImageView.ImageType) -> String {
        "artifacts/\(type.file.rawValue)-\(assetId)"
    }

    /// The picture: from memory, else the device's cache, else the
    /// server, kept in both caches on the way. Nil when it can't be had.
    public static func load(
        assetId: String,
        type: AuthenticatedImageView.ImageType,
        client: APIClient?,
        caches: CacheBundle
    ) async -> PlatformImage? {
        let key = cacheKey(assetId, type)
        if let cached = ImageCache.shared.image(forKey: key) { return cached }
        guard let client else { return nil }
        if let running = loading[key] { return await running.value?.image }

        let task = Task<LoadedImage?, Never> {
            let result = await fetch(assetId: assetId, type: type, client: client, caches: caches)
            loading[key] = nil
            guard let result else { return nil }
            ImageCache.shared.setImage(result.image, forKey: key, cost: result.data.count)
            // Only write to the disk cache if the bytes came from the network.
            // A disk-hit round-trips the same bytes we'd be writing back.
            if !result.fromDisk {
                switch type {
                case .thumbnail:
                    caches.thumbnails.put(assetId: assetId, data: result.data)
                case .proxy:
                    caches.proxies.put(assetId: assetId, data: result.data)
                }
            }
            return result
        }
        loading[key] = task
        return await task.value?.image
    }

    /// Disk-check, network fetch, and image decode, all off main:
    /// `Task.detached` runs on the global concurrent pool.
    private static func fetch(
        assetId: String,
        type: AuthenticatedImageView.ImageType,
        client: APIClient,
        caches: CacheBundle
    ) async -> LoadedImage? {
        // Both `any ProxyCache` and `any ThumbnailCache` are `Sendable`
        // (the protocols require it), so the closure capture is safe.
        let proxies: any ProxyCache = caches.proxies
        let thumbnails: any ThumbnailCache = caches.thumbnails
        return await Task.detached(priority: .userInitiated) { () -> LoadedImage? in
            // Disk/memory cache via the injected protocols. Both reads
            // are sync — acceptable off main.
            let diskData: Data?
            switch type {
            case .thumbnail:
                diskData = thumbnails.get(assetId: assetId)
            case .proxy:
                diskData = proxies.get(assetId: assetId)
            }
            if let diskData, let decoded = PlatformImage.from(data: diskData) {
                return LoadedImage(image: decoded, data: diskData, fromDisk: true)
            }

            // Network fetch via the APIClient actor. `client` is Sendable
            // (it's an actor), so passing it into the detached closure is
            // safe. The await hops to APIClient's executor, URLSession
            // does its thing, control returns here on the detached task's
            // executor — still off main.
            do {
                guard let data = try await client.getData(type.file.path(assetId)) else {
                    return nil
                }
                guard let decoded = PlatformImage.from(data: data) else {
                    return nil
                }
                return LoadedImage(image: decoded, data: data, fromDisk: false)
            } catch {
                return nil
            }
        }.value
    }

    /// Result shuttled from the detached load task back to the main
    /// actor. Sendable because both PlatformImage variants conform on
    /// their respective platforms and `Data` is trivially value-semantic.
    private struct LoadedImage: @unchecked Sendable {
        let image: PlatformImage
        let data: Data
        let fromDisk: Bool
    }
}
