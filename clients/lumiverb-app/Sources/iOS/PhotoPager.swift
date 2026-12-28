import SwiftUI
import UIKit
import LumiverbKit

/// Clips side by side, one to a page: a swipe drags the next page in under
/// the finger and lets go of it into place, as Google Photos and Apple's
/// Photos do.
///
/// UIKit's page view controller does the moving. It is what paged screens
/// on the phone are made of, so the feel is the system's own, and it is
/// told which page to show and says which one a swipe ended on: what is on
/// screen and what the buttons act on can't come apart, turned phone or not.
/// (A paging `ScrollView` over a lazy stack was tried first: asked for a
/// page far along, or turned back upright, it could rest on another page
/// than the one it reported.)
///
/// `open` leads: whenever it isn't the page showing, the pager goes to it.
/// A swipe is the one thing that goes the other way, through `turned`.
struct PhotoPager<Page: View>: UIViewControllerRepresentable {
    /// The clips, in order, each once (`PhotoPages.pages`).
    let pages: [String]
    /// The clip whose page shows.
    let open: String?
    /// A swipe ended on another clip's page.
    let turned: (String) -> Void
    /// A clip's page.
    @ViewBuilder let page: (String) -> Page

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIViewController(context: Context) -> UIPageViewController {
        let controller = PhotoPagesController(
            transitionStyle: .scroll,
            navigationOrientation: .horizontal,
            // Black between two photos as one slides out and the next in.
            options: [.interPageSpacing: PhotoPages.gap]
        )
        controller.dataSource = context.coordinator
        controller.delegate = context.coordinator
        controller.view.backgroundColor = .clear
        controller.resized = { [weak controller, coordinator = context.coordinator] in
            if let controller { coordinator.resized(controller) }
        }
        return controller
    }

    func updateUIViewController(_ controller: UIPageViewController, context: Context) {
        context.coordinator.show(self, environment: context.environment, in: controller)
    }

    @MainActor
    final class Coordinator: NSObject, UIPageViewControllerDataSource, UIPageViewControllerDelegate {
        private var pager: PhotoPager
        private var environment = EnvironmentValues()
        /// The pages alive now: the one showing, and those the controller
        /// holds ready either side of it.
        private let hosts = NSHashTable<PhotoPageHost>.weakObjects()
        /// Sliding to a page it was told to show, not swiped to.
        private var isSliding = false
        /// The pages as they were when the controller was last given its
        /// page: the ones it holds ready either side are from this list.
        private var known: [String] = []
        /// It may hold a page ready that is no neighbour of the one showing.
        private var isStale = false

        init(_ pager: PhotoPager) {
            self.pager = pager
        }

        /// Take in what there is to show now: every live page redrawn, and
        /// the open clip's page showing.
        func show(_ pager: PhotoPager, environment: EnvironmentValues, in controller: UIPageViewController) {
            self.pager = pager
            self.environment = environment
            for host in hosts.allObjects {
                host.rootView = content(host.clip)
            }
            settle(controller)
        }

        /// Bring the open clip's page up if another is showing.
        private func settle(_ controller: UIPageViewController) {
            // Mid-slide, under a finger, or coasting after one: the page
            // controller mustn't be given pages while it moves. Each of
            // those runs this again when it ends.
            guard let open = pager.open, !isSliding, !isSwiping(controller) else { return }
            let showing = (controller.viewControllers?.first as? PhotoPageHost)?.clip
            if showing != open {
                let back = PhotoPages.isBack(from: showing, to: open, before: known, now: pager.pages)
                go(to: open, back: back, animated: showing != nil, in: controller)
            } else if isStale || PhotoPages.ahead(of: open, in: known) != PhotoPages.ahead(of: open, in: pager.pages) {
                // The pages held ready either side aren't its neighbours
                // any more: given its page again, it asks for them afresh.
                go(to: open, back: false, animated: false, in: controller)
            } else {
                // A list that changed further off (more of it loaded) leaves
                // the page alone: a video on it plays on.
                known = pager.pages
            }
        }

        private func go(to clip: String, back: Bool, animated: Bool, in controller: UIPageViewController) {
            let page = host(clip)
            let direction: UIPageViewController.NavigationDirection = back ? .reverse : .forward
            known = pager.pages
            isStale = false
            guard animated else {
                controller.setViewControllers([page], direction: direction, animated: false)
                return
            }
            isSliding = true
            controller.setViewControllers([page], direction: direction, animated: true) { [weak self, weak controller] _ in
                Task { @MainActor in
                    guard let self, let controller else { return }
                    self.isSliding = false
                    // After a slide it was told to make, the controller can
                    // keep the page it left as a neighbour.
                    self.isStale = true
                    self.settle(controller)
                }
            }
        }

