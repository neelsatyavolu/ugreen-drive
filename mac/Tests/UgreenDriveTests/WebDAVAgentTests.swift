import XCTest
@testable import UgreenDrive

final class WebDAVAgentTests: XCTestCase {
    func testRemountsOnlyPastTheLimitAndOnlyWhenIdle() {
        let limit = WebDAVAgent.memoryLimit, now = Date()
        XCTAssertTrue(WebDAVAgent.shouldRemount(footprint: limit + 1, busy: false, lastWrite: nil, now: now))
        XCTAssertFalse(WebDAVAgent.shouldRemount(footprint: limit + 1, busy: true, lastWrite: nil, now: now))
        XCTAssertFalse(WebDAVAgent.shouldRemount(footprint: limit, busy: false, lastWrite: nil, now: now))
        XCTAssertFalse(WebDAVAgent.shouldRemount(footprint: nil, busy: false, lastWrite: nil, now: now))
    }

    func testWaitsBetweenTheFilesOfACopy() {
        let over = WebDAVAgent.memoryLimit + 1, now = Date()
        XCTAssertFalse(WebDAVAgent.shouldRemount(footprint: over, busy: false, lastWrite: now.addingTimeInterval(-5), now: now))
        XCTAssertTrue(WebDAVAgent.shouldRemount(footprint: over, busy: false, lastWrite: now.addingTimeInterval(-120), now: now))
    }

    func testTriesInABurstOnlyPastTheUrgentLimit() {
        XCTAssertEqual(WebDAVAgent.unmountAttempts(footprint: nil), 0)
        XCTAssertEqual(WebDAVAgent.unmountAttempts(footprint: WebDAVAgent.memoryLimit), 0)
        XCTAssertEqual(WebDAVAgent.unmountAttempts(footprint: WebDAVAgent.memoryLimit + 1), 1)
        XCTAssertEqual(WebDAVAgent.unmountAttempts(footprint: WebDAVAgent.urgentLimit + 1), 400)
    }

    func testReadsAProcessFootprintAndArguments() throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sleep")
        process.arguments = ["30"]
        try process.run()
        defer { process.terminate() }
        XCTAssertGreaterThan(try XCTUnwrap(WebDAVAgent.footprint(pid: process.processIdentifier)), 0)
        XCTAssertEqual(WebDAVAgent.arguments(pid: process.processIdentifier).last, "30")
    }

    func testFindsNoAgentForAnUnknownURL() {
        XCTAssertNil(WebDAVAgent.footprint(servingMount: URL(string: "http://127.0.0.1:1/Nothing%20Here/")!))
    }
}
