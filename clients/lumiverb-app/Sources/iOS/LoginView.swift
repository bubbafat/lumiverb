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

    enum ServerChoice: Hashable {
        case demo
        case saved(String)
        case add
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Server", selection: $choice) {
                        Text("Lumiverb demo").tag(ServerChoice.demo)
                        ForEach(appState.servers.added, id: \.self) { server in
                            Text(SavedServers.label(for: server)).tag(ServerChoice.saved(server))
                        }
                        Text("Add a server…").tag(ServerChoice.add)
                    }
                    if choice == .add {
                        TextField("Server address", text: $newServer, prompt: Text("https://photos.example.com"))
                            .textContentType(.URL)
                            .autocapitalization(.none)
                            .autocorrectionDisabled()
                            .keyboardType(.URL)
                    }
                } header: {
                    Text("Server")
                } footer: {
                    if choice == .demo {
                        Text("Look around a shared library of sample photos at try.lumiverb.io. No account needed.")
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
                        SecureField("Password", text: $password)
                            .textContentType(.password)
                    }

                    Section {
                        Button {
                            connect()
                        } label: {
                            busyOr("Connect")
                        }
                        .disabled(selectedServer == nil || email.isEmpty || password.isEmpty || appState.isConnecting)
                    }

                    if case .saved = choice {
                        Section {
                            Button("Remove from this list", role: .destructive) {
                                confirmRemove = true
                            }
                            .disabled(appState.isConnecting)
                        }
                    }
                }

                if let error = appState.connectionError {
                    Section {
                        Text(error)
                            .foregroundColor(.red)
                    }
                }
            }
            .navigationTitle("Lumiverb")
            .onAppear {
                choice = Self.choice(for: appState.servers.lastUsed, in: appState.servers)
            }
            .onChange(of: choice) {
                appState.connectionError = nil
            }
            .confirmationDialog(
                "Remove this server from the list?",
                isPresented: $confirmRemove,
                titleVisibility: .visible
            ) {
                Button("Remove", role: .destructive) {
                    if case .saved(let server) = choice {
                        appState.removeServer(server)
                    }
                    choice = .demo
                }
            } message: {
                Text("Nothing on the server changes. You can add it again later.")
            }
            .task {
                await appState.restoreLastSession()
            }
        }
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
        guard let server = selectedServer else {
            appState.connectionError = "That doesn't look like a server address."
            return
        }
        Task {
            await appState.login(server: server, email: email, password: password)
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
