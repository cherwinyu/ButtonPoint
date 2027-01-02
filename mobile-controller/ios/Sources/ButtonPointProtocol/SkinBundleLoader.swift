import Foundation

public struct IOSSkinTheme: Codable, Equatable, Sendable {
    public let palette: [String: String]
    public let fallbackCount: Int
    public let effectiveCount: Int?
    public let transparentCount: Int?
    public let missingCount: Int?

    public init(
        palette: [String: String],
        fallbackCount: Int = 0,
        effectiveCount: Int? = nil,
        transparentCount: Int? = nil,
        missingCount: Int? = nil
    ) {
        self.palette = palette
        self.fallbackCount = fallbackCount
        self.effectiveCount = effectiveCount
        self.transparentCount = transparentCount
        self.missingCount = missingCount
    }
}

public struct IOSSkinThemes: Codable, Equatable, Sendable {
    public let light: IOSSkinTheme
    public let dark: IOSSkinTheme

    public init(light: IOSSkinTheme, dark: IOSSkinTheme) {
        self.light = light
        self.dark = dark
    }
}

public struct IOSSkinBundle: Codable, Equatable, Sendable {
    public let format: String?
    public let formatVersion: Int?
    public let inheritsContract: String?
    public let skinId: String
    public let visualFingerprint: String
    public let themes: IOSSkinThemes

    public var lightPalette: [String: String] { themes.light.palette }
    public var darkPalette: [String: String] { themes.dark.palette }
    public var fallbackCount: Int { themes.light.fallbackCount + themes.dark.fallbackCount }

    enum CodingKeys: String, CodingKey {
        case format
        case formatVersion
        case inheritsContract
        case skinId
        case visualFingerprint
        case themes
        case fallbackCount
        case lightPalette
        case darkPalette
    }

    public init(
        format: String? = "buttonpoint-ios-skin-bundle",
        formatVersion: Int? = 1,
        inheritsContract: String? = "android",
        skinId: String,
        visualFingerprint: String,
        themes: IOSSkinThemes
    ) {
        self.format = format
        self.formatVersion = formatVersion
        self.inheritsContract = inheritsContract
        self.skinId = skinId
        self.visualFingerprint = visualFingerprint
        self.themes = themes
    }

    public init(
        skinId: String,
        visualFingerprint: String,
        fallbackCount: Int,
        lightPalette: [String: String],
        darkPalette: [String: String]
    ) {
        self.init(
            skinId: skinId,
            visualFingerprint: visualFingerprint,
            themes: IOSSkinThemes(
                light: IOSSkinTheme(palette: lightPalette, fallbackCount: fallbackCount),
                dark: IOSSkinTheme(palette: darkPalette, fallbackCount: 0)
            )
        )
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.format = try container.decodeIfPresent(String.self, forKey: .format)
        self.formatVersion = try container.decodeIfPresent(Int.self, forKey: .formatVersion)
        self.inheritsContract = try container.decodeIfPresent(String.self, forKey: .inheritsContract)
        self.skinId = try container.decode(String.self, forKey: .skinId)
        self.visualFingerprint = try container.decode(String.self, forKey: .visualFingerprint)

        if let nestedThemes = try container.decodeIfPresent(IOSSkinThemes.self, forKey: .themes) {
            self.themes = nestedThemes
        } else {
            let light = try container.decode([String: String].self, forKey: .lightPalette)
            let dark = try container.decode([String: String].self, forKey: .darkPalette)
            let fallbacks = try container.decodeIfPresent(Int.self, forKey: .fallbackCount) ?? 0
            self.themes = IOSSkinThemes(
                light: IOSSkinTheme(palette: light, fallbackCount: fallbacks),
                dark: IOSSkinTheme(palette: dark, fallbackCount: 0)
            )
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encodeIfPresent(format, forKey: .format)
        try container.encodeIfPresent(formatVersion, forKey: .formatVersion)
        try container.encodeIfPresent(inheritsContract, forKey: .inheritsContract)
        try container.encode(skinId, forKey: .skinId)
        try container.encode(visualFingerprint, forKey: .visualFingerprint)
        try container.encode(themes, forKey: .themes)
    }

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
