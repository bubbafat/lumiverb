import Foundation

/// Moving the open clip to the trash, and back.
extension BrowseState {
    public enum TrashButton: Equatable, Sendable {
        /// They may not move this clip to the trash, or any clip.
        case hidden
        /// Not known yet (the clip's details aren't here), or a move is under way.
        case waiting
        case ready
    }

    public var roles: Roles { Roles(account: appContext.accountRole, libraries: appContext.libraries) }

    /// Only an editor or admin of the account has projects to add to.
    public var canAddToProjects: Bool { !appContext.readsOnly && roles.editsAccount }

    /// Only an admin of the account makes a project public, one of their own.
    public var canMakePublic: Bool { canAddToProjects && roles.administersAccount }

    public var trashButton: TrashButton {
        guard !appContext.readsOnly, roles.editsSomeLibrary else { return .hidden }
        // The clip's library says whether they may. Until the open clip's
        // details are here that is read from the clip before it
        // (`Loaded.shown`), so the button keeps its place through a swipe.
        // It works once this clip's own are known.
        guard let shown = clipDetail.shown else { return .waiting }
        guard roles.edits(library: shown.libraryId) else { return .hidden }
        return clipDetail.value == nil || isTrashing ? .waiting : .ready
    }

    /// The items to show: all but what was moved to the trash from here.
    /// Filter before counting, grouping or finding the last one.
    public func inSight<Item>(_ items: [Item], id: (Item) -> String) -> [Item] {
        trashedIds.isEmpty ? items : items.filter { !trashedIds.contains(id($0)) }
    }

    /// The server lists these, so they aren't in the trash (put back from
    /// the web app, say).
    public func listed(_ ids: [String]) {
        if !trashedIds.isEmpty { trashedIds.subtract(ids) }
    }

    /// Moved to the trash, or put back, in another tab: it goes from these
    /// lists, or comes back to them, too.
    public func trashed(elsewhere ids: Set<String>) {
        if trashedIds != ids { trashedIds = ids }
    }

    /// Move the open clip to the trash, then open the next one (after the
    /// last, the one before it), or close when none is left. A clip in projects is asked about first
    /// (`trashAsk`); say yes with `removeFromProjects`.
    public func trashOpenClip(removeFromProjects: Bool = false) async {
        guard let client, let id = selectedAssetId, !isTrashing else { return }
        isTrashing = true
        defer { isTrashing = false }
        trashAsk = nil
        notice = nil
        do {
            try await client.trashAsset(id: id, removeFromProjects: removeFromProjects)
        } catch APIError.inProjects(let usage) {
            if selectedAssetId == id { trashAsk = usage }
            return
        } catch {
            notice = Notice("Couldn't move it to the trash: \(APIError.said(error))", isProblem: true)
            return
        }
        // Read what comes next before the clip leaves the list.
        let ids = displayedAssetIds
        let next = ids.firstIndex(of: id).flatMap { at in
            ids[(at + 1)...].first { $0 != id } ?? ids[..<at].last
        }
        trashedIds.insert(id)
        selectedAssetIds.remove(id)
        notice = Notice("Moved to the trash.", undoTrashOf: id)
        // They may have moved on, or closed it, while the server answered.
        guard selectedAssetId == id else { return }
        if let next { await showInLightbox(next) } else { closeLightbox() }
    }

    /// Take a clip back out of the trash, to where it was, and show it again
    /// if a clip is open.
    public func undoTrash(of id: String) async {
        guard let client else { return }
        notice = nil
        do {
            try await client.restoreAsset(id: id)
        } catch {
            // The server's 409s (another clip is there now, its library is in
            // the trash) stay so however often it's tried.
            var again = true
            if case APIError.serverError(409, _) = error { again = false }
            notice = Notice("Couldn't undo: \(APIError.said(error))", undoTrashOf: again ? id : nil, isProblem: true)
            return
        }
        trashedIds.remove(id)
        notice = Notice("Back out of the trash.")
        if selectedAssetId != nil { await showInLightbox(id) }
    }
}
