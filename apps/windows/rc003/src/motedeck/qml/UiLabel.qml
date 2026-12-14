import QtQuick
import QtQuick.Controls

Label {
    id: root

    property var tokens
    readonly property int bodyKind: 0
    readonly property int noteKind: 1
    readonly property int sectionTitleKind: 2
    readonly property int pageTitleKind: 3
    property int kind: bodyKind

    // Arbitrary patterns never render directly beneath dynamic text.
    background: Rectangle {
        visible: !!root.tokens && root.tokens.hasCustomSkin && root.text.length > 0
        width: visible ? Math.min(root.width, root.contentWidth) + 4 : 0
        height: visible ? Math.min(root.height, root.contentHeight) + 2 : 0
        x: !visible ? 0 : root.horizontalAlignment === Text.AlignHCenter ? (root.width - width) / 2
            : root.horizontalAlignment === Text.AlignRight ? root.width - width + 2 : -2
        y: !visible ? 0 : root.verticalAlignment === Text.AlignVCenter ? (root.height - height) / 2
            : root.verticalAlignment === Text.AlignBottom ? root.height - height + 1 : -1
        radius: 3
        color: visible ? root.tokens.contrastPlate(root.color, root.tokens.surface) : "transparent"
    }

    color: kind === noteKind ? tokens.disabledText : tokens.textPrimary
    font.family: tokens.fontFamily
    font.pixelSize: kind === pageTitleKind || kind === sectionTitleKind
        ? tokens.fontSizeSection
        : kind === noteKind
            ? tokens.fontSizeSmall
            : tokens.fontSizeBody
    font.weight: kind === pageTitleKind || kind === sectionTitleKind
        ? Font.Medium : Font.Normal
    lineHeightMode: Text.ProportionalHeight
    lineHeight: kind === noteKind ? 1.32 : 1.2
}
