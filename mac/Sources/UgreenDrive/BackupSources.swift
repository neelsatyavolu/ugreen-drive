import Foundation

/// The Mac folders a backup copies, all into one Drive folder: each gets its
/// own subfolder there, named after it. A backup set up before there could be
/// several folders keeps copying straight into the Drive folder (folder ""),
/// so nothing moves or uploads again.
extension BackupController {
    struct Source: Codable, Equatable, Identifiable {
        var path: String       // absolute local folder
        var folder: String     // subfolder inside the Drive folder; "" = the Drive folder itself
        var stateName: String  // what this folder's CLI remembers, in Application Support

        var id: String { path }
    }

    nonisolated static let legacyStateName = "backup-state.json"

    /// Where one folder goes inside the share.
    nonisolated static func remote(for source: Source, in settings: Settings) -> String {
        let base = settings.remotePath
        if source.folder.isEmpty { return base.isEmpty ? "/" : base }
        return base.isEmpty ? source.folder : base + "/" + source.folder
    }

    /// Why a folder can't join the list, or nil.
    nonisolated static func addProblem(_ path: String, to sources: [Source]) -> String? {
        let inside = { (child: String, parent: String) in child == parent || child.hasPrefix(parent == "/" ? "/" : parent + "/") }
        for other in sources {
            if other.path == path { return "That folder is already backed up." }
            if inside(path, other.path) {
                return "That folder is inside \(display(other.path)), which is already backed up."
            }
            if inside(other.path, path) {
                return "\(display(other.path)) is already backed up and is inside that folder. Remove it first, then add this one."
            }
        }
        return nil
    }

    /// A subfolder name for a new folder that no other folder in the list uses.
    /// Two folders with the same name get their parent folder's name added:
    /// "Photos (Desktop)". `taken` also holds names the backup can't use
    /// (what a folder copied straight into the Drive folder puts there).
    nonisolated static func folderName(for path: String, home: String, existing: [Source], taken: Set<String> = []) -> String {
        let url = URL(fileURLWithPath: path)
        let base = path == home ? (NSUserName().isEmpty ? url.lastPathComponent : NSUserName()) : url.lastPathComponent
        let lower = Set(taken.map { $0.lowercased() } + existing.map { $0.folder.lowercased() })
        if !lower.contains(base.lowercased()) { return base }
        let parent = url.deletingLastPathComponent().lastPathComponent
        let withParent = parent.isEmpty || parent == "/" ? base : "\(base) (\(parent))"
        if !lower.contains(withParent.lowercased()) { return withParent }
        var n = 2
        while lower.contains("\(withParent) \(n)".lowercased()) { n += 1 }
        return "\(withParent) \(n)"
    }

    /// The folders copied straight into the Drive folder put their own top-level
    /// names there; a new subfolder must not land on one of them.
    nonisolated static func namesInUse(by sources: [Source], listing: (String) -> [String]) -> Set<String> {
        var names = Set<String>()
        for source in sources where source.folder.isEmpty {
            listing(source.path).forEach { names.insert($0.lowercased()) }
        }
        return names
    }

    nonisolated static func display(_ path: String) -> String {
        let short = (path as NSString).abbreviatingWithTildeInPath
        return short == "~" ? "~ (your whole home folder)" : short
    }

    nonisolated static func stateFile(named name: String) -> URL {
        stateFile.deletingLastPathComponent().appendingPathComponent(name)
    }
}

extension BackupController.Settings {
    private enum CodingKeys: String, CodingKey { case sources, source, shareID, shareName, remotePath, automatic, everyMinutes }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        shareID = try c.decodeIfPresent(String.self, forKey: .shareID) ?? ""
        shareName = try c.decodeIfPresent(String.self, forKey: .shareName) ?? ""
        remotePath = try c.decodeIfPresent(String.self, forKey: .remotePath) ?? ""
        automatic = try c.decodeIfPresent(Bool.self, forKey: .automatic) ?? true
        everyMinutes = max(5, try c.decodeIfPresent(Int.self, forKey: .everyMinutes) ?? 60)
        if let list = try c.decodeIfPresent([BackupController.Source].self, forKey: .sources) {
            sources = list
        } else if let single = try c.decodeIfPresent(String.self, forKey: .source), !single.isEmpty {
            // Set up with one folder: it keeps going straight into the Drive folder,
            // with the state it already has, so nothing uploads again.
            sources = [.init(path: single, folder: "", stateName: BackupController.legacyStateName)]
        } else {
            sources = []
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(sources, forKey: .sources)
        try c.encode(shareID, forKey: .shareID)
        try c.encode(shareName, forKey: .shareName)
        try c.encode(remotePath, forKey: .remotePath)
        try c.encode(automatic, forKey: .automatic)
        try c.encode(everyMinutes, forKey: .everyMinutes)
    }
}
