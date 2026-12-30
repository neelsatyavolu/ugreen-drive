import Foundation

/// Apple's `webdavfs_agent`, the process behind each mounted WebDAV volume.
/// It leaks about 2 KB for every folder listing, even of a folder it has
/// listed before, so something that keeps scanning the volume grows it by
/// gigabytes. Only unmounting frees that memory.
enum WebDAVAgent {
    /// About a million folder listings: far past normal use of the volume.
    static let memoryLimit: UInt64 = 2 << 30
    /// From here on, don't wait for a quiet moment (see `unmountAttempts`).
    static let urgentLimit: UInt64 = 3 << 30

    /// How long after a write the volume counts as idle, so a copy of many
    /// files isn't cut off between two of them.
    static let quietTime: TimeInterval = 120

    static func shouldRemount(footprint: UInt64?, busy: Bool, lastWrite: Date?, now: Date) -> Bool {
        guard let footprint, footprint > memoryLimit, !busy else { return false }
        return lastWrite.map { now.timeIntervalSince($0) >= quietTime } ?? true
    }

    /// How often to try unmounting per check. Something that scans the volume
    /// without a pause nearly always has a folder open, so one try keeps
    /// failing; a quick burst lands between two folders (measured: within 0.3 s).
    static func unmountAttempts(footprint: UInt64?) -> Int {
        guard let footprint, footprint > memoryLimit else { return 0 }
        return footprint > urgentLimit ? 400 : 1
    }

    /// Memory (including compressed and swapped) of the agent that serves `url`.
    static func footprint(servingMount url: URL) -> UInt64? {
        let count = proc_listallpids(nil, 0)
        guard count > 0 else { return nil }
        var pids = [pid_t](repeating: 0, count: Int(count) + 32) // room for new processes
        let filled = proc_listallpids(&pids, Int32(pids.count * MemoryLayout<pid_t>.stride))
        let agent = pids.prefix(Int(max(filled, 0))).first {
            name(pid: $0) == "webdavfs_agent" && arguments(pid: $0).contains(url.absoluteString)
        }
        return agent.flatMap { footprint(pid: $0) }
    }

    static func footprint(pid: pid_t) -> UInt64? {
        var info = rusage_info_v4()
        let status = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) {
                proc_pid_rusage(pid, RUSAGE_INFO_V4, $0)
            }
        }
        return status == 0 ? info.ri_phys_footprint : nil
    }

    /// The process's argv (KERN_PROCARGS2: argc, executable path, padding, arguments).
    static func arguments(pid: pid_t) -> [String] {
        var mib = [CTL_KERN, KERN_PROCARGS2, pid]
        var size = 0
        guard sysctl(&mib, 3, nil, &size, nil, 0) == 0 else { return [] }
        var buffer = [UInt8](repeating: 0, count: size)
        guard sysctl(&mib, 3, &buffer, &size, nil, 0) == 0, size > MemoryLayout<Int32>.size else { return [] }
        let argc = buffer.withUnsafeBytes { $0.loadUnaligned(as: Int32.self) }
        let afterPath = buffer[MemoryLayout<Int32>.size..<size].drop { $0 != 0 }.drop { $0 == 0 }
        return afterPath.split(separator: 0, omittingEmptySubsequences: false)
            .prefix(Int(max(argc, 0)))
            .map { String(decoding: $0, as: UTF8.self) }
    }

    private static func name(pid: pid_t) -> String {
        var buffer = [CChar](repeating: 0, count: 64)
        return proc_name(pid, &buffer, UInt32(buffer.count)) > 0 ? String(cString: buffer) : ""
    }
}
