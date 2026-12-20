import Foundation
import NetFS

/// Mounts the helper's WebDAV URL with Apple's own client (NetFS), so the
/// volume shows up in /Volumes and under Finder › Locations.
enum Mounter {
    struct MountError: LocalizedError {
        let status: Int32
        var errorDescription: String? {
            let reason = String(cString: strerror(status))
            return "macOS couldn't mount the drive (\(reason), code \(status))."
        }
    }

    /// How long to wait for macOS before giving up, so a stuck request can't block reconnects.
    static let mountTimeout: TimeInterval = 180

    /// Mounts `url` and returns the mount point. NetFS can leave its completion pending long
    /// after the volume is already mounted (for example while a macOS permission prompt sits
    /// unanswered), so this also watches /Volumes and finishes as soon as the volume shows up.
    static func mount(_ url: URL, user: String, password: String) async throws -> URL {
        try await withCheckedThrowingContinuation { continuation in
            let once = Once(continuation)
            var requestID: AsyncRequestID?
            let openOptions: NSMutableDictionary = [kNAUIOptionKey: kNAUIOptionNoUI]
            // Soft mount: if the helper is gone, file calls fail instead of hanging Finder.
            let mountOptions: NSMutableDictionary = [kNetFSSoftMountKey: true]
            let started = NetFSMountURLAsync(
                url as CFURL, nil, user as CFString, password as CFString,
                openOptions, mountOptions, &requestID, .main
            ) { status, _, points in
                if status == 0, let path = (points as? [String])?.first {
                    once.finish(.success(URL(fileURLWithPath: path)))
                } else if let mounted = volume(for: url, in: webdavVolumes()) {
                    once.finish(.success(mounted))
                } else {
                    once.finish(.failure(MountError(status: status == 0 ? EIO : status)))
                }
            }
            if started != 0 {
                once.finish(.failure(MountError(status: started)))
                return
            }
            watch(url, once: once, deadline: Date().addingTimeInterval(mountTimeout))
        }
    }

    private static func watch(_ url: URL, once: Once, deadline: Date) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
            guard !once.done else { return }
            if let mounted = volume(for: url, in: webdavVolumes()) {
                once.finish(.success(mounted))
            } else if Date() >= deadline {
                once.finish(.failure(MountError(status: ETIMEDOUT)))
            } else {
                watch(url, once: once, deadline: deadline)
            }
        }
    }

    /// The volume mounted from exactly this helper URL (same loopback port and path), if any.
    static func volume(for url: URL, in volumes: [(volume: URL, source: URL)]) -> URL? {
        volumes.first { $0.source.host == url.host && $0.source.port == url.port && $0.source.path == url.path }?.volume
    }

    /// Resumes a continuation exactly once; NetFS and the /Volumes watch race to finish it.
    /// Both run on the main queue, so no lock is needed.
    private final class Once {
        private var continuation: CheckedContinuation<URL, Error>?
        var done: Bool { continuation == nil }
        init(_ continuation: CheckedContinuation<URL, Error>) { self.continuation = continuation }
        func finish(_ result: Result<URL, Error>) {
            continuation?.resume(with: result)
            continuation = nil
        }
    }

    /// Mounted WebDAV volumes with the server URL each was mounted from. Reads the kernel's
    /// cached mount table (MNT_NOWAIT), so a slow or hung network volume can't block the caller.
    static func webdavVolumes() -> [(volume: URL, source: URL)] {
        let count = getfsstat(nil, 0, MNT_NOWAIT)
        guard count > 0 else { return [] }
        var table: [Darwin.statfs] = Array(repeating: .init(), count: Int(count))
        let filled = table.withUnsafeMutableBufferPointer {
            getfsstat($0.baseAddress, Int32(MemoryLayout<Darwin.statfs>.stride * Int(count)), MNT_NOWAIT)
        }
        guard filled > 0 else { return [] }
        return table.prefix(Int(filled)).compactMap { info -> (volume: URL, source: URL)? in
            var info = info
            let type = withUnsafeBytes(of: &info.f_fstypename) { String(cString: $0.bindMemory(to: CChar.self).baseAddress!) }
            let from = withUnsafeBytes(of: &info.f_mntfromname) { String(cString: $0.bindMemory(to: CChar.self).baseAddress!) }
            let on = withUnsafeBytes(of: &info.f_mntonname) { String(cString: $0.bindMemory(to: CChar.self).baseAddress!) }
            guard type == "webdav", let source = URL(string: from) else { return nil }
            return (URL(fileURLWithPath: on, isDirectory: true), source)
        }
    }

    /// Our volumes: mounted from a loopback helper at the given path.
    static func helperVolumes(path: String) -> [(volume: URL, source: URL)] {
        webdavVolumes().filter { $0.source.host == "127.0.0.1" && $0.source.path == path }
    }

    static func unmount(_ volume: URL, force: Bool) throws {
        if Darwin.unmount(volume.path, force ? MNT_FORCE : 0) != 0 {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
    }
}
