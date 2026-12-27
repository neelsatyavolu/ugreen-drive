import XCTest
@testable import UgreenDrive

final class BackupTests: XCTestCase {
    private let home = BackupController.Source(path: "/Users/me", folder: "", stateName: "backup-state.json")
    private let settings = BackupController.Settings(sources: [.init(path: "/Users/me", folder: "", stateName: "backup-state.json")],
                                                     shareID: "~me", shareName: "My folder", remotePath: "Backups/Mac")

    func testArgumentsForAHomeFolderBackup() {
        let args = BackupController.arguments(source: home, settings: settings, server: "https://drive.example.com",
                                              stateFile: "/tmp/state.json", verify: false, home: "/Users/me")
        XCTAssertEqual(Array(args.prefix(9)), ["--json", "--server", "https://drive.example.com", "--share", "~me",
                                               "backup", "/Users/me", "Backups/Mac", "--state"])
        XCTAssertTrue(args.contains("--progress"))
        XCTAssertEqual(args[args.firstIndex(of: "--delete-after")! + 1], "168h")
        XCTAssertTrue(args.contains("Library"))
        XCTAssertFalse(args.contains("--verify"))
    }

    func testShareRootAndVerify() {
        var atRoot = settings
        atRoot.remotePath = ""
        let docs = BackupController.Source(path: "/Users/me/Documents", folder: "", stateName: "s")
        let args = BackupController.arguments(source: docs, settings: atRoot, server: "https://drive.example.com",
                                              stateFile: "/tmp/s", verify: true, home: "/Users/me")
        XCTAssertEqual(args[args.firstIndex(of: "backup")! + 2], "/")
        XCTAssertTrue(args.contains("--verify"))
        XCTAssertFalse(args.contains("Library"), "only the home folder leaves out Library")
    }

    func testDestinationFromTheMountedVolume() {
        let volume = "/Volumes/Ugreen Drive"
        XCTAssertTrue(BackupController.destination(volume + "/My folder/Backups/Mac", volume: volume)! == ("My folder", "Backups/Mac"))
        XCTAssertTrue(BackupController.destination(volume + "/Media", volume: volume)! == ("Media", ""))
        XCTAssertNil(BackupController.destination(volume, volume: volume))
        XCTAssertNil(BackupController.destination("/Users/me", volume: volume))
        XCTAssertNil(BackupController.destination("/Volumes/Ugreen Drive 2/Media", volume: volume))
    }

    func testSourceCantBeTheDiskOrTheDrive() {
        XCTAssertNotNil(BackupController.sourceProblem("/", volume: nil))
        XCTAssertNotNil(BackupController.sourceProblem("/Volumes/Ugreen Drive/Media", volume: "/Volumes/Ugreen Drive"))
        XCTAssertNil(BackupController.sourceProblem("/Users/me", volume: "/Volumes/Ugreen Drive"))
    }

    func testHourlySchedule() {
        let now = Date()
        XCTAssertTrue(BackupController.isDue(lastAttempt: nil, now: now))
        XCTAssertFalse(BackupController.isDue(lastAttempt: now.addingTimeInterval(-1800), now: now))
        XCTAssertTrue(BackupController.isDue(lastAttempt: now.addingTimeInterval(-3600), now: now))
        XCTAssertTrue(BackupController.isDue(lastAttempt: now.addingTimeInterval(600), now: now), "clock moved back")
        // A chosen schedule.
        XCTAssertTrue(BackupController.isDue(lastAttempt: now.addingTimeInterval(-900), now: now, every: 900))
        XCTAssertFalse(BackupController.isDue(lastAttempt: now.addingTimeInterval(-3600 * 6), now: now, every: 86400))
        XCTAssertTrue(BackupController.isDue(lastAttempt: now.addingTimeInterval(-86400), now: now, every: 86400))
    }

