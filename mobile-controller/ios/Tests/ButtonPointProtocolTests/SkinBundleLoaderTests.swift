import XCTest
@testable import ButtonPointProtocol

final class SkinBundleLoaderTests: XCTestCase {
    func testLoadRealSkinBuilderExportIOSNestedThemesJSON() throws {
        let json = """
        {
          "format": "buttonpoint-ios-skin-bundle",
          "formatVersion": 1,
          "inheritsContract": "android",
          "skinId": "eva08",
          "visualFingerprint": "c8fbb01f1a2ff67c1568af00ba3196968ce58ff4db67626ae31c39467d47152d",
          "metadata": {},
          "themes": {
            "light": {
              "palette": {
                "background": "#f3f2ee",
                "surface": "#ffffff",
                "accent": "#ec4899",
                "textPrimary": "#121212"
              },
              "effectiveCount": 67,
              "transparentCount": 0,
              "missingCount": 0,
              "fallbackCount": 1
            },
            "dark": {
              "palette": {
                "background": "#1a0b14",
                "surface": "#2a1322",
                "accent": "#f472b6",
                "textPrimary": "#fdf2f8"
              },
              "effectiveCount": 67,
              "transparentCount": 0,
              "missingCount": 0,
              "fallbackCount": 2
            }
          }
        }
        """
        let bundle = try IOSSkinBundle.load(from: Data(json.utf8))
        XCTAssertEqual(bundle.format, "buttonpoint-ios-skin-bundle")
        XCTAssertEqual(bundle.formatVersion, 1)
        XCTAssertEqual(bundle.inheritsContract, "android")
        XCTAssertEqual(bundle.skinId, "eva08")
        XCTAssertEqual(bundle.themes.light.effectiveCount, 67)
        XCTAssertEqual(bundle.themes.light.fallbackCount, 1)
        XCTAssertEqual(bundle.themes.dark.fallbackCount, 2)
        XCTAssertEqual(bundle.fallbackCount, 3)
        XCTAssertEqual(bundle.lightPalette["accent"], "#ec4899")
        XCTAssertEqual(bundle.darkPalette["surface"], "#2a1322")
    }

    func testLoadLegacyFlatIOSSkinBundleJSONStillSupported() throws {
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
