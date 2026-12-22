import Foundation

/// The files the last backup couldn't send and why, one per line, in
/// ~/Library/Logs/Ugreen Drive/backup-failures.log. Each run starts it over.
enum BackupFailureLog {
    static var url: URL {
        HelperLog.url.deletingLastPathComponent().appendingPathComponent("backup-failures.log")
    }

    static var exists: Bool { FileManager.default.fileExists(atPath: url.path) }

    /// The failures in `ugd backup`'s JSON result.
    static func failures(_ stdout: Data) -> [(path: String, error: String)] {
        guard let obj = try? JSONSerialization.jsonObject(with: stdout) as? [String: Any],
              let failed = obj["failed"] as? [[String: Any]] else { return [] }
        return failed.map { ($0["path"] as? String ?? "?", $0["error"] as? String ?? "unknown error") }
    }

    static func clear(_ file: URL = url) {
        try? FileManager.default.removeItem(at: file)
    }

    static func append(stdout: Data, to file: URL = url) {
        let lines = failures(stdout).map { "\($0.path): \($0.error)\n" }.joined()
        guard !lines.isEmpty else { return }
        let fm = FileManager.default
        do {
            try fm.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            if !fm.fileExists(atPath: file.path) { fm.createFile(atPath: file.path, contents: nil) }
            let handle = try FileHandle(forWritingTo: file)
            defer { try? handle.close() }
            try handle.seekToEnd()
            try handle.write(contentsOf: Data(lines.utf8))
        } catch {
            NSLog("Couldn't write the backup failure log: %@", error.localizedDescription)
        }
    }
}
