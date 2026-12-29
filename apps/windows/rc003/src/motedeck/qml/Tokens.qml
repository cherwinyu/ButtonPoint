import QtQuick
import QtCore

// 设计变量：与高保真稿（v2/styles.css）的 CSS 变量一一对应。
// 只保留黑白灰；绿色/红色只用于电量、状态灯和语音电平。
QtObject {
    id: tokens

    property bool previewMode: false
    property var previewSkin: null
    property bool previewDark: false
    property string previewLanguage: "zh-CN"

    property SystemPalette palette: SystemPalette {
        colorGroup: SystemPalette.Active
    }
    readonly property bool observedSystemDark:
        palette.window.r * 0.299
        + palette.window.g * 0.587
        + palette.window.b * 0.114 < 0.5

    // 外观：0 跟随系统，1 浅色，2 深色；本地持久化
    property Loader settingsLoader: Loader {
        active: !tokens.previewMode
        sourceComponent: Component {
            Settings {
                category: "appearance"
                location: typeof isolatedAppearanceSettingsUrl !== "undefined" ? isolatedAppearanceSettingsUrl
                    : StandardPaths.writableLocation(StandardPaths.AppConfigLocation) + "/ui.ini"
                property int themeMode: 0
                property string language: "zh-CN"
            }
        }
    }
    readonly property var uiSettings: settingsLoader.item
    readonly property var skinController: previewMode ? previewSkin : (typeof skin !== "undefined" ? skin : null)
    readonly property int themeMode: {
        if (previewMode) return previewDark ? 2 : 1
        const mode = skinController ? skinController.theme : ""
        if (mode === "system") return 0
        if (mode === "light") return 1
        if (mode === "dark") return 2
        return uiSettings ? uiSettings.themeMode : 0
    }
    function setThemeMode(mode) {
        if (previewMode) return
        if (skinController)
            skinController.setTheme(["system", "light", "dark"][mode])
        else if (uiSettings)
            uiSettings.themeMode = mode
    }
    function imageAsset(slotId) { return imageAssetForTheme(slotId, darkMode) }
    function imageAssetForTheme(slotId, dark) {
        if (!hasCustomSkin || !slotId.length) return ({})
        return skinController.asset(slotId, dark, skinController.generation)
    }
    // A skin that supplies a plate slot (card, mapping card, keycap, hero) owns that plate:
    // the program then stops painting its opaque base under it and shows the artwork at full
    // strength, so translucent artwork lets the window background show through.
    function ownsPlate(slotId) {
        const asset = imageAsset(slotId)
        return !!asset && !!asset.source && !asset.baseFallback
    }
    function remotePhotoAsset(defaultSource) {
        const name = defaultSource.toLowerCase()
        if (name.indexOf("chromecast") >= 0) return imageAsset("device/chromecast")
        if (name.indexOf("rc001") >= 0) return imageAsset("device/rc001")
        return name.indexOf("rc003") >= 0 ? imageAsset("device/rc003") : ({})
    }
    function skinColor(role, fallback) {
        if (!hasCustomSkin) return fallback
        return skinController.color(role, darkMode, skinController.generation) || fallback
    }
    readonly property bool hasCustomSkin: !!(skinController && skinController.currentId)
        && (!skinController.hasArtwork || skinController.hasArtwork(darkMode, skinController.generation))
    readonly property bool hasPalette: hasCustomSkin
        && !!skinController.color("surface", darkMode, skinController.generation)
    readonly property bool editorialDevicePage: hasPalette && skinController.editorial
    readonly property string editorialFont: {
        const fonts = Qt.fontFamilies()
        if (uiLanguage !== "en" && fonts.indexOf("SimSun") >= 0)
            return "SimSun"
        return fonts.indexOf("Georgia") >= 0 ? "Georgia" : "Times New Roman"
    }
    function contrastRatio(first, second) {
        const a = luminance(first)
        const b = luminance(second)
        return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
    }
    function contrastPlate(ink, preferred, minimum = 4.5) {
        if (preferred.a === 1 && contrastRatio(ink, preferred) >= minimum) return preferred
        return luminance(ink) >= 0.179 ? "#000000" : "#ffffff"
    }
    function readableInk(preferred, fallback, fill) {
        if (preferred.a === 1 && contrastRatio(preferred, fill) >= 4.5) return preferred
        return contrastPlate(fill, fallback)
    }
    function luminance(color) {
        function channel(value) {
            return value <= 0.04045 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) + 0.0722 * channel(color.b)
    }
    readonly property color focusColor: skinColor("focus", accent)
    readonly property color selectionColor: skinColor("selected", accentSoft)
    readonly property color decorationColor: skinColor("decoration", wire)
    onUiLanguageChanged: if (!previewMode && skinController) skinController.setLanguage(uiLanguage)
    onObservedSystemDarkChanged: publishSystemAppearance()
    Component.onCompleted: {
        if (!previewMode && skinController)
            skinController.setLanguage(uiLanguage)
        publishSystemAppearance()
    }
    function publishSystemAppearance() {
        if (!previewMode && skinController && typeof skinController.setSystemDark === "function")
            skinController.setSystemDark(observedSystemDark)
    }
    readonly property string uiLanguage: previewMode ? previewLanguage
        : (uiSettings && uiSettings.language === "en" ? "en" : "zh-CN")
    function setUiLanguage(language) {
        if (previewMode || !uiSettings) return
        uiSettings.language = language === "en" ? "en" : "zh-CN"
        uiSettings.sync()
    }
    readonly property bool darkMode: themeMode === 2 || (themeMode === 0
        && (skinController && typeof skinController.systemDark === "boolean"
            ? skinController.systemDark : observedSystemDark))

    // ── 颜色（方案 B：黑白近灰，高对比，无橙色品牌）────────
    property color background: skinColor("background", darkMode ? "#121212" : "#F3F2EE")
    property color surface: skinColor("surface", darkMode ? "#1C1C1C" : "#FFFFFF")
    property color surfaceMuted: skinColor("surfaceMuted", darkMode ? "#2A2A2A" : "#E6E4DE")
    property color fieldBackground: skinColor("fieldBackground", darkMode ? "#2A2A2A" : "#E6E4DE")
    property color sidebar: skinColor("sidebar", "#161616")
    property color sidebarText: skinColor("sidebarText", "#ECEBE7")
    property color sidebarMuted: skinColor("sidebarMuted", "#A0A09E")
    property color sidebarHover: Qt.rgba(1, 1, 1, 0.08)
    property color sidebarAccent: skinColor("selected", "#ECEBE7")
    // 选中底永远是浅色，字必须是深色，深色主题下也不能改成浅字。
    property color sidebarAccentText: hasPalette ? textPrimary : "#121212"
    property color line: skinColor("line", darkMode ? Qt.rgba(1, 1, 1, 0.10) : "#D6D4CE")
    property color border: line
    property color borderStrong: darkMode ? Qt.rgba(1, 1, 1, 0.18) : "#C4C2BC"
    property color cardBorder: line
    property color textPrimary: skinColor("textPrimary", darkMode ? "#F4F4F2" : "#121212")
    property color textSecondary: skinColor("textSecondary", darkMode ? "#C8C8C4" : "#5A5A5A")
    property color textTertiary: skinColor("textSecondary", darkMode ? "#9A9A96" : "#6E6E6E")
    property color disabledText: textTertiary
    property color hover: skinColor("hover", darkMode ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(18, 18, 18, 0.05))
    property color accent: skinColor("accent", darkMode ? "#F4F4F2" : "#121212")
    property color accentText: skinColor("accentText", darkMode ? "#121212" : "#FFFFFF")
    property color accentSoft: skinColor("selected", darkMode ? Qt.rgba(1, 1, 1, 0.08) : "#ECEBE7")
    property color accentLine: darkMode ? Qt.rgba(1, 1, 1, 0.28) : "#121212"
    property color warningColor: "#E06A00"
    property color warningText: darkMode ? "#FFB067" : "#9A4500"
    property color wire: darkMode ? Qt.rgba(1, 1, 1, 0.16) : "#C9C2B5"
    property color halo: darkMode ? Qt.rgba(0, 0, 0, 0.28) : Qt.rgba(26, 25, 22, 0.08)
    property color successColor: darkMode ? "#4ade80" : "#16a34a"
    property color successText: darkMode ? "#6ee7a0" : "#166534"
    property color successSoft: darkMode ? Qt.rgba(0.29, 0.87, 0.5, 0.12)
                                            : Qt.rgba(0.086, 0.64, 0.29, 0.10)
    property color errorColor: darkMode ? "#ff6764" : "#c42b1c"
    property color errorBackground: darkMode ? "#422421" : "#fdeceb"
    property color voiceAccent: darkMode ? "#4ade80" : "#16a34a"

    // 兼容旧页面的别名
    property color windowFrame: background
    property color windowFrameBorder: line
    property color nativeWindowBorder: darkMode ? "#4a5059" : "#a8adb4"
    property color nativeCaptionColor: surface
    property color nativeCaptionTextColor: textPrimary
    property color buttonBackground: surfaceMuted
    property color buttonHover: hover
    property color buttonText: textPrimary
    property color remotePhotoShadowColor: darkMode ? "#99000000" : "#40000000"
    property int remotePhotoShadowRadius: 22
    property int remotePhotoShadowOffset: 12

    // ── 字体 ──────────────────────────────────────────────
    readonly property bool isMacOS: Qt.platform.os === "osx"
    readonly property bool hasSegoeVariable:
        Qt.platform.os === "windows"
        && Qt.fontFamilies().indexOf("Segoe UI Variable Text") >= 0
    readonly property bool hasSegoeVariableDisplay:
        Qt.platform.os === "windows"
        && Qt.fontFamilies().indexOf("Segoe UI Variable Display") >= 0
    property string fontFamily:
        isMacOS ? "PingFang SC" : (hasSegoeVariable ? "Segoe UI Variable Text" : "Segoe UI")
    property string fontFamilyDisplay:
        isMacOS ? "PingFang SC" : (hasSegoeVariableDisplay ? "Segoe UI Variable Display" : fontFamily)
    property string fontFamilyMono: isMacOS ? "Menlo" : "Cascadia Mono"
    property real fontSizeTiny: 10
    property real fontSizeMapGesture: 10
    property real fontSizeSmall: 11
    property real fontSizeMappingKey: 12
    property real fontSizeControl: 12
    property int fontSizeBody: 15
    property int fontSizeSection: 16
    property int fontSizeTitle: 17
    property int fontSizePageTitle: 32
    property int fontSizeHeroTitle: 26

    // ── 尺寸 ──────────────────────────────────────────────
    property int cornerRadiusCard: 14
    property int cornerRadiusLarge: 14
    property int cornerRadiusControl: 8
    property int cornerRadiusSmall: 8
    property int windowClientRadius: 8
    property int windowFrameGap: 0
    property real hairlineWidth: 1
    property int structuralDividerWidth: 1
    property int spacingTiny: 4
    property int spacingSmall: 6
    property int spacingMedium: 12
    property int spacingLarge: 16

    // ── 弹窗版心 ──────────────────────────────────────────
    // 所有弹窗的标题、内容行、底部按钮左右都卡在 dialogPadding 这条线上；
    // 标题行高 dialogTitleHeight，上方留 dialogTopPadding，
    // 标题与内容之间留 dialogHeaderGap，内容与底部按钮之间留 dialogFooterGap。
    property int dialogPadding: 24
    property int dialogTopPadding: 20
    property int dialogTitleHeight: 28
    property int dialogHeaderGap: 16
    property int dialogFooterGap: 20
    // 关闭按钮是 28px 的点击区，× 字形只有约 12px；向外让出这段距离，
    // 让 × 的视觉右边缘落在版心线上，而不是点击区右边缘。
    property int dialogCloseButtonOutset: 8

    property int titleBarHeight: 56
    property int navigationWidth: 168
    property int navigationItemHeight: 44
    property int controlHeight: 30
    property int buttonHeight: controlHeight
    property int buttonWidth2Chars: 48
    property int buttonWidth4Chars: 76
    property int buttonWidth6Chars: 96
    property int buttonWidth9Chars: 124
    property int statusBarMinHeight: 0
    property int pageMaxWidth: 920
    property int pageHorizontalPadding: 20
    property int pageRightPadding: 28
    property int pageVerticalPadding: 0
    property int pageBottomPadding: 24
    property int sectionVerticalPadding: 10
}
