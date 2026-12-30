import SwiftUI

/// Sheet for adding clips to one or more of the person's own projects, or
/// to a new one. Stays open and says why when a project refuses.
public struct AddToCollectionSheet: View {
    @ObservedObject public var collectionsState: CollectionsState
    public let assetIds: [String]
    /// Told what happened once every project took them, as the sheet closes.
    public let onDone: (String) -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var selectedIds: Set<String> = []
    @State private var showCreate = false
    @State private var newName = ""
    @State private var isWorking = false
    /// What was done, and what wasn't, when a project refused.
    @State private var done: String?
    @State private var problem: String?

    public init(collectionsState: CollectionsState, assetIds: [String], onDone: @escaping (String) -> Void = { _ in }) {
        self.collectionsState = collectionsState
        self.assetIds = assetIds
        self.onDone = onDone
    }

    public var body: some View {
        content
            // Named in an alert, not a second sheet: one line to type.
            .alert("New project", isPresented: $showCreate) {
                TextField("Name", text: $newName)
                Button("Create", action: create)
                Button("Cancel", role: .cancel) { newName = "" }
            }
            .task {
                if collectionsState.projects.value == nil {
                    await collectionsState.loadCollections()
                    problem = collectionsState.error
                }
            }
    }

    #if os(iOS)
    private var content: some View {
        NavigationStack {
            projects
                .navigationTitle("Add to a project")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { dismiss() }
                    }
                    ToolbarItem(placement: .confirmationAction) { addButton }
                }
        }
        .presentationDetents([.medium, .large])
        .solidSheet()
    }
    #else
    private var content: some View {
        VStack(spacing: 0) {
            Text("Add to a project")
                .font(.headline)
                .padding()
            projects
            Divider()
            HStack {
                Button("Cancel") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                addButton
                    .keyboardShortcut(.defaultAction)
            }
            .padding()
        }
        .frame(minWidth: 350, minHeight: 300)
    }
    #endif

    private var projects: some View {
        List {
            if done != nil || problem != nil {
                Section {
                    if let done { Text(done) }
                    if let problem { ProblemLabel(problem, font: .subheadline) }
                }
                .font(.subheadline)
            }
            Section {
                // First, as it is there from the start: the projects come
                // in under it and it stays put. (Google Photos has "New
                // album" above the albums too.)
                Button {
                    showCreate = true
                } label: {
                    Label("New project…", systemImage: "plus")
                }
                .disabled(isWorking)
                ForEach(collectionsState.ownCollections) { project in
                    row(project)
                }
            }
        }
        .overlay {
            // Not known yet (`Loaded`), and not a list that didn't come:
            // that is said above.
            if collectionsState.projects.value == nil, problem == nil { WaitingView() }
        }
    }

    private func row(_ project: Project) -> some View {
        let selected = selectedIds.contains(project.projectId)
        return Button {
            if selected { selectedIds.remove(project.projectId) } else { selectedIds.insert(project.projectId) }
        } label: {
            HStack {
                Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                    .foregroundColor(selected ? Theme.accent : .secondary)
                    .accessibilityHidden(true)
                Text(project.name)
                Spacer()
                Text("\(project.assetCount)")
                    .font(.caption)
                    .foregroundColor(.secondary)
                    .accessibilityLabel("\(project.assetCount) item\(project.assetCount == 1 ? "" : "s")")
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(isWorking)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var addButton: some View {
        Button("Add", action: add)
            .disabled(selectedIds.isEmpty || isWorking)
    }

    private func add() {
        isWorking = true
        Task {
            let result = await collectionsState.add(assetIds: assetIds, to: selectedIds)
            isWorking = false
            guard result.problem != nil else {
                if let done = result.done { onDone(done) }
                dismiss()
                return
            }
            // The ones that took them are done: trying again asks the rest.
            done = result.done
            problem = result.problem
            selectedIds = result.refused
            // The sheet stays open: say why to someone who can't see it.
            let said = [result.done, result.problem].compactMap { $0 }.joined(separator: " ")
            AccessibilityNotification.Announcement(said).post()
        }
    }

    private func create() {
        let name = newName.trimmingCharacters(in: .whitespacesAndNewlines)
        newName = ""
        guard !name.isEmpty else { return }
        isWorking = true
        Task {
            if let created = await collectionsState.createCollection(name: name) {
                selectedIds.insert(created.projectId)
                problem = nil
            } else {
                problem = collectionsState.error
            }
            isWorking = false
        }
    }
}
