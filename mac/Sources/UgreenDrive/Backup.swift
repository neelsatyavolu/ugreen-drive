import AppKit
import Combine

/// Mac backup: copies folders on this Mac into one Drive folder on a schedule (hourly unless changed) with `ugd backup`. The
/// CLI remembers what it sent, so a run where little changed only walks the
/// local folder. Files deleted here are moved to the share's Recycle bin once
/// they've stayed deleted for a week.
@MainActor
final class BackupController: ObservableObject {
    struct Settings: Codable, Equatable {
        var sources: [Source]  // see BackupSources.swift
        var shareID: String    // --share
        var shareName: String  // folder name at the volume root, for display
        var remotePath: String // inside the share; "" = share root
        var automatic = true
        var everyMinutes = 60  // how often, when automatic
    }

    /// The schedules the window offers.
    nonisolated static let frequencies: [(minutes: Int, label: String)] = [
        (15, "Every 15 minutes"), (60, "Every hour"), (360, "Every 6 hours"), (1440, "Once a day"),
    ]

    enum Phase: String { case scanning, checking, folders, uploading, deleting }

    struct Progress: Equatable {
        var filesDone = 0, filesTotal = 0
        var bytesDone: Int64 = 0, bytesTotal: Int64 = 0
        var current = ""

        var fraction: Double {
            if bytesTotal > 0 { return min(1, Double(bytesDone) / Double(bytesTotal)) }
            return filesTotal > 0 ? min(1, Double(filesDone) / Double(filesTotal)) : 0 // creating folders
        }
    }

    struct Outcome: Codable, Equatable {
        var finishedAt: Date
        var uploaded = 0
        var bytes: Int64 = 0
        var unchanged = 0
        var deleted = 0
        var pendingDelete = 0
        var failed = 0
        var conflicts = 0
        var noRecycleBin = false
        var unreadable = 0
        var unreadableSample: [String] = []
        var error: String?
        /// Deleted on this Mac while the backup ran. (Optional, like firstFailure: results saved by older versions lack them.)
        var vanished: Int?
        /// "name: reason" of the first failed file; BackupFailureLog has them all.
        var firstFailure: String?

        /// Something wasn't backed up (the run itself may have finished).
        var incomplete: Bool { failed > 0 || conflicts > 0 || unreadable > 0 }
    }

    nonisolated static let interval: TimeInterval = 60 * 60
    /// A full check against the Drive (catches files removed there) every three
    /// days, counted from the start of a run like the schedule: from its end, a
    /// daily backup would only get to it on the fourth day.
    nonisolated static let verifyInterval: TimeInterval = 3 * 24 * 60 * 60
    nonisolated static let deleteAfter = "168h"

    @Published private(set) var settings: Settings?
    @Published private(set) var lastOutcome: Outcome?
    @Published private(set) var isRunning = false
    @Published private(set) var phase: Phase?
    @Published private(set) var progress = Progress()
    /// Each folder's own last result, by its path.
    @Published private(set) var sourceOutcomes: [String: Outcome] = [:]
    /// The folder being backed up now, while a run goes through the list.
    @Published private(set) var current: Source?
    /// The in-app Drive folder picker is open.
    @Published var choosingDestination = false

    private weak var drive: DriveController?
    private var timer: Timer?
    private var process: Process?
    private var cancelled = false
    private var forward: AnyCancellable?
    private var queue: [Source] = []
    private var runResults: [Outcome] = []
    /// The folder picker that's open, if any. It runs non-modally: a picker
    /// opened on the Drive volume can take a while (the volume is still being
    /// mounted, a slow network), and the app must keep responding meanwhile.
    private var picker: NSOpenPanel?
    /// The running pass is being thrown away (To changed mid-run): its results
    /// describe the old folder, and a fresh run starts when it has stopped.
    private var discardRun = false
    private var runVerify = false
    /// Keeps the Mac from idle sleeping while a backup runs.
    private var awake: NSObjectProtocol?
    private var runAllOK = true
    private let defaults = UserDefaults.standard
    private var lastAttempt: Date? {
        get { defaults.object(forKey: "backupLastAttempt") as? Date }
        set { defaults.set(newValue, forKey: "backupLastAttempt") }
    }
    private var lastVerify: Date? {
        get { defaults.object(forKey: "backupLastVerify") as? Date }
        set { defaults.set(newValue, forKey: "backupLastVerify") }
    }

