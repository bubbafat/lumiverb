import SwiftUI

/// Where an opened photo grows out of, and shrinks back to: its cell in the
/// grid it was opened from. The system's own zoom (iOS 18 and later): it
/// follows a finger dragging the photo down to close it, and with Reduce
/// Motion on it fades instead. Before iOS 18, and on a Mac, a photo opens as
/// it always did.
///
/// The same photo can be in several grids at once (a library's, a project's,
/// a search's), so a cell is told apart by `scope` (the tab it is in) and by
/// whose list it is in, as well as by the photo.
public struct PhotoZoom: Sendable {
    public let space: Namespace.ID
    public let scope: String

    public init(space: Namespace.ID, scope: String) {
        self.space = space
        self.scope = scope
    }

    func id(_ list: String, _ assetId: String) -> String { "\(scope)/\(list)/\(assetId)" }
}

private struct PhotoZoomKey: EnvironmentKey {
    static let defaultValue: PhotoZoom? = nil
}

extension EnvironmentValues {
    /// Set on a tab: the grids in it mark their cells with it. Without it,
    /// nothing is marked.
    public var photoZoom: PhotoZoom? {
        get { self[PhotoZoomKey.self] }
        set { self[PhotoZoomKey.self] = newValue }
    }
}

private struct ClosesWithZoomKey: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    /// True inside a photo viewer the system's zoom closes when its photo is
    /// dragged down. The viewer then leaves that drag to the system: two
    /// things closing on one drag would cut the system's short.
    public var closesWithZoom: Bool {
        get { self[ClosesWithZoomKey.self] }
        set { self[ClosesWithZoomKey.self] = newValue }
    }
}

extension View {
    /// A grid's cell: where its photo opens from. `list` says whose list the
    /// grid shows (`BrowseState.scope`). Nil: not this cell. One photo has
    /// one cell to open from in a grid, however often it is in it.
    public func opensPhoto(_ assetId: String?, in list: some Hashable) -> some View {
        modifier(PhotoZoomSource(assetId: assetId, list: "\(list)"))
    }

    /// The photo viewer: it opens out of the cell of the photo it shows, and
    /// closes into the cell of the one it shows by then. Nil: as it always did.
    public func opensFromCell(_ assetId: String?, in list: some Hashable, zoom: PhotoZoom?) -> some View {
        modifier(PhotoZoomDestination(assetId: assetId, list: "\(list)", zoom: zoom))
    }
}

private struct PhotoZoomSource: ViewModifier {
    let assetId: String?
    let list: String
    @Environment(\.photoZoom) private var zoom

    func body(content: Content) -> some View {
        #if os(iOS)
        if #available(iOS 18.0, *), let zoom, let assetId {
            content.matchedTransitionSource(id: zoom.id(list, assetId), in: zoom.space)
        } else {
            content
        }
        #else
        content
        #endif
    }
}

private struct PhotoZoomDestination: ViewModifier {
    let assetId: String?
    let list: String
    let zoom: PhotoZoom?
    /// The photo last shown: closing clears `assetId` before the viewer has
    /// shrunk back into its cell.
    @State private var last = ""

    func body(content: Content) -> some View {
        #if os(iOS)
        if #available(iOS 18.0, *), let zoom {
            content
                .navigationTransition(.zoom(sourceID: zoom.id(list, assetId ?? last), in: zoom.space))
                .environment(\.closesWithZoom, true)
                .onChange(of: assetId, initial: true) { _, now in
                    if let now { last = now }
                }
        } else {
            content
        }
        #else
        content
        #endif
    }
}