        /// Turned while its pages moved, the page controller can be left
        /// half-way between two of them: put back on the open clip's page.
        func resized(_ controller: UIPageViewController) {
            guard let open = pager.open, isBetweenPages(controller) else { return }
            isSliding = false
            go(to: open, back: false, animated: false, in: controller)
        }

        /// The scroll view the page controller moves its pages in.
        private func scroll(of controller: UIPageViewController) -> UIScrollView? {
            controller.view.subviews.lazy.compactMap { $0 as? UIScrollView }.first
        }

        /// A finger is on the pages, or they are still moving from one.
        private func isSwiping(_ controller: UIPageViewController) -> Bool {
            guard let scroll = scroll(of: controller) else { return false }
            return scroll.isTracking || scroll.isDragging || scroll.isDecelerating
        }

        /// The pages rest somewhere other than on a page.
        private func isBetweenPages(_ controller: UIPageViewController) -> Bool {
            guard let scroll = scroll(of: controller), scroll.bounds.width > 0 else { return true }
            let past = abs(scroll.contentOffset.x.truncatingRemainder(dividingBy: scroll.bounds.width))
            return min(past, scroll.bounds.width - past) > 1
        }

        private func content(_ clip: String) -> AnyView {
            // A hosted page is a tree of its own: what the photo viewer's
            // environment holds (the caches, read-only) is handed to it.
            AnyView(pager.page(clip).environment(\.self, environment))
        }

        private func host(_ clip: String) -> PhotoPageHost {
            if let live = hosts.allObjects.first(where: { $0.clip == clip }) { return live }
            let host = PhotoPageHost(clip: clip, rootView: content(clip))
            hosts.add(host)
            return host
        }

        private func neighbour(of shown: UIViewController, by step: Int) -> UIViewController? {
            guard let clip = (shown as? PhotoPageHost)?.clip,
                  let at = pager.pages.firstIndex(of: clip),
                  pager.pages.indices.contains(at + step) else { return nil }
            return host(pager.pages[at + step])
        }

        // MARK: - UIPageViewControllerDataSource

        func pageViewController(
            _ controller: UIPageViewController,
            viewControllerBefore shown: UIViewController
        ) -> UIViewController? {
            neighbour(of: shown, by: -1)
        }

        func pageViewController(
            _ controller: UIPageViewController,
            viewControllerAfter shown: UIViewController
        ) -> UIViewController? {
            neighbour(of: shown, by: 1)
        }

        // MARK: - UIPageViewControllerDelegate

        func pageViewController(
            _ controller: UIPageViewController,
            didFinishAnimating finished: Bool,
            previousViewControllers: [UIViewController],
            transitionCompleted completed: Bool
        ) {
            // A swipe that went through: its page is the open clip now. One
            // let go of early changes nothing.
            if completed,
               let clip = (controller.viewControllers?.first as? PhotoPageHost)?.clip,
               clip != pager.open {
                pager.turned(clip)
            }
            // What was held back while it moved (the open clip changed from
            // elsewhere mid-swipe).
            Task { @MainActor [weak self, weak controller] in
                guard let self, let controller else { return }
                self.settle(controller)
            }
        }
    }
}

/// The page controller, saying when it has been given another size.
final class PhotoPagesController: UIPageViewController {
    var resized: (() -> Void)?

    override func viewWillTransition(to size: CGSize, with coordinator: any UIViewControllerTransitionCoordinator) {
        super.viewWillTransition(to: size, with: coordinator)
        coordinator.animate(alongsideTransition: nil) { [weak self] _ in self?.resized?() }
    }
}

/// One clip's page in the pager.
final class PhotoPageHost: UIHostingController<AnyView> {
    let clip: String

    init(clip: String, rootView: AnyView) {
        self.clip = clip
        super.init(rootView: rootView)
        view.backgroundColor = .clear
        // A page slides in from past the screen's edge: it mustn't shrink
        // from the notch's margin on its way.
        safeAreaRegions = []
    }

    @available(*, unavailable)
    @MainActor required dynamic init?(coder: NSCoder) {
        fatalError("PhotoPageHost is made in code")
    }
}
