import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 设置行最小高度为 64。必须完整显示的说明可换行，也可放在操作下方占满行宽。
Item {
    id: root

    property var tokens
    property string titleText: ""
    property int titleFontWeight: Font.DemiBold
    property bool titleWrap: false
    property string descriptionText: ""
    property string descriptionObjectName: ""
    property bool descriptionNeverElide: false
    property bool descriptionBelowControls: false
    property string stateText: ""
    property color stateColor: tokens.textSecondary
    // 状态是否以 pill 展示（语音键行把状态写进说明里，不显示 pill）
    property bool statePillVisible: true
    readonly property bool stateOk: Qt.colorEqual(stateColor, tokens.successColor)
    readonly property bool stateNeutral: Qt.colorEqual(stateColor, tokens.textSecondary)
        || Qt.colorEqual(stateColor, tokens.disabledText)
    // 兼容旧调用
    property int titleWidth: 72
    property real editorColumnWidth: 0
    property bool editorColumnVisible: editorRow.children.length > 0
    property int stateColumnWidth: 0
    property int actionColumnWidth: 0
    property bool showDivider: true
    property alias editorData: editorRow.data
    default property alias actionData: actionRow.data

    implicitHeight: Math.max(64, rowContent.implicitHeight + 16)
    Layout.fillWidth: true

    SkinLayer {
        tokens: root.tokens
        slotId: "surfaces/settings-row"
        textureOpacity: 0.17
    }

    Column {
        id: rowContent
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2

        RowLayout {
            width: parent.width
            spacing: 12

            Column {
                id: titleColumn
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.alignment: Qt.AlignVCenter
                spacing: 2

                Label {
                    id: titleLabel
                    objectName: root.objectName.length > 0
                        ? root.objectName + "_titleLabel" : ""
                    width: Math.min(implicitWidth, parent.width)
                    text: root.titleText
                    font.family: root.tokens.fontFamily
                    font.pixelSize: 13
                    font.weight: root.titleFontWeight
                    lineHeight: 18
                    lineHeightMode: Text.FixedHeight
                    verticalAlignment: Text.AlignVCenter
                    color: root.tokens.textPrimary
                    wrapMode: root.titleWrap ? Text.Wrap : Text.NoWrap
                    elide: root.titleWrap ? Text.ElideNone : Text.ElideRight
                    HoverHandler { id: titleHover }
                    CompactToolTip {
                        tokens: root.tokens
                        active: titleHover.hovered && titleLabel.truncated
                        text: root.titleText
                    }
                }
            }

            StatusPill {
                objectName: root.objectName.length > 0
                    ? root.objectName + "_stateLabel" : ""
                property string text: root.stateText
                visible: root.statePillVisible && root.stateText.length > 0
                tokens: root.tokens
                label: root.stateText
                ok: root.stateOk
                dotColor: root.stateOk || root.stateNeutral ? "transparent" : root.stateColor
                Layout.alignment: Qt.AlignVCenter
            }

            RowLayout {
                spacing: 4
                Layout.fillWidth: false
                Layout.alignment: Qt.AlignRight | Qt.AlignVCenter

                RowLayout {
                    id: editorRow
                    objectName: root.objectName.length > 0
                        ? root.objectName + "_editorColumn" : ""
                    visible: root.editorColumnVisible
                    spacing: 4
                    Layout.alignment: Qt.AlignVCenter
                }

                RowLayout {
                    id: actionRow
                    objectName: root.objectName.length > 0
                        ? root.objectName + "_actionColumn" : ""
                    visible: children.length > 0
                    spacing: 4
                    Layout.alignment: Qt.AlignVCenter
                }
            }
        }

        Label {
            id: descriptionLabel
            parent: root.descriptionBelowControls ? rowContent : titleColumn
            objectName: root.descriptionObjectName.length > 0
                ? root.descriptionObjectName
                : root.objectName.length > 0
                    ? root.objectName + "_descriptionLabel" : ""
            visible: root.descriptionText.length > 0
            width: parent.width
            text: root.descriptionText
            textFormat: Text.PlainText
            font.family: root.tokens.fontFamily
            font.pixelSize: 12
            lineHeight: 16
            lineHeightMode: Text.FixedHeight
            verticalAlignment: Text.AlignVCenter
            color: root.tokens.textTertiary
            wrapMode: root.descriptionNeverElide ? Text.Wrap : Text.NoWrap
            elide: root.descriptionNeverElide ? Text.ElideNone : Text.ElideRight
            HoverHandler { id: descriptionHover }
            CompactToolTip {
                tokens: root.tokens
                active: descriptionHover.hovered && descriptionLabel.truncated
                text: root.descriptionText
            }
        }
    }

    SettingsRowDivider {
        objectName: root.objectName + "_divider"
        tokens: root.tokens
        visible: root.showDivider
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
    }
}
