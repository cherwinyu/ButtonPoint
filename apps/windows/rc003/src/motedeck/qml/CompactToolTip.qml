import QtQuick
import QtQuick.Controls

ToolTip {
    id: root

    property var tokens: null
    readonly property int gap: tokens ? tokens.spacingSmall : 6
    readonly property color tipInk: tokens ? tokens.textSecondary : "#454545"
    readonly property color tipSurface: tokens ? tokens.surface : "#ffffff"
    readonly property string tipFont: tokens ? tokens.fontFamily : (Qt.platform.os === "osx" ? "PingFang SC" : "Segoe UI")
    readonly property int tipFontSize: tokens ? tokens.fontSizeSmall : 11
    property bool active: false
    // 帮助类提示：立刻出现，且只要指针还在上面就一直显示，不会超时消失。
    property bool persistent: false
    property real maximumTextWidth: 260

    visible: active && text.length > 0
    delay: root.persistent ? 0 : 450
    timeout: root.persistent ? 2147483647 : 5000
    x: 0
    y: -implicitHeight - root.gap - tooltipBackground.border.width
    leftInset: 0
    rightInset: 0
    topInset: 0
    bottomInset: 0
    leftMargin: gap
    rightMargin: gap
    topMargin: gap
    bottomMargin: gap
    leftPadding: 7
    rightPadding: 7
    topPadding: 4
    bottomPadding: 4
    implicitWidth: Math.min(tipMetrics.advanceWidth, maximumTextWidth)
        + leftPadding + rightPadding

    TextMetrics {
        id: tipMetrics
        font.family: root.tipFont
        font.pixelSize: root.tipFontSize
        text: root.text
    }

    contentItem: Text {
        text: root.text
        width: Math.min(tipMetrics.advanceWidth, root.maximumTextWidth)
        color: root.tipInk
        font.family: root.tipFont
        font.pixelSize: root.tipFontSize
        font.weight: Font.Normal
        wrapMode: Text.Wrap
        lineHeight: 1.15
        lineHeightMode: Text.ProportionalHeight
    }

    background: Rectangle {
        SkinLayer {
            id: tooltipTexture
            tokens: root.tokens
            slotId: "controls/tooltip"
        }
        Rectangle {
            anchors.fill: parent
            anchors.margins: 3
            radius: 3
            visible: tooltipTexture.hasTexture
            color: root.tipSurface
        }
        id: tooltipBackground
        objectName: root.objectName.length > 0 ? root.objectName + "_background" : ""
        radius: root.tokens ? root.tokens.cornerRadiusControl : 8
        color: root.tipSurface
        border.width: root.tokens ? root.tokens.hairlineWidth : 1
        border.color: root.tokens ? root.tokens.border : "#bbbbbb"
    }
}
