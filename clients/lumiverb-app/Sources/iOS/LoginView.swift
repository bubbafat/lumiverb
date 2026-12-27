import SwiftUI
import LumiverbKit

/// Sign-in: pick a server (the Lumiverb demo, a server signed in to before,
/// or a new one), then try the demo or sign in with a password.
struct LoginView: View {
    @ObservedObject var appState: iOSAppState
    @State private var choice: ServerChoice = .demo
    @State private var newServer: String = ""
    @State private var email: String = ""
    @State private var password: String = ""
    @State private var confirmRemove = false
    @FocusState private var typing: Bool

    enum ServerChoice: Hashable {
        case demo
        case saved(String)
        case add
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Server", selection: pickedByHand) {
                        Text("Lumiverb demo").tag(ServerChoice.demo)
                        ForEach(appState.servers.added, id: \.self) { server in
                            Text(SavedServers.label(for: server)).tag(ServerChoice.saved(server))
                        }
                        Text("Add a server…").tag(ServerChoice.add)
                    }
                    if choice == .add {
                        TextField("Server address", text: $newServer, prompt: Text("http://studio.local:6464"))
                            .textContentType(.URL)
                            .autocapitalization(.none)
                            .autocorrectionDisabled()
                            .keyboardType(.URL)
                            .focused($typing)
                            .onChange(of: newServer) { appState.connectionError = nil } // it's about another address
                    }
                } header: {
                    Text("Server")
                } footer: {
                    if choice == .demo {
                        Text("Look around a shared library of sample photos at try.lumiverb.io. No account needed.")
                    } else if choice == .add, !newServer.trimmingCharacters(in: .whitespaces).isEmpty,
                              SavedServers.normalize(newServer) == nil {
                        Text("That doesn't look like a server address.")
                    } else if choice == .add {
                        Text("The address you open Lumiverb at in a browser.")
                    }
                }

                if choice == .demo {
                    Section {
                        Button {
                            Task { await appState.tryTheDemo() }
                        } label: {
                            busyOr("Try the demo")
                        }
                        .disabled(appState.isConnecting)
                    }
                } else {
                    Section("Credentials") {
                        TextField("Email", text: $email)
                            .textContentType(.emailAddress)
                            .autocapitalization(.none)
                            .keyboardType(.emailAddress)
                            .focused($typing)
                        SecureField("Password", text: $password)
                            .textContentType(.password)
                            .focused($typing)
                    }

                    Section {
                        Button {
                            connect()
                        } label: {
                            busyOr("Connect")
                        }
                        .disabled(selectedServer == nil || email.isEmpty || password.isEmpty || appState.isConnecting)
                    }
                }

                if let error = appState.connectionError {
                    Section {
                        Text(error)
                            .foregroundColor(.red)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .copiesWhenHeld(error)
                        if appState.canTryAgain {
                            Button("Try again") { Task { await appState.tryAgain() } }
                                .disabled(appState.isConnecting)
                        }
                        if let plain = appState.plainServer {
                            Button("Connect to \(plain)") { connect(to: plain) }
                                .disabled(email.isEmpty || password.isEmpty || appState.isConnecting)
                        }
                        ForEach(appState.connectionLinks) { link in
                            Link(link.title, destination: link.url)
                        }
                    } footer: {
                        if appState.plainServer != nil {
                            Text("Fine on a home network you trust, or over Tailscale.")
                        }
                    }
                }

                if case .saved = choice {
                    Section {
                        Button("Remove from this list", role: .destructive) {
                            confirmRemove = true
                        }
                        .disabled(appState.isConnecting)
                    }
                }

                Section {
                    Link("Privacy Policy", destination: privacyPolicyURL)
                        .font(.footnote)
                }
            }
            .navigationTitle("Lumiverb")
            .onAppear {
                // Not through `pickedByHand`: a message about the session
                // that just ended has to stay on screen.
                choice = Self.choice(for: appState.servers.lastUsed, in: appState.servers)
            }
            .confirmationDialog(
                "Remove this server from the list?",
                isPresented: $confirmRemove,
                titleVisibility: .visible
            ) {
                Button("Remove", role: .destructive) {
                    if case .saved(let server) = choice {
                        Task { await appState.removeServer(server) }
                    }
                    choice = .demo
                }
            } message: {
                Text("You can add it again later.")
            }
            .task {
                await appState.restoreLastSession()
            }
        }
    }

    /// The picker's choice. A choice made by hand clears the last message.
    private var pickedByHand: Binding<ServerChoice> {
        Binding(
            get: { choice },
            set: { picked in
                choice = picked
                appState.connectionError = nil
            }
        )
    }

    /// The server to sign in to: a saved one, or the address being added.
    private var selectedServer: String? {
        switch choice {
        case .demo: return SavedServers.demo
        case .saved(let server): return server
        case .add: return SavedServers.normalize(newServer)
        }
    }

    private func connect() {
        typing = false // the keyboard would cover what comes back
        guard let server = selectedServer else {
            appState.connectionError = "That doesn't look like a server address."
            return
        }
        connect(to: server, hasNoScheme: choice == .add && !newServer.contains("://"))
    }

    private func connect(to server: String, hasNoScheme: Bool = false) {
        Task {
            await appState.login(server: server, email: email, password: password, hasNoScheme: hasNoScheme)
        }
    }

    @ViewBuilder
    private func busyOr(_ title: String) -> some View {
        if appState.isConnecting {
            ProgressView()
                .frame(maxWidth: .infinity)
        } else {
            Text(title)
                .frame(maxWidth: .infinity)
        }
    }

    private static func choice(for server: String?, in servers: SavedServers) -> ServerChoice {
        guard let server, server != SavedServers.demo else { return .demo }
        return servers.added.contains(server) ? .saved(server) : .demo
    }
}
