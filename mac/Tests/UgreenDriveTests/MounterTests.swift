import XCTest
@testable import UgreenDrive

final class MounterTests: XCTestCase {
    private let helper = URL(string: "http://127.0.0.1:64457/Neel%20Drive/")!

    func testFindsTheVolumeMountedFromThisHelper() {
        let volumes: [(volume: URL, source: URL)] = [
            (URL(fileURLWithPath: "/Volumes/InFocus Drive"), URL(string: "http://127.0.0.1:52708/InFocus%20Drive/")!),
            (URL(fileURLWithPath: "/Volumes/Neel Drive"), URL(string: "http://127.0.0.1:64457/Neel%20Drive/")!),
        ]
        XCTAssertEqual(Mounter.volume(for: helper, in: volumes)?.path, "/Volumes/Neel Drive")
    }

    func testIgnoresAnOldHelperOnAnotherPort() {
        let stale: [(volume: URL, source: URL)] = [
            (URL(fileURLWithPath: "/Volumes/Neel Drive"), URL(string: "http://127.0.0.1:56619/Neel%20Drive/")!),
        ]
        XCTAssertNil(Mounter.volume(for: helper, in: stale))
    }
}

final class MounterTableTests: XCTestCase {
    func testReadsTheMountTableWithoutError() {
        // No WebDAV volume is mounted on CI; this only checks the table walk doesn't crash
        // and every entry it returns is a webdav mount with a parsable source URL.
        for entry in Mounter.webdavVolumes() {
            XCTAssertNotNil(entry.source.host)
        }
    }
}

final class PanelTopPinTests: XCTestCase {
    func testOriginKeepsTheTopEdgeWhenThePanelShrinksOrGrows() {
        // Panel opened with its top at y=1080 (just under the menu bar).
        XCTAssertEqual(PanelTopPin.PinView.originY(top: 1080, height: 700), 380)
        XCTAssertEqual(PanelTopPin.PinView.originY(top: 1080, height: 520), 560)
    }
}
