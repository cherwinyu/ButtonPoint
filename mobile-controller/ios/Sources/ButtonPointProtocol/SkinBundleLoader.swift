import Foundation

public struct IOSSkinBundle: Codable, Equatable, Sendable {
    public let skinId: String
    public let visualFingerprint: String
    public let fallbackCount: Int
    public let lightPalette: [String: String]
    public let darkPalette: [String: String]

    public static let defaultBundle = IOSSkinBundle(
        skinId: "default",
        visualFingerprint: "builtin-default",
        fallbackCount: 0,
        lightPalette: [
            "surface": "#F7F8FA",
            "accent": "#2563EB",
            "danger": "#DC2626",
            "textPrimary": "#111827",
        ],
        darkPalette: [
            "surface": "#111318",
            "accent": "#60A5FA",
            "danger": "#EF4444",
            "textPrimary": "#F9FAFB",
        ]
    )

    public static func load(from jsonData: Data) throws -> IOSSkinBundle {
        let decoder = JSONDecoder()
        return try decoder.decode(IOSSkinBundle.self, from: jsonData)
    }
}