    init() {
        settings = Self.load(Settings.self, key: "backupSettings")
        lastOutcome = Self.load(Outcome.self, key: "backupLastOutcome")
        sourceOutcomes = Self.load([String: Outcome].self, key: "backupSourceOutcomes") ?? [:]
        // Set up with one folder in an earlier version: its last result is that folder's.
        if sourceOutcomes.isEmpty, let only = settings?.sources.first, settings?.sources.count == 1, let lastOutcome {
            sourceOutcomes[only.path] = lastOutcome
        }
    }

    func start(drive: DriveController) {
        self.drive = drive
        // The menu-bar icon and sections observe the drive controller.
        forward = objectWillChange.sink { [weak drive] _ in drive?.objectWillChange.send() }
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.runIfDue() }
        }
    }

    // MARK: Running

    /// On its schedule (checked every minute, so it also catches up after sleep).
    func runIfDue(now: Date = Date()) {
        guard isConfigured, let settings, settings.automatic, available, drive?.status.online != false else { return }
        if Self.isDue(lastAttempt: lastAttempt, now: now, every: TimeInterval(settings.everyMinutes) * 60) { runNow() }
    }

    nonisolated static func isDue(lastAttempt: Date?, now: Date, every: TimeInterval = interval) -> Bool {
        guard let lastAttempt else { return true }
        return now.timeIntervalSince(lastAttempt) >= every || now < lastAttempt
    }

    var available: Bool { drive?.backupAvailable == true }

    func runNow() {
        // Both sides must be chosen: never a half-set-up backup.
        guard !isRunning, isConfigured, let settings, available else { return }
        let now = Date()
        lastAttempt = now
        runVerify = Self.isDue(lastAttempt: lastVerify, now: now, every: Self.verifyInterval)
        queue = settings.sources
        runResults = []
        runAllOK = true
        isRunning = true
        BackupFailureLog.clear()
        awake = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled], reason: "Backing up to the Drive")
        runNext()
    }

    /// One folder at a time, so they don't compete for the connection. One
    /// that fails doesn't stop the rest.
    private func runNext() {
        guard !cancelled, let settings, !queue.isEmpty else { finishRun(); return }
        let source = queue.removeFirst()
        current = source
        phase = .scanning
        progress = Progress()
        guard let drive, let binary = Bundle.main.url(forAuxiliaryExecutable: "ugd") else {
            recordSource(source, Outcome(finishedAt: Date(), error: "Couldn't find the ugd helper in the app."), ok: false)
            runNext()
            return
        }
        let process = Process()
        process.executableURL = binary
        process.arguments = Self.arguments(source: source, settings: settings, server: drive.serverURL,
                                           stateFile: Self.stateFile(named: source.stateName).path,
                                           verify: runVerify, home: FileManager.default.homeDirectoryForCurrentUser.path)
        let output = Pipe(), errors = Pipe()
        process.standardOutput = output
        process.standardError = errors
        process.standardInput = FileHandle.nullDevice
        let lines = LineBuffer()
        // Read stdout as it comes: a big result must not fill the pipe and stall the CLI.
        let result = DataBox()
        output.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; result.close(); return }
            result.append(data)
        }
        errors.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            let complete = lines.append(data)
            Task { @MainActor in complete.forEach { self?.event($0) } }
        }
        process.terminationHandler = { [weak self] proc in
            let status = proc.terminationStatus
            Task { @MainActor in
                // Let the last reads arrive (they come on the pipes' own queue).
                for _ in 0..<50 where !result.isClosed {
                    try? await Task.sleep(nanoseconds: 50_000_000)
                }
                try? await Task.sleep(nanoseconds: 100_000_000) // stderr's last lines
                self?.finished(source: source, status: status, stdout: result.data, stderrTail: lines.tail)
            }
        }
        do {
            try process.run()
            self.process = process
        } catch {
            recordSource(source, Outcome(finishedAt: Date(), error: "Couldn't start the backup: \(error.localizedDescription)"), ok: false)
            runNext()
        }
    }

    func cancel() {
        guard isRunning else { return }
        cancelled = true
        queue = []
        if let process, process.isRunning { process.interrupt() }
    }

    private func event(_ line: String) {
        guard let obj = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else { return }
        switch obj["event"] as? String {
        case "phase":
            phase = (obj["phase"] as? String).flatMap(Phase.init(rawValue:))
        case "progress":
            progress = Progress(
                filesDone: obj["files_done"] as? Int ?? 0, filesTotal: obj["files_total"] as? Int ?? 0,
                bytesDone: (obj["bytes_done"] as? NSNumber)?.int64Value ?? 0,
                bytesTotal: (obj["bytes_total"] as? NSNumber)?.int64Value ?? 0,
                current: obj["current"] as? String ?? "")
        default:
            break
        }
    }

    private func finished(source: Source, status: Int32, stdout: Data, stderrTail: String) {
        process = nil
        if discardRun || !(settings?.sources.contains { $0.path == source.path } ?? false) {
            // Removed while it ran (or To changed): nothing to report. The CLI
            // has let go of its state file now, so a removed folder's can go.
            if !discardRun { try? FileManager.default.removeItem(at: Self.stateFile(named: source.stateName)) }
            runNext()
            return
        }
        // A result on stdout covers partial runs too (some files failed).
        var outcome = Self.outcome(stdout: stdout, at: Date())
            ?? Outcome(finishedAt: Date(), error: CLIError.from(status: status, stderr: Data(stderrTail.utf8)).localizedDescription)
        if cancelled { outcome.error = "Stopped before it finished. The next backup picks up from here." }
        BackupFailureLog.append(stdout: stdout)
        recordSource(source, outcome, ok: status == 0)
        if status == CLIError.exitAuth {
            // Signed out: the other folders would fail the same way.
            queue = []
            Task { await drive?.refreshAccount() }
        }
        runNext()
    }

    private func recordSource(_ source: Source, _ outcome: Outcome, ok: Bool) {
        if !ok { runAllOK = false }
        runResults.append(outcome)
        sourceOutcomes[source.path] = outcome
        Self.save(sourceOutcomes, key: "backupSourceOutcomes")
    }

    private func finishRun() {
        let stopped = cancelled
        let restart = discardRun
        cancelled = false
        discardRun = false
        queue = []
        isRunning = false
        if let awake { ProcessInfo.processInfo.endActivity(awake) }
        awake = nil
        phase = nil
        current = nil
        if restart {
            // To changed mid-run: start over with the new folder.
            lastAttempt = nil
            runIfDue()
            return
        }
        if runAllOK && !stopped && runVerify { lastVerify = lastAttempt }
        if let combined = Self.combined(runResults, at: Date()) { record(combined) }
        if drive?.isTransferring == false { drive?.updater.transfersIdle() }
    }

    private func record(_ outcome: Outcome) {
        lastOutcome = outcome
        Self.save(outcome, key: "backupLastOutcome")
    }

    // MARK: Settings

    /// Shows panel without blocking the app; done runs if the user picks.
    private func present(_ panel: NSOpenPanel, done: @escaping @MainActor (NSOpenPanel) -> Void) {
        if let open = picker {
            open.makeKeyAndOrderFront(nil) // one picker at a time
            return
        }
        picker = panel
        NSApp.activate(ignoringOtherApps: true)
        panel.begin { [weak self] response in
            MainActor.assumeIsolated {
                self?.picker = nil
                if response == .OK { done(panel) }
            }
        }
    }

    /// Pick Mac folders to back up (several at once is fine).
    func addSources() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = true
        panel.prompt = "Back Up"
        panel.message = "Choose folders to back up (⌘-click to pick several). Each one gets its own folder on the Drive."
        panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser
        present(panel) { [weak self] panel in self?.addSources(panel.urls) }
    }

    private func addSources(_ urls: [URL]) {
        var problems: [String] = []
        let home = FileManager.default.homeDirectoryForCurrentUser.standardizedFileURL.path
        update { settings in
            for url in urls {
                let path = url.standardizedFileURL.path
                if let problem = Self.sourceProblem(path, volume: drive?.connectedVolume?.path)
                    ?? Self.addProblem(path, to: settings.sources) {
                    problems.append(problem)
                    continue
                }
                let taken = Self.namesInUse(by: settings.sources) { dir in
                    (try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? []
                }
                let folder = Self.folderName(for: path, home: home, existing: settings.sources, taken: taken)
                settings.sources.append(Source(path: path, folder: folder, stateName: "backup-state-\(UUID().uuidString).json"))
            }
        }
        if let first = problems.first { drive?.showMessage(first) }
    }

    /// Stop backing up a folder. What it already put on the Drive stays there.
    /// Works mid-run too: a waiting folder leaves the queue, and the one
    /// backing up now stops and the run goes on with the next.
    func removeSource(_ source: Source) {
        update { $0.sources.removeAll { $0.path == source.path } }
        sourceOutcomes[source.path] = nil
        Self.save(sourceOutcomes, key: "backupSourceOutcomes")
        queue = Self.queue(queue, removing: source.path)
        if isRunning, current?.path == source.path {
            // Its state file goes once the CLI has stopped (finished(source:)).
            if let process, process.isRunning { process.interrupt() }
        } else {
            try? FileManager.default.removeItem(at: Self.stateFile(named: source.stateName))
        }
    }

    nonisolated static func queue(_ queue: [Source], removing path: String) -> [Source] {
        queue.filter { $0.path != path }
    }

    /// Folders added mid-run join the end of the running pass.
    nonisolated static func queue(_ queue: [Source], current: Source?, adding added: [Source], before: Settings?) -> [Source] {
        let known = Set((before?.sources ?? []).map(\.path))
        return queue + added.filter { !known.contains($0.path) && $0.path != current?.path }
    }

    /// Pick where on the Drive it goes: DriveFolderPicker, inside the app.
    func chooseDestination() {
        choosingDestination = true
    }

    func setDestination(share: DriveStatus.Share, path: String) {
        guard share.canWrite else {
            drive?.showMessage("\(share.name) is read-only for you. Choose a share you can save to.")
            return
        }
        update {
            $0.shareID = share.id
            $0.shareName = share.name
            $0.remotePath = path
        }
    }

    func setAutomatic(_ on: Bool) {
        update { $0.automatic = on }
    }

    /// minutes nil = only when asked (Back up now).
    func setFrequency(minutes: Int?) {
        update {
            $0.automatic = minutes != nil
            if let minutes { $0.everyMinutes = minutes }
        }
    }

    nonisolated static func frequencyLabel(_ settings: Settings?) -> String {
        guard let settings, settings.automatic else { return "Only when I click Back up now" }
        return frequencies.first { $0.minutes == settings.everyMinutes }?.label ?? "Every \(settings.everyMinutes) minutes"
    }

    /// Changes the settings; a new folder pair starts a fresh backup state.
    private func update(_ change: (inout Settings) -> Void) {
        let before = settings
        var next = before ?? Settings(sources: [], shareID: "", shareName: "", remotePath: "")
        change(&next)
        settings = next
        Self.save(next, key: "backupSettings")
        if isRunning {
            if Self.pairChanged(before, next) {
                // A new Drive folder: stop this pass; finishRun starts over.
                discardRun = true
                queue = []
                if let process, process.isRunning { process.interrupt() }
            } else {
                queue = Self.queue(queue, current: current, adding: next.sources, before: before)
            }
        }
        if Self.pairChanged(before, next) {
            // A new Drive folder: the old results don't describe it, and it runs right away.
            lastOutcome = nil
            defaults.removeObject(forKey: "backupLastOutcome")
            sourceOutcomes = [:]
            defaults.removeObject(forKey: "backupSourceOutcomes")
            lastAttempt = nil
            lastVerify = nil
            runIfDue()
        } else if Self.sourcesAdded(before, next), !isRunning {
            // A new folder backs up right away; the others only check for changes.
            // (Mid-run it joined the running pass above.)
            lastAttempt = nil
            runIfDue()
        }
    }

    nonisolated static func pairChanged(_ a: Settings?, _ b: Settings) -> Bool {
        a?.shareID != b.shareID || a?.remotePath != b.remotePath
    }

    nonisolated static func sourcesAdded(_ a: Settings?, _ b: Settings) -> Bool {
        let before = Set((a?.sources ?? []).map(\.path))
        return b.sources.contains { !before.contains($0.path) }
    }

    var isConfigured: Bool {
        guard let settings else { return false }
        return !settings.sources.isEmpty && !settings.shareID.isEmpty
            && settings.sources.allSatisfy { $0.path.hasPrefix("/") && $0.path != "/" }
    }

    var diagnostics: String {
        guard let settings, isConfigured else { return "not set up" }
        let last = lastOutcome.map { o in
            "last \(Formatting.time(o.finishedAt)): \(o.uploaded) uploaded, \(o.failed) failed" + (o.error.map { " — \($0)" } ?? "")
        } ?? "never run"
        return "\(settings.sources.count) folder(s), \(settings.automatic ? "every \(settings.everyMinutes) min" : "manual"), \(last)"
    }

    #if DEBUG
    /// PreviewRenderer: show the section with this state.
    private(set) var previewShown: Bool?

    func preview(settings: Settings?, outcome: Outcome?, running: Phase? = nil, progress: Progress = Progress(),
                 sourceOutcomes: [String: Outcome] = [:]) {
        previewShown = true
        self.settings = settings
        lastOutcome = outcome
        isRunning = running != nil
        phase = running
        current = running == nil ? nil : settings?.sources.last
        self.progress = progress
        self.sourceOutcomes = sourceOutcomes
    }
    #endif

    // MARK: Pure helpers (tested)

    nonisolated static var stateFile: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Ugreen Drive/backup-state.json")
    }

    nonisolated static func arguments(source: Source, settings: Settings, server: String, stateFile: String,
                                      verify: Bool, home: String) -> [String] {
        var args = ["--json", "--server", server, "--share", settings.shareID,
                    "backup", source.path, remote(for: source, in: settings),
                    "--state", stateFile, "--delete-after", deleteAfter, "--progress"]
        for rel in excludes(source: source.path, home: home) { args += ["--exclude", rel] }
        if verify { args.append("--verify") }
        return args
    }

    /// Backing up the home folder leaves out app data, caches and the Trash
    /// (big, constantly changing, and not something to restore by hand).
    nonisolated static func excludes(source: String, home: String) -> [String] {
        let clean = { (p: String) in p.hasSuffix("/") ? String(p.dropLast()) : p }
        return clean(source) == clean(home) ? ["Library", ".Trash", ".cache", ".npm", ".Spotlight-V100"] : [".Trash"]
    }

    /// Why a folder can't be the backup source, or nil.
    nonisolated static func sourceProblem(_ path: String, volume: String?) -> String? {
        if path == "/" { return "Choose your home folder or a folder in it, not the whole disk." }
        if path.hasPrefix("/Volumes/"), let volume, path == volume || path.hasPrefix(volume + "/") {
            return "That folder is already on the Drive."
        }
        return nil
    }

    /// A folder in the mounted volume → (share folder name, path inside the share).
    nonisolated static func destination(_ path: String, volume: String) -> (String, String)? {
        guard path.hasPrefix(volume + "/") else { return nil }
        let parts = path.dropFirst(volume.count + 1).split(separator: "/").map(String.init)
        guard let share = parts.first else { return nil }
        return (share, parts.dropFirst().joined(separator: "/"))
    }

    nonisolated static func outcome(stdout: Data, at date: Date) -> Outcome? {
        guard let obj = try? JSONSerialization.jsonObject(with: stdout) as? [String: Any] else { return nil }
        let list = { (key: String) in (obj[key] as? [Any])?.count ?? 0 }
        let firstFailure = BackupFailureLog.failures(stdout).first.map { "\(($0.path as NSString).lastPathComponent): \($0.error)" }
        return Outcome(finishedAt: date, uploaded: obj["uploaded"] as? Int ?? 0,
                       bytes: (obj["bytes"] as? NSNumber)?.int64Value ?? 0,
                       unchanged: obj["unchanged"] as? Int ?? 0, deleted: list("deleted"),
                       pendingDelete: obj["pending_delete"] as? Int ?? 0,
                       failed: list("failed"), conflicts: list("conflicts"),
                       noRecycleBin: obj["no_recycle_bin"] as? Bool ?? false,
                       unreadable: obj["unreadable_count"] as? Int ?? 0,
                       unreadableSample: Array(((obj["unreadable"] as? [String]) ?? []).prefix(3)),
                       vanished: obj["vanished"] as? Int, firstFailure: firstFailure)
    }

    /// One result for the whole run: the counts added up, and any folder's error.
    nonisolated static func combined(_ results: [Outcome], at date: Date) -> Outcome? {
        guard !results.isEmpty else { return nil }
        var all = Outcome(finishedAt: date)
        for r in results {
            all.uploaded += r.uploaded; all.bytes += r.bytes; all.unchanged += r.unchanged
            all.deleted += r.deleted; all.pendingDelete += r.pendingDelete; all.failed += r.failed
            all.conflicts += r.conflicts; all.unreadable += r.unreadable
            all.vanished = (all.vanished ?? 0) + (r.vanished ?? 0)
            all.firstFailure = all.firstFailure ?? r.firstFailure
            all.noRecycleBin = all.noRecycleBin || r.noRecycleBin
            all.unreadableSample = Array((all.unreadableSample + r.unreadableSample).prefix(3))
        }
        let errors = results.compactMap(\.error)
        if errors.count == results.count {
            all.error = errors.first
        } else if !errors.isEmpty {
            // Some folders backed up: say how many didn't, not just the first error.
            all.error = errors.count == 1 ? "1 folder didn't back up: \(errors[0])"
                                          : "\(errors.count) folders didn't back up. The first: \(errors[0])"
        }
        return all
    }

    private static func load<T: Decodable>(_ type: T.Type, key: String) -> T? {
        UserDefaults.standard.data(forKey: key).flatMap { try? JSONDecoder().decode(type, from: $0) }
    }

    private static func save<T: Encodable>(_ value: T, key: String) {
        if let data = try? JSONEncoder().encode(value) { UserDefaults.standard.set(data, forKey: key) }
    }
}