    func testDailyBackupsCheckTheWholeDriveEveryThirdDay() {
        let start = Date(timeIntervalSince1970: 1_800_000_000)
        var lastVerify: Date?
        let full = (0..<7).filter { day in
            // The schedule is looked at every minute, so runs start a little late.
            let now = start.addingTimeInterval(Double(day) * 86_460)
            guard BackupController.isDue(lastAttempt: lastVerify, now: now, every: BackupController.verifyInterval) else { return false }
            lastVerify = now
            return true
        }
        XCTAssertEqual(full, [0, 3, 6])
    }

    func testReadsTheCLIResult() throws {
        let json = #"{"uploaded":3,"bytes":2048,"unchanged":10,"deleted":["a"],"pending_delete":2,"conflicts":[],"failed":[{"path":"x","error":"e"}]}"#
        let outcome = try XCTUnwrap(BackupController.outcome(stdout: Data(json.utf8), at: Date(timeIntervalSince1970: 0)))
        XCTAssertEqual(outcome.uploaded, 3)
        XCTAssertEqual(outcome.bytes, 2048)
        XCTAssertEqual(outcome.unchanged, 10)
        XCTAssertEqual(outcome.deleted, 1)
        XCTAssertEqual(outcome.pendingDelete, 2)
        XCTAssertEqual(outcome.failed, 1)
        XCTAssertNil(BackupController.outcome(stdout: Data("not json".utf8), at: Date()))
    }

