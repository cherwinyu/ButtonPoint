import QtQuick
import QtQuick.Controls

ComboBox {
    id: root

    property var tokens
    property int recommendedIndex: -1
    // Immediate-selection consumers keep currentIndex; confirmation dialogs
    // can distinguish the effective choice from a merely browsed option.
    property int effectiveIndex: currentIndex
    property bool showEffectiveMarker: false

    // 下拉列表宽度按最长选项自适应，长设备名/端点名不再被省略号截断。
    readonly property real popupIdealWidth: {
        if (!tokens)
            return root.width
        const optionModel = root.model
        if (!optionModel)
            return root.width
        let widest = 0
        for (let i = 0; i < root.count; ++i)
            widest = Math.max(widest, optionMetrics.advanceWidth(
                root.decoratedText(i, root.textAt(i))))
        return widest
    }

    FontMetrics {
        id: optionMetrics
        font.family: root.tokens ? root.tokens.fontFamily : "Microsoft YaHei UI"
        font.pixelSize: root.tokens ? root.tokens.fontSizeControl : 13
    }

    Binding {
        target: root.popup
        property: "width"
        value: Math.max(root.width, root.popupIdealWidth + 30
            + (root.showEffectiveMarker ? 18 : 0))
    }

    // Fluent's inherited popup follows the Windows color scheme. The app's
    // theme can differ, so give the popup and its rows the same opaque surface.
    popup.background: Rectangle {
        color: root.tokens.surface
        radius: root.tokens.cornerRadiusControl
        border.width: root.tokens.hairlineWidth
        border.color: root.tokens.borderStrong
    }

    function decoratedText(index, rawText) {
        const value = rawText === undefined || rawText === null
            ? "" : String(rawText)
        return recommendedIndex >= 0 && index >= 0 && index === recommendedIndex
            ? qsTr("（推荐）") + " " + value
            : value
    }

    editable: false
    implicitHeight: tokens ? tokens.controlHeight : 26
    // 稿里的 .select：panel 底、line2 边框、圆角 8、左右 10、13px，右侧 16px chevron
    leftPadding: 10
    rightPadding: 10 + 16 + 8
    topPadding: 0
    bottomPadding: 0
    topInset: 0
    bottomInset: 0
    leftInset: 0
    rightInset: 0
    displayText: decoratedText(currentIndex, currentText)
    font.family: tokens ? tokens.fontFamily : "Microsoft YaHei UI"
    font.pixelSize: 13
    font.weight: Font.Normal

    contentItem: Label {
        // 稿里收起态只显示选项本身；“（推荐）”留在下拉列表与无障碍名里
        text: root.currentText
        textFormat: Text.PlainText
        color: root.enabled ? root.tokens.textPrimary : root.tokens.disabledText
        font: root.font
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    indicator: SvgIcon {
        x: root.width - width - 10
        y: (root.height - height) / 2
        size: 16
        name: "chevron"
        color: root.enabled ? root.tokens.textTertiary : root.tokens.disabledText
    }

    background: Rectangle {
        SkinLayer {
            id: comboTexture
            tokens: root.tokens
            slotId: "controls/combo"
        }

        implicitHeight: 30
        radius: root.tokens.cornerRadiusControl
        color: root.hovered ? root.tokens.surfaceMuted : root.tokens.surface
        border.width: root.tokens.hairlineWidth
        border.color: root.visualFocus ? root.tokens.focusColor : root.tokens.borderStrong
        Rectangle {
            anchors.fill: parent
            anchors.margins: 3
            radius: 3
            visible: comboTexture.hasTexture
            color: root.tokens.surface
        }
    }

    delegate: ItemDelegate {
        id: option
        readonly property color rowFill: Qt.tint(root.tokens.surface,
            highlighted ? root.tokens.selectionColor : hovered ? root.tokens.hover : "transparent")
        objectName: root.objectName + "_option_" + index
        width: ListView.view ? ListView.view.width : root.width
        height: 28
        leftPadding: 7 + (root.showEffectiveMarker ? 18 : 0)
        rightPadding: 7
        highlighted: root.highlightedIndex === index
        hoverEnabled: root.hoverEnabled
        IconGlyph {
            objectName: root.objectName + "_effectiveMark_" + index
            anchors.left: parent.left
            anchors.leftMargin: 7
            anchors.verticalCenter: parent.verticalCenter
            tokens: root.tokens
            glyph: "\uE73E"
            glyphSize: 12
            color: optionLabel.color
            visible: root.showEffectiveMarker && index === root.effectiveIndex
        }
        contentItem: Label {
            id: optionLabel
            SkinTextPlate {
                label: optionLabel
                tokens: root.tokens
                preferredFill: option.rowFill
                requiredForTexture: rowTexture.hasTexture
            }
            text: root.decoratedText(index, root.textAt(index))
            textFormat: Text.PlainText
            color: root.tokens.readableInk(option.enabled ? root.tokens.textPrimary : root.tokens.disabledText,
                                           root.tokens.textSecondary, option.rowFill)
            font.pixelSize: root.tokens.fontSizeControl
            font.weight: index === root.effectiveIndex ? Font.DemiBold : Font.Normal
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            color: option.rowFill
            SkinLayer {
                id: rowTexture
                tokens: root.tokens
                slotId: "controls/list-" + (!option.enabled ? "disabled" : option.highlighted ? "selected" : option.hovered ? "hover" : "normal")
                textureOpacity: 0.22
            }
            Rectangle {
                x: 2
                anchors.verticalCenter: parent.verticalCenter
                width: 2
                height: parent.height / 2
                radius: 1
                color: optionLabel.color
                visible: option.highlighted
            }
        }
        Accessible.name: (root.showEffectiveMarker && index === root.effectiveIndex
            ? qsTr("当前使用：") : "") + contentItem.text
    }
}
