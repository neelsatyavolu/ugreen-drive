import AppKit

/// The app is named after its Drive in Finder, Spotlight and Launchpad
/// ("Neel Drive.app"). The signed bundle stays the same: only the folder name
/// changes, which the code signature doesn't cover.
enum AppName {
    static let fallback = "Ugreen Drive.app"
    private static let reregisterKey = "reregisterLoginItemAfterRename"

    /// "Neel Drive" → "Neel Drive.app"; unknown or unusable names keep the default.
    nonisolated static func fileName(for driveName: String?) -> String {
        let cleaned = (driveName ?? "")
            .replacingOccurrences(of: "/", with: "-")
            .replacingOccurrences(of: ":", with: "-")
            .trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: ".")))
        guard !cleaned.isEmpty, cleaned != DriveController.defaultName, cleaned.count <= 60 else { return fallback }
        return cleaned + ".app"
    }

    /// Where the installed app should be, or nil when it already is (or can't move).
    nonisolated static func renamed(bundle: URL, driveName: String?, home: URL, exists: (URL) -> Bool) -> URL? {
        guard bundle.pathExtension == "app", MoveToApplications.isInstalled(bundle, home: home) else { return nil }
        let wanted = bundle.deletingLastPathComponent().appendingPathComponent(fileName(for: driveName))
        guard wanted.lastPathComponent != bundle.lastPathComponent, !exists(wanted) else { return nil }
        return wanted
    }

    /// At launch, before anything mounts: renames the app after its Drive and
    /// relaunches from there (returns normally when nothing changes).
    @MainActor
    static func renameIfNeeded() {
        let bundle = Bundle.main.bundleURL
        let home = FileManager.default.homeDirectoryForCurrentUser
        let defaults = UserDefaults.standard
        if defaults.bool(forKey: reregisterKey) {
            // The login item pointed at the old name: point it at this copy.
            defaults.removeObject(forKey: reregisterKey)
            try? LoginItem.set(false)
            try? LoginItem.set(true)
        }
        relinkCommandLineTool(bundle: bundle, home: home)
        guard let wanted = renamed(bundle: bundle, driveName: defaults.string(forKey: "driveName"), home: home,
                                   exists: { FileManager.default.fileExists(atPath: $0.path) }) else { return }
        let login = LoginItem.isEnabled
        do {
            try FileManager.default.moveItem(at: bundle, to: wanted)
        } catch {
            return // keep the old name; nothing else depends on it
        }
        if login { defaults.set(true, forKey: reregisterKey) }
        relinkCommandLineTool(bundle: wanted, home: home)
        Updater.relaunch(wanted, showWindow: !CommandLine.arguments.contains("--background"))
        exit(0) // nothing is running yet: no controller, no mount
    }

    /// ~/.local/bin/ugd links into the app (install.sh): keep it pointing at
    /// this copy when the app's name changed. A real file there is left alone.
    nonisolated static func relinkCommandLineTool(bundle: URL, home: URL) {
        let link = home.appendingPathComponent(".local/bin/ugd")
        let fm = FileManager.default
        guard let target = try? fm.destinationOfSymbolicLink(atPath: link.path),
              target.hasSuffix(".app/Contents/MacOS/ugd") else { return }
        let ours = bundle.appendingPathComponent("Contents/MacOS/ugd").path
        guard target != ours, !fm.fileExists(atPath: target), fm.fileExists(atPath: ours) else { return }
        try? fm.removeItem(at: link)
        try? fm.createSymbolicLink(atPath: link.path, withDestinationPath: ours)
    }
}
