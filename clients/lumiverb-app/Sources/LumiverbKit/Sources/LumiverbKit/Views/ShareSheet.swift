import SwiftUI

/// A link to send: to one photo, to a project made of several, or to a project
/// that's private until now. It gives nobody access: whoever opens it sees what
/// they can see already.
struct ShareSheet: View {
    enum What {
        case clips([String])
        case project(Project)
    }

    let what: What
    let client: APIClient?
    let collectionsState: CollectionsState?
    /// Told that a project was made of the clips.
    let onMade: () -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var name: String
    @State private var link: URL?
    @State private var isWorking = false
    @State private var problem: String?
    @State private var saysCopied = false

    private static let help = URL(string: "https://docs.lumiverb.io/ratings-projects-sharing.html#share-from-the-iphone-or-mac-app")!

    init(
        _ what: What, name: String, client: APIClient?, collectionsState: CollectionsState?,
        onMade: @escaping () -> Void = {}
    ) {
        self.what = what
        self.client = client
        self.collectionsState = collectionsState
        self.onMade = onMade
        _name = State(initialValue: name)
    }

    var body: some View {
        content
            .interactiveDismissDisabled(isWorking)
            .task { await linkToOne() }
    }

    #if os(iOS)
    private var content: some View {
        NavigationStack {
            Form { fields }
                .navigationTitle(title)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { closeButton }
                    ToolbarItem(placement: .confirmationAction) { makeButton }
                }
        }
        .presentationDetents([.medium, .large])
        .presentationBackground(Color(.systemGroupedBackground)) // the photos show through otherwise
    }
    #else
    private var content: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title).font(.headline)
            fields
            HStack {
                closeButton.keyboardShortcut(.cancelAction)
                Spacer()
                makeButton.keyboardShortcut(.defaultAction)
            }
        }
        .padding()
        .frame(width: 380)
    }
    #endif

    private var title: String {
        switch what {
        case .clips(let ids): ids.count == 1 ? "Share photo" : "Share \(ids.count) photos"
        case .project: "Share project"
        }
    }

    private var explanation: String {
        switch what {
        case .clips: "Makes a project everyone in your account can open. They see only the photos they can see already."
        case .project: "It's private now. Everyone in your account will be able to open it. They see only the photos they can see already."
        }
    }

    /// One photo has a link already; what's else is made on asking.
    private var one: String? {
        if case .clips(let ids) = what, ids.count == 1 { ids[0] } else { nil }
    }

    @ViewBuilder
    private var fields: some View {
        if let problem {
            Text(problem).foregroundStyle(.red).copiesWhenHeld(problem)
        }
        if let link {
            Section {
                ShareLink(item: link) { Label("Send link", systemImage: "square.and.arrow.up") }
                Button {
                    copyToPasteboard(link.absoluteString)
                    saysCopied = true
                    AccessibilityNotification.Announcement("Copied").post()
                } label: {
                    Label(saysCopied ? "Copied" : "Copy link", systemImage: saysCopied ? "checkmark" : "doc.on.doc")
                }
            } footer: {
                Text(one == nil
                    ? "Opens for everyone in your account. They see only the photos they can see already."
                    : "Opens for people who can see it already.")
            }
        } else if one != nil {
            if problem == nil { ProgressView().frame(maxWidth: .infinity) }
        } else {
            Section {
                if case .clips = what {
                    TextField("Name", text: $name)
                        .disabled(isWorking)
                } else {
                    Text(name)
                }
            } footer: {
                VStack(alignment: .leading, spacing: 8) {
                    Text(explanation)
                    Link("Help", destination: Self.help).font(.footnote)
                }
            }
        }
    }

    private var closeButton: some View {
        Button(link == nil ? "Cancel" : "Done") { dismiss() }
            .disabled(isWorking)
    }

    @ViewBuilder
    private var makeButton: some View {
        if isWorking {
            ProgressView().controlSize(.small)
        } else if link == nil, one == nil {
            Button("Share") { Task { await make() } }
                .disabled(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    /// One photo's address names its library, which a selection doesn't.
    private func linkToOne() async {
        guard let one, link == nil, let client else { return }
        do {
            let clip: AssetDetail = try await client.get("/v1/assets/\(one)")
            link = ClipLink.url(server: client.baseURL, assetId: clip.assetId, libraryId: clip.libraryId)
        } catch {
            say("Couldn't get its link: \(APIError.said(error))")
        }
    }

    private func make() async {
        guard let client, let collectionsState else { return }
        isWorking = true
        problem = nil
        defer { isWorking = false }
        do {
            switch what {
            case .clips(let ids):
                let made = try await collectionsState.share(
                    ids, as: name.trimmingCharacters(in: .whitespacesAndNewlines))
                link = ClipLink.project(server: client.baseURL, made)
                onMade()
            case .project(let project):
                link = ClipLink.project(server: client.baseURL, try await collectionsState.share(project))
            }
        } catch {
            say("Couldn't share it: \(APIError.said(error))")
        }
    }

    private func say(_ what: String) {
        problem = what
        AccessibilityNotification.Announcement(what).post()
    }
}

extension View {
    /// Share what's selected, while `isSharing`. Once it's a project, nothing
    /// is selected any more: sharing again would make another.
    public func sharesSelected(
        _ isSharing: Binding<Bool>, browseState: BrowseState, client: APIClient?, name: String? = nil
    ) -> some View {
        modifier(SharesSelected(isSharing: isSharing, browseState: browseState, client: client, name: name))
    }
}

private struct SharesSelected: ViewModifier {
    @Binding var isSharing: Bool
    let browseState: BrowseState
    let client: APIClient?
    let name: String?
    @Environment(\.collectionsState) private var collectionsState
    @State private var isMade = false

    func body(content: Content) -> some View {
        content.sheet(isPresented: $isSharing, onDismiss: {
            if isMade { browseState.clearSelection() }
            isMade = false
        }) {
            ShareSheet(
                .clips(Array(browseState.selectedAssetIds)),
                name: name ?? browseState.daysOfSelected ?? "Shared photos",
                client: client, collectionsState: collectionsState,
                onMade: { isMade = true })
        }
    }
}
