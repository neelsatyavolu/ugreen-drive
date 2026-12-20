import XCTest
@testable import UgreenDrive

final class SilentTransferTests: XCTestCase {
    private func transfer(id: Int, state: String, sent: Int64, at date: Date) -> Transfer {
        Transfer(event: ["id": id, "path": "Main/clip\(id).mp4", "size": 1000, "sent": sent, "state": state], now: date)!
    }

    func testAnUploadSilentForFiveMinutesShowsAsFailed() {
        let now = Date()
        let stuck = transfer(id: 1, state: "active", sent: 660, at: now.addingTimeInterval(-6 * 60))
        let moving = transfer(id: 2, state: "active", sent: 100, at: now.addingTimeInterval(-2))
        let list = pruneTransfers([stuck, moving], now: now)
        let shown = Dictionary(uniqueKeysWithValues: list.map { ($0.id, $0) })
        XCTAssertEqual(shown[1]?.state, .failed)
        XCTAssertFalse(shown[1]?.error.isEmpty ?? true)
        XCTAssertEqual(shown[2]?.state, .active)
    }

    func testALateReportFromTheHelperStillWins() {
        let now = Date()
        let stuck = transfer(id: 1, state: "active", sent: 660, at: now.addingTimeInterval(-6 * 60))
        let failed = pruneTransfers([stuck], now: now)
        let done = transfer(id: 1, state: "done", sent: 1000, at: now.addingTimeInterval(1))
        let list = mergeTransfer(done, into: failed, now: now.addingTimeInterval(1))
        XCTAssertEqual(list.first?.state, .done)
    }

    func testAQuietPauseUnderTheLimitStaysActive() {
        let now = Date()
        let retrying = transfer(id: 1, state: "active", sent: 300, at: now.addingTimeInterval(-90))
        XCTAssertEqual(pruneTransfers([retrying], now: now).first?.state, .active)
    }
}