    func testLineBufferJoinsSplitReads() {
        let buffer = LineBuffer()
        XCTAssertEqual(buffer.append(Data(#"{"event":"pha"#.utf8)), [])
        XCTAssertEqual(buffer.append(Data("se\"}\n{\"error\":\"boom\"}\n".utf8)), [#"{"event":"phase"}"#, #"{"error":"boom"}"#])
        XCTAssertEqual(buffer.tail, #"{"error":"boom"}"#)
    }
}

@MainActor
final class BackupSetupTests: XCTestCase {
    func testOnlyAFullFolderPairCounts() {
        let backup = BackupController()
        let me = BackupController.Source(path: "/Users/me", folder: "", stateName: "s")
        backup.preview(settings: .init(sources: [me], shareID: "", shareName: "", remotePath: ""), outcome: nil)
        XCTAssertFalse(backup.isConfigured, "no destination yet")
        backup.preview(settings: .init(sources: [], shareID: "~me", shareName: "me", remotePath: "B"), outcome: nil)
        XCTAssertFalse(backup.isConfigured, "no source yet")
        backup.preview(settings: .init(sources: [me], shareID: "~me", shareName: "me", remotePath: "B"), outcome: nil)
        XCTAssertTrue(backup.isConfigured)
    }

    func testReadsTheNoRecycleBinFlag() throws {
        let outcome = try XCTUnwrap(BackupController.outcome(stdout: Data(#"{"uploaded":0,"no_recycle_bin":true}"#.utf8), at: Date()))
        XCTAssertTrue(outcome.noRecycleBin)
    }
}

final class BackupOutcomeTests: XCTestCase {
    func testConflictsAndUnreadableFoldersMeanPartlyBackedUp() throws {
        let conflicts = try XCTUnwrap(BackupController.outcome(stdout: Data(#"{"conflicts":["a"],"failed":[]}"#.utf8), at: Date()))
        XCTAssertTrue(conflicts.incomplete)
        let unread = try XCTUnwrap(BackupController.outcome(
            stdout: Data(#"{"unreadable":["Documents","Desktop"],"unreadable_count":2}"#.utf8), at: Date()))
        XCTAssertTrue(unread.incomplete)
        XCTAssertEqual(unread.unreadableSample, ["Documents", "Desktop"])
        XCTAssertFalse(try XCTUnwrap(BackupController.outcome(stdout: Data(#"{"uploaded":1}"#.utf8), at: Date())).incomplete)
    }

    func testFilesDeletedMidRunDontMakeItPartial() throws {
        let gone = try XCTUnwrap(BackupController.outcome(stdout: Data(#"{"uploaded":1,"vanished":4,"failed":[]}"#.utf8), at: Date()))
        XCTAssertEqual(gone.vanished, 4)
        XCTAssertFalse(gone.incomplete)
    }

    func testKeepsTheFirstFailuresReasonAndReadsOlderResults() throws {
        let json = #"{"failed":[{"path":"Mac/a.txt","error":"No space"},{"path":"Mac/b.txt","error":"Timed out"}]}"#
        let outcome = try XCTUnwrap(BackupController.outcome(stdout: Data(json.utf8), at: Date()))
        XCTAssertEqual(outcome.firstFailure, "a.txt: No space")
        // Saved by a version without the new fields.
        let saved = #"{"uploaded":1,"noRecycleBin":false,"unchanged":2,"finishedAt":0,"conflicts":0,"failed":3,"deleted":0,"unreadable":0,"pendingDelete":0,"unreadableSample":[],"bytes":5}"#
        XCTAssertEqual(try JSONDecoder().decode(BackupController.Outcome.self, from: Data(saved.utf8)).failed, 3)
    }

    func testFailureLogListsEveryFileAndStartsOverEachRun() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            .appendingPathComponent("backup-failures.log")
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
        let first = Data(#"{"failed":[{"path":"Mac/a.txt","error":"No space"}]}"#.utf8)
        let second = Data(#"{"failed":[{"path":"Mac/b.txt","error":"Timed out"}]}"#.utf8)
        BackupFailureLog.append(stdout: first, to: url)
        BackupFailureLog.append(stdout: second, to: url)
        XCTAssertEqual(try String(contentsOf: url, encoding: .utf8), "Mac/a.txt: No space\nMac/b.txt: Timed out\n")
        BackupFailureLog.clear(url)
        BackupFailureLog.append(stdout: Data(#"{"failed":[]}"#.utf8), to: url)
        XCTAssertFalse(FileManager.default.fileExists(atPath: url.path))
    }

    func testANewFolderPairStartsOver() {
        let a = BackupController.Settings(sources: [.init(path: "/Users/me", folder: "", stateName: "s")],
                                          shareID: "~me", shareName: "me", remotePath: "B")
        var toggled = a
        toggled.automatic = false
        XCTAssertFalse(BackupController.pairChanged(a, toggled))
        var moved = a
        moved.remotePath = "C"
        XCTAssertTrue(BackupController.pairChanged(a, moved))
        XCTAssertTrue(BackupController.pairChanged(nil, a))
        var more = a
        more.sources.append(.init(path: "/Users/other", folder: "other", stateName: "t"))
        XCTAssertFalse(BackupController.pairChanged(a, more), "adding a folder keeps the others' backups")
        XCTAssertTrue(BackupController.sourcesAdded(a, more))
        XCTAssertFalse(BackupController.sourcesAdded(more, a))
    }

    func testFoldersCanChangeWhileABackupRuns() {
        func src(_ p: String) -> BackupController.Source { .init(path: p, folder: "", stateName: p) }
        let a = src("/Users/me/A"), b = src("/Users/me/B"), c = src("/Users/me/C"), d = src("/Users/me/D")
        let before = BackupController.Settings(sources: [a, b, c], shareID: "s", shareName: "Main", remotePath: "Backups")
        // A is backing up, B and C wait.
        XCTAssertEqual(BackupController.queue([b, c], removing: b.path).map(\.path), [c.path])
        XCTAssertEqual(BackupController.queue([b, c], removing: a.path).map(\.path), [b.path, c.path])
        var after = before
        after.sources.append(d)
        XCTAssertEqual(BackupController.queue([b, c], current: a, adding: after.sources, before: before).map(\.path),
                       [b.path, c.path, d.path], "an added folder joins the end of the run, once")
    }
}
