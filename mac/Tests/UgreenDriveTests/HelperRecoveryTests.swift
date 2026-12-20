import XCTest
@testable import UgreenDrive

final class HelperRecoveryTests: XCTestCase {
    func testFirstCrashRestartsOnTheSamePortRightAway() {
        XCTAssertFalse(DriveController.isCrashLoop(lastCrash: nil, now: Date()))
    }

    func testASecondCrashWithinAMinuteBacksOff() {
        let now = Date()
        XCTAssertTrue(DriveController.isCrashLoop(lastCrash: now.addingTimeInterval(-10), now: now))
        XCTAssertFalse(DriveController.isCrashLoop(lastCrash: now.addingTimeInterval(-120), now: now))
    }
}