/// Bytes collected from a pipe handler (thread-safe).
final class DataBox: @unchecked Sendable {
    private let lock = NSLock()
    private var stored = Data()
    private var closed = false

    func append(_ data: Data) {
        lock.lock()
        stored.append(data)
        lock.unlock()
    }

    func close() {
        lock.lock()
        closed = true
        lock.unlock()
    }

    var isClosed: Bool {
        lock.lock()
        defer { lock.unlock() }
        return closed
    }

    var data: Data {
        lock.lock()
        defer { lock.unlock() }
        return stored
    }
}

/// Splits a byte stream into lines across reads (thread-safe; used from the
/// pipe's handler queue). Keeps the last few lines for error messages.
final class LineBuffer: @unchecked Sendable {
    private let lock = NSLock()
    private var pending = Data()
    private var recent: [String] = []

    func append(_ data: Data) -> [String] {
        lock.lock()
        defer { lock.unlock() }
        pending.append(data)
        var lines: [String] = []
        while let newline = pending.firstIndex(of: 0x0A) {
            let line = String(decoding: pending[pending.startIndex..<newline], as: UTF8.self)
            pending.removeSubrange(pending.startIndex...newline)
            if !line.isEmpty { lines.append(line) }
        }
        recent = Array((recent + lines.filter { !$0.contains("\"event\"") }).suffix(5))
        return lines
    }

    var tail: String {
        lock.lock()
        defer { lock.unlock() }
        return recent.joined(separator: "\n")
    }
}

extension DriveController {
    /// Mac backup shows once someone is signed in.
    var backupAvailable: Bool {
        #if DEBUG
        if let shown = backup.previewShown { return shown }
        #endif
        if case .signedIn = account { return true }
        return false
    }
}
