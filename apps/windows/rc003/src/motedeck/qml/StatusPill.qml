import QtQuick
import QtQuick.Controls

// 稿里的 .pill：高 22，padding 0 9，12px / 500。
//   默认：inset 底、text2 字、currentColor 圆点（.7）
//   ok：ok-soft 底、ok-text 字、ok 圆点 + 3px ok-soft 光环
//   onHero：深色主卡上的 ok 变体
Rectangle {
    id: root

    property var tokens
    property string label: ""
    property bool ok: false
    property bool severe: false
    property bool onHero: false
    property bool protectText: false
    // 兼容旧接口：错误等状态用自定义圆点色
    property color dotColor: "transparent"
    property bool quiet: false

    readonly property color textColor: onHero
        ? (ok ? "#86efac" : "#d4d4d4")
        : ok ? tokens.successText : tokens.textSecondary
    readonly property color dot: dotColor.a > 0 ? dotColor
        : onHero ? (ok ? "#4ade80" : "#d4d4d4")
            : ok ? tokens.successColor : textColor
    readonly property color softColor: onHero
        ? (ok ? Qt.rgba(74 / 255, 222 / 255, 128 / 255, 0.14) : Qt.rgba(1, 1, 1, 0.10))
        : ok ? tokens.successSoft : tokens.surfaceMuted

    implicitHeight: 22
    implicitWidth: row.implicitWidth + 18
    radius: height / 2
    color: quiet ? "transparent" : softColor

    Row {
        id: row
        anchors.centerIn: parent
        spacing: 6

        Item {
            id: mark
            width: 14
            height: 14
            readonly property color fill: root.ok ? root.tokens.successColor
                : root.severe ? root.tokens.errorColor : root.tokens.warningColor
            readonly property color ink: !root.ok && root.severe && !root.tokens.darkMode
                ? root.tokens.sidebarText : root.tokens.sidebarAccentText
            anchors.verticalCenter: parent.verticalCenter
            Accessible.role: Accessible.Graphic
            Accessible.name: root.ok
                ? qsTr("已连接")
                : (root.severe ? qsTr("故障") : qsTr("未连接"))

            Rectangle {
                anchors.fill: parent
                radius: width / 2
                color: mark.fill
            }
            // 勾、横杠、叹号用形状区分，不只靠颜色。
            Rectangle {
                visible: root.ok
                width: 7
                height: 2
                rotation: 40
                x: 3
                y: 7
                color: mark.ink
            }
            Rectangle {
                visible: root.ok
                width: 4
                height: 2
                rotation: -50
                x: 2
                y: 8
                color: mark.ink
            }
            Rectangle {
                visible: !root.ok && !root.severe
                anchors.centerIn: parent
                width: 8
                height: 2
                radius: 1
                color: mark.ink
            }
            Rectangle {
                visible: root.severe
                anchors.horizontalCenter: parent.horizontalCenter
                y: 2
                width: 2
                height: 6
                radius: 1
                color: mark.ink
            }
            Rectangle {
                visible: root.severe
                anchors.horizontalCenter: parent.horizontalCenter
                y: 10
                width: 2
                height: 2
                radius: 1
                color: mark.ink
            }
        }
        Label {
            id: caption
            SkinTextPlate {
                label: caption
                tokens: root.tokens
                requiredForTexture: root.protectText
                preferredFill: "#262626"
            }
            text: root.label
            font.family: root.tokens.fontFamily
            font.pixelSize: 12
            font.weight: Font.Medium
            color: root.textColor
            anchors.verticalCenter: parent.verticalCenter
        }
    }
}
