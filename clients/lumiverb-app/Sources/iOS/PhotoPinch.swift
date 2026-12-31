import SwiftUI
import UIKit
import LumiverbKit

/// A photo's page in the viewer: the picture fitted whole, pinched larger
/// with two fingers or two taps, and moved about with one while it is.
///
/// What goes over the picture (`over`: the outlines of its faces) grows and
/// moves with it.
struct PhotoPage<Over: View>: View {
    let assetId: String
    let client: APIClient?
    /// What VoiceOver says of it (`spokenPhoto`).
    let spoken: String
    /// Its page is the one showing.
    let isOpen: Bool
    /// It went larger than whole, or came back.
    let zoomed: (Bool) -> Void
    @ViewBuilder let over: () -> Over

    /// The picture's own size, once it is here.
    @State private var size: CGSize?
    @Environment(\.cacheBundle) private var cacheBundle

    var body: some View {
        PinchedLarger(photo: size, isOpen: isOpen, zoomed: zoomed) {
            ZStack {
                AuthenticatedImageView(assetId: assetId, client: client, type: .proxy)
                    .aspectRatio(contentMode: .fit)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .clipped()
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(spoken)
                    .accessibilityAddTraits(.isImage)
                over()
            }
        }
        .task(id: assetId) {
            // The picture the view above shows, from the same cache.
            size = await ClipPicture.load(assetId: assetId, type: .proxy, client: client, caches: cacheBundle)?.size
        }
    }
}

/// Its content in a zooming scroll view: what a pinch, two taps and a drag
/// do to a photo everywhere else on the phone, done by the system. Inside
/// the pager (`PhotoPager`, itself a scroll view) the two work together as
/// the system has them: a drag moves a larger photo, and past its edge
/// turns the page.
private struct PinchedLarger<Content: View>: UIViewControllerRepresentable {
    let photo: CGSize?
    let isOpen: Bool
    let zoomed: (Bool) -> Void
    @ViewBuilder let content: () -> Content

    func makeUIViewController(context: Context) -> PinchController {
        PinchController(rootView: hosted(context))
    }

    func updateUIViewController(_ controller: PinchController, context: Context) {
        controller.host.rootView = hosted(context)
        controller.zoomed = zoomed
        controller.photo = photo
        // Swiped away from: whole again by the time it is swiped back to.
        if !isOpen { controller.whole(animated: false) }
    }

    private func hosted(_ context: Context) -> AnyView {
        // A hosted view is a tree of its own: handed what this one holds.
        AnyView(content().environment(\.self, context.environment))
    }
}

final class PinchController: UIViewController, UIScrollViewDelegate {
    let host: UIHostingController<AnyView>
    var zoomed: (Bool) -> Void = { _ in }
    var photo: CGSize? {
        didSet { if photo != oldValue { fit() } }
    }

    private let scroll = UIScrollView()
    /// The size the content was last laid out to.
    private var page = CGSize.zero
    private var isLarger = false

    init(rootView: AnyView) {
        host = UIHostingController(rootView: rootView)
        super.init(nibName: nil, bundle: nil)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("PinchController is made in code")
    }

    override func loadView() {
        view = scroll
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        scroll.delegate = self
        scroll.minimumZoomScale = 1
        scroll.maximumZoomScale = PinchZoom.most
        scroll.showsHorizontalScrollIndicator = false
        scroll.showsVerticalScrollIndicator = false
        scroll.contentInsetAdjustmentBehavior = .never
        scroll.decelerationRate = .fast
        scroll.backgroundColor = .clear

        host.view.backgroundColor = .clear
        host.safeAreaRegions = []
        addChild(host)
        scroll.addSubview(host.view)
        host.didMove(toParent: self)

        let twice = UITapGestureRecognizer(target: self, action: #selector(tappedTwice))
        twice.numberOfTapsRequired = 2
        scroll.addGestureRecognizer(twice)
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        let size = scroll.bounds.size
        guard size != page, size.width > 0, size.height > 0 else { return }
        // Its first size, or another (the phone turned): the whole photo,
        // fitted to it.
        page = size
        scroll.zoomScale = 1
        host.view.frame = CGRect(origin: .zero, size: size)
        scroll.contentSize = size
        fit()
    }

    func whole(animated: Bool) {
        guard isViewLoaded, scroll.zoomScale != 1 else { return }
        scroll.setZoomScale(1, animated: animated)
    }

    /// How far it may be moved at the size it is now, and whether it is
    /// larger than whole.
    private func fit() {
        guard isViewLoaded else { return }
        let margin = PinchZoom.margin(page: page, photo: photo, zoom: scroll.zoomScale)
        let inset = UIEdgeInsets(top: margin.height, left: margin.width, bottom: margin.height, right: margin.width)
        if scroll.contentInset != inset { scroll.contentInset = inset }

        let larger = PinchZoom.isLarger(scroll.zoomScale)
        guard larger != isLarger else { return }
        isLarger = larger
        // Said after this pass: it can come in the middle of a layout.
        DispatchQueue.main.async { [zoomed] in zoomed(larger) }
    }

    @objc private func tappedTwice(_ tap: UITapGestureRecognizer) {
        if isLarger {
            scroll.setZoomScale(1, animated: true)
        } else {
            scroll.zoom(to: PinchZoom.part(around: tap.location(in: host.view), of: page), animated: true)
        }
    }

    // MARK: - UIScrollViewDelegate

    func viewForZooming(in scrollView: UIScrollView) -> UIView? {
        host.view
    }

    func scrollViewDidZoom(_ scrollView: UIScrollView) {
        fit()
    }
}
