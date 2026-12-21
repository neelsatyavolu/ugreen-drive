import XCTest
@testable import UgreenDrive

final class AppNameTests: XCTestCase {
    let home = URL(fileURLWithPath: "/Users/me")

    func testTheAppIsNamedAfterItsDrive() {
        XCTAssertEqual(AppName.fileName(for: "Neel Drive"), "Neel Drive.app")
        XCTAssertEqual(AppName.fileName(for: nil), "Ugreen Drive.app")
        XCTAssertEqual(AppName.fileName(for: "  "), "Ugreen Drive.app")
        XCTAssertEqual(AppName.fileName(for: "Ugreen Drive"), "Ugreen Drive.app")
        XCTAssertEqual(AppName.fileName(for: "A/B: C"), "A-B- C.app")
        XCTAssertEqual(AppName.fileName(for: ".."), "Ugreen Drive.app")
    }

    func testRenamesOnlyAnInstalledCopyAndNeverOverAnotherApp() {
        let installed = URL(fileURLWithPath: "/Applications/Ugreen Drive.app")
        XCTAssertEqual(AppName.renamed(bundle: installed, driveName: "Neel Drive", home: home, exists: { _ in false })?.path,
                       "/Applications/Neel Drive.app")
        XCTAssertNil(AppName.renamed(bundle: installed, driveName: "Neel Drive", home: home, exists: { _ in true }),
                     "something is already called that")
        XCTAssertNil(AppName.renamed(bundle: URL(fileURLWithPath: "/Applications/Neel Drive.app"),
                                     driveName: "Neel Drive", home: home, exists: { _ in false }))
        XCTAssertNil(AppName.renamed(bundle: URL(fileURLWithPath: "/Users/me/Downloads/Ugreen Drive.app"),
                                     driveName: "Neel Drive", home: home, exists: { _ in false }), "not installed yet")
        XCTAssertEqual(AppName.renamed(bundle: URL(fileURLWithPath: "/Users/me/Applications/Ugreen Drive.app"),
                                       driveName: "Neel Drive", home: home, exists: { _ in false })?.path,
                       "/Users/me/Applications/Neel Drive.app")
    }
}
