import SwiftUI

/// A link to send: to one photo, to a project made of several, or to one of the
/// person's own projects, with who can open it. A link gives nobody access:
/// whoever opens it sees what they can see already. Only a project made public,
/// an account admin's to do, opens for everyone.
struct ShareSheet: View {
    enum What {
        case clips([String])
        case project(Project)
    }

    let what: What
    let client: APIClient?
    let collectionsState: CollectionsState?
    /// Whether they may make the project public.
    let canMakePublic: Bool
    /// Told that a project was made of the clips.
    let onMade: () -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var name: String
    @State private var link: URL?
    @State private var isWorking = false
    @State private var problem: String?
    @State private var saysCopied = false
    /// Who can open the project now, and who's picked to.
    @State private var isOpenTo: ProjectVisibility
    @State private var picked: ProjectVisibility
    /// "Only you" isn't sharing it, so it's there only once it's shared, or was.
    @State private var hasOnlyYou: Bool
    @State private var asksPassword = false
    @State private var password = ""
    @State private var remembers = false
    @FocusState private var isTypingPassword: Bool

    private static let guide = "https://docs.lumiverb.io/ratings-projects-sharing.html"
    private static let help = URL(string: guide + "#share-from-the-iphone-or-mac-app")!
    private static let publicHelp = URL(string: guide + "#what-a-public-page-shows")!

    init(
        _ what: What, name: String, client: APIClient?, collectionsState: CollectionsState?,
        canMakePublic: Bool = false, onMade: @escaping () -> Void = {}
    ) {
        self.what = what
        self.client = client
        self.collectionsState = collectionsState
        self.canMakePublic = canMakePublic
        self.onMade = onMade
        _name = State(initialValue: name)
        var now = ProjectVisibility.private
        if case .project(let project) = what {
            now = project.parsedVisibility
            if now != .private, let client {
                _link = State(initialValue: ClipLink.project(server: client.baseURL, project))
            }
        }
        _isOpenTo = State(initialValue: now)
        _hasOnlyYou = State(initialValue: now != .private)
        _picked = State(initialValue: now == .private ? .shared : now) // Share was tapped to share it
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
        case .project:
            switch picked {
            case .private: "Only you will be able to open it. The link stops working for everyone else."
            case .shared where isOpenTo == .private:
                "It's private now. Everyone in your account will be able to open it. They see only the photos they can see already."
            case .shared: "Only people in your account will be able to open it. They see only the photos they can see already."
            case .public where isOpenTo == .private:
                "It's private now. Anyone with the link will see it, without signing in."
            case .public: "Anyone with the link will see it, without signing in."
            }
        }
    }

    /// What the link does.
    private var opensFor: String {
        if one != nil { return "Opens for people who can see it already." }
        return isOpenTo == .public
            ? "Opens for anyone who can reach your server, without signing in."
            : "Opens for everyone in your account. They see only the photos they can see already."
    }

    /// Who the project can be opened to.
    private var choices: [ProjectVisibility] {
        var choices: [ProjectVisibility] = hasOnlyYou ? [.private, .shared] : [.shared]
        if canMakePublic || isOpenTo == .public { choices.append(.public) }
        return choices
    }

    private static func title(of visibility: ProjectVisibility) -> String {
        switch visibility {
        case .private: "Only you"
        case .shared: "Everyone in your account"
        case .public: "Anyone with the link"
        }
    }

    /// One photo has a link already; what's else is made on asking.
    private var one: String? {
        if case .clips(let ids) = what, ids.count == 1 { ids[0] } else { nil }
    }

    @ViewBuilder
    private var fields: some View {
        if let problem, !asksPassword { // else it's said beside the password
            Text(problem).foregroundStyle(.red).copiesWhenHeld(problem)
        }
        if case .project = what { whoFields }
        if let link, picked == isOpenTo || one != nil {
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
                Text(opensFor)
            }
        } else if one != nil {
            if problem == nil { ProgressView().frame(maxWidth: .infinity) }
        } else if case .clips = what {
            Section {
                TextField("Name", text: $name)
                    .disabled(isWorking)
            } footer: {
                explained(Self.help)
            }
        }
    }

    private func explained(_ help: URL) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(explanation)
            Link(help == Self.publicHelp ? "What they'll see" : "Help", destination: help).font(.footnote)
        }
    }

    /// Who can open the project, and the password for giving more access.
    @ViewBuilder
    private var whoFields: some View {
        Section {
            if choices.count > 1 {
                Picker("Who can open it", selection: $picked) {
                    ForEach(choices, id: \.self) { Text(Self.title(of: $0)).tag($0) }
                }
                .pickerStyle(.inline)
                .labelsHidden()
                .disabled(isWorking)
                .onChange(of: picked) { forgetPassword() }
            } else {
                Text(name)
            }
        } header: {
            if choices.count > 1 { Text("Who can open “\(name)”").textCase(nil) }
        } footer: {
            if picked != isOpenTo { explained(picked == .public ? Self.publicHelp : Self.help) }
        }
        if asksPassword, picked != isOpenTo {
            Section {
                SecureField("Your password", text: $password)
                    .textContentType(.password)
                    .focused($isTypingPassword)
                    .submitLabel(.done)
                    .onSubmit { if canChange { Task { await make() } } }
                    .onChange(of: password) { if !password.isEmpty { problem = nil } } // typing another
                if collectionsState?.remembersPassword == true {
                    Toggle("Don't ask again until I sign out", isOn: $remembers)
                        .disabled(isWorking)
                }
            } footer: {
                if let problem {
                    Text(problem).foregroundStyle(.red)
                } else {
                    Text("This gives more people access, so Lumiverb checks it's you.")
                }
            }
        }
    }

    private func forgetPassword() {
        asksPassword = false
        password = ""
        remembers = false
        problem = nil
    }

    private var canChange: Bool { !isWorking && picked != isOpenTo && (!asksPassword || !password.isEmpty) }

    private var closeButton: some View {
        Button(isWaitingToBeSaid ? "Cancel" : "Done") { dismiss() }
            .disabled(isWorking)
    }

    @ViewBuilder
    private var makeButton: some View {
        if isWorking {
            ProgressView().controlSize(.small)
        } else if case .project = what {
            if picked != isOpenTo {
                Button(picked == .public ? "Make public" : isOpenTo == .private ? "Share" : "Save") { Task { await make() } }
                    .disabled(!canChange)
            }
        } else if link == nil, one == nil {
            Button("Share") { Task { await make() } }
                .disabled(name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    /// Nothing's done yet that closing would leave as it is.
    private var isWaitingToBeSaid: Bool {
        if case .project = what { picked != isOpenTo } else { link == nil }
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
                if asksPassword, remembers {
                    try await collectionsState.rememberPassword(password)
                    forgetPassword() // it's not asked any more, whatever comes of the change
                }
                let changed = try await collectionsState.change(
                    project, to: picked, password: password.isEmpty ? nil : password)
                isOpenTo = changed.parsedVisibility
                picked = isOpenTo
                hasOnlyYou = true
                saysCopied = false
                link = isOpenTo == .private ? nil : ClipLink.project(server: client.baseURL, changed)
                forgetPassword()
            }
        } catch APIError.passwordNeeded {
            asksPassword = true
            isTypingPassword = true
        } catch APIError.wrongPassword {
            password = ""
            isTypingPassword = true
            say(APIError.said(APIError.wrongPassword))
        } catch {
            say("Couldn't \(isOpenTo == .private || one != nil ? "share it" : "change who can open it"): \(APIError.said(error))")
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
