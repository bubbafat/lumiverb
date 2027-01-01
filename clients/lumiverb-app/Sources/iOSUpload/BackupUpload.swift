import ExtensionFoundation
import Foundation
import LumiverbKit
import Photos

/// The part of the app that iOS starts by itself, with the app closed: when there are new photos, and while files it
/// was given are on their way. Each time it gives iOS the next ones.
@main
struct BackupUpload: PHBackgroundResourceUploadJobExtension {
    /// `.processing`: iOS calls again in a while. `.completed`: once there's something new in Photos.
    func processJobs() async -> PHBackgroundResourceUploadProcessingResult {
        await Turn.shared.run() ? .processing : .completed
    }

    func willTerminate() async { await Turn.shared.stop() }
}

private actor Turn {
    static let shared = Turn()
    private var task: Task<Bool, Never>?

    func run() async -> Bool {
        let task = Task { await Self.take() }
        self.task = task
        return await task.value
    }

    func stop() async {
        task?.cancel()
        _ = await task?.value
    }

    /// Says whether iOS is to call again in a while.
    private static func take() async -> Bool {
        let store = KeychainHelper(thisDeviceOnly: true)
        let setup: BackupSetup?
        do {
            setup = try BackupSetup.read(from: store)
        } catch {
            return true // not unlocked since it was started: nobody can say whether backup is on
        }
        guard let setup, setup.isOn else {
            try? await HandOver.callOff()
            return false
        }
        guard !AppIsOpen.isSaid(in: store) else { return true }
        var report = HandOverReport.load(from: store) ?? HandOverReport(ranAt: .now)
        (report.ranAt, report.problem) = (.now, nil)
        defer { report.save(to: store) }
        do {
            return try await HandOver.run(setup) { ended in
                if ended.sent > 0 { report.sentAt = .now }
                // The server itself answers, or this turn ends before the next line matters.
                else if !ended.missed.isEmpty { report.problem = "iOS couldn't reach your server's port for backups." }
            }
        } catch let problem as BackupProblem {
            switch problem {
            case .notNow(let why): report.problem = why
            case .setUpAgain:
                report.problem = "Your server no longer knows this iPhone."
                try? await HandOver.callOff()
                return false
            case .unreachable: report.problem = nil // away from home, or waiting for Wi-Fi
            case .askAgain, .refused: break
            }
            return true
        } catch {
            return true
        }
    }
}
