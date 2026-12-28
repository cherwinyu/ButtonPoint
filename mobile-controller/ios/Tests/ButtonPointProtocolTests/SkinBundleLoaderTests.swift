import XCTest
@testable import ButtonPointProtocol

final class SkinBundleLoaderTests: XCTestCase {
    func testLoadExportedIOSSkinBundleJSON() throws {
        let json = """
        {
          "skinId": "eva08",
          "visualFingerprint": "fp-eva08-v1",
          "fallbackCount": 0,
          "lightPalette": {"surface": "#FFF0F5", "accent": "#EC4899"},
          "darkPalette": {"surface": "#1A0B14", "accent": "#F472B6"}
        }
        """
        let bundle = try IOSSkinBundle.load(from: Data(json.utf8))
        XCTAssertEqual(bundle.skinId, "eva08")
        XCTAssertEqual(bundle.visualFingerprint, "fp-eva08-v1")
        XCTAssertEqual(bundle.fallbackCount, 0)
        XCTAssertEqual(bundle.lightPalette["accent"], "#EC4899")
        XCTAssertEqual(bundle.darkPalette["surface"], "#1A0B14")
    }
}
