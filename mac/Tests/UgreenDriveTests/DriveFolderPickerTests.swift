import XCTest
@testable import UgreenDrive

final class DriveFolderPickerTests: XCTestCase {
    func testListsOnlyVisibleFolders() {
        let json = ##"{"path":"","share":"Main","items":[{"name":"b","is_dir":true},{"name":"#recycle","is_dir":true},{"name":".cache","is_dir":true},{"name":"A","is_dir":true},{"name":"f.txt","is_dir":false},{"name":"a10","is_dir":true},{"name":"a9","is_dir":true}]}"##
        XCTAssertEqual(DriveFolderPicker.folderNames(fromListing: Data(json.utf8)), ["A", "a9", "a10", "b"])
        XCTAssertEqual(DriveFolderPicker.folderNames(fromListing: Data("nope".utf8)), [])
    }
}
