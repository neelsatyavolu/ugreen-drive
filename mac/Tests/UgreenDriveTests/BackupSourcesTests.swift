import XCTest
@testable import UgreenDrive

final class BackupSourcesTests: XCTestCase {
    typealias Source = BackupController.Source

    func testAOneFolderSetupKeepsItsPlaceAndState() throws {
        // What an earlier version saved: nothing moves or uploads again.
        let old = #"{"source":"/Users/me","shareID":"~me","shareName":"me","remotePath":"Backups/Mac","automatic":false}"#
        let settings = try JSONDecoder().decode(BackupController.Settings.self, from: Data(old.utf8))
        XCTAssertEqual(settings.sources, [Source(path: "/Users/me", folder: "", stateName: "backup-state.json")])
        XCTAssertFalse(settings.automatic)
        XCTAssertEqual(settings.everyMinutes, 60, "saved before the schedule could change: hourly")
        XCTAssertEqual(BackupController.remote(for: settings.sources[0], in: settings), "Backups/Mac")
        // And it saves and loads back in the new form.
        let again = try JSONDecoder().decode(BackupController.Settings.self, from: JSONEncoder().encode(settings))
        XCTAssertEqual(again, settings)
    }

    func testEachNewFolderGetsItsOwnSubfolder() {
        let settings = BackupController.Settings(sources: [], shareID: "~me", shareName: "me", remotePath: "Backups")
        XCTAssertEqual(BackupController.remote(for: Source(path: "/Users/me/Documents", folder: "Documents", stateName: "s"),
                                               in: settings), "Backups/Documents")
        var atRoot = settings
        atRoot.remotePath = ""
        XCTAssertEqual(BackupController.remote(for: Source(path: "/x", folder: "x", stateName: "s"), in: atRoot), "x")
        XCTAssertEqual(BackupController.remote(for: Source(path: "/x", folder: "", stateName: "s"), in: atRoot), "/")
    }

    func testSameNamedFoldersDontShareASubfolder() {
        let first = Source(path: "/Users/me/Desktop/Photos", folder: "Photos", stateName: "a")
        XCTAssertEqual(BackupController.folderName(for: "/Users/me/Documents", home: "/Users/me", existing: [first]), "Documents")
        XCTAssertEqual(BackupController.folderName(for: "/Users/me/Pictures/Photos", home: "/Users/me", existing: [first]),
                       "Photos (Pictures)")
        let second = Source(path: "/Users/me/Pictures/Photos", folder: "Photos (Pictures)", stateName: "b")
        XCTAssertEqual(BackupController.folderName(for: "/Volumes/X/Pictures/photos", home: "/Users/me", existing: [first, second]),
                       "photos (Pictures) 2", "names compare without case, as the Drive does")
        XCTAssertEqual(BackupController.folderName(for: "/Users/me/Documents", home: "/Users/me", existing: [], taken: ["documents"]),
                       "Documents (me)", "a folder copied straight into the Drive folder already has a Documents there")
    }

    func testNamesInUseComeOnlyFromFoldersCopiedStraightIn() {
        let sources = [Source(path: "/Users/me", folder: "", stateName: "a"), Source(path: "/Data", folder: "Data", stateName: "b")]
        let names = BackupController.namesInUse(by: sources) { $0 == "/Users/me" ? ["Documents", "Music"] : ["ignored"] }
        XCTAssertEqual(names, ["documents", "music"])
    }

    func testAFolderCantBeAddedTwiceOrInsideAnother() {
        let sources = [Source(path: "/Users/me/Documents", folder: "Documents", stateName: "a")]
        XCTAssertNotNil(BackupController.addProblem("/Users/me/Documents", to: sources))
        XCTAssertNotNil(BackupController.addProblem("/Users/me/Documents/Work", to: sources))
        XCTAssertNotNil(BackupController.addProblem("/Users/me", to: sources))
        XCTAssertNil(BackupController.addProblem("/Users/me/Documents 2", to: sources))
        XCTAssertNil(BackupController.addProblem("/Users/me/Desktop", to: sources))
    }

    func testOneResultForTheWholeRun() throws {
        let at = Date(timeIntervalSince1970: 0)
        let a = BackupController.Outcome(finishedAt: at, uploaded: 3, bytes: 100, unchanged: 5)
        let b = BackupController.Outcome(finishedAt: at, uploaded: 1, bytes: 50, unchanged: 2, failed: 1)
        let both = try XCTUnwrap(BackupController.combined([a, b], at: at))
        XCTAssertEqual(both.uploaded, 4)
        XCTAssertEqual(both.bytes, 150)
        XCTAssertEqual(both.failed, 1)
        XCTAssertNil(both.error)

        let broken = BackupController.Outcome(finishedAt: at, error: "Can't reach the Drive")
        let mixed = try XCTUnwrap(BackupController.combined([a, broken], at: at))
        XCTAssertEqual(mixed.uploaded, 3, "the folder that worked still counts")
        XCTAssertEqual(mixed.error, "1 folder didn't back up: Can't reach the Drive")
        XCTAssertEqual(try XCTUnwrap(BackupController.combined([broken], at: at)).error, "Can't reach the Drive")
        XCTAssertNil(BackupController.combined([], at: at))
    }
}
