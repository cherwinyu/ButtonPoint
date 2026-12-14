import QtQuick
import QtQuick.Controls

// 左侧导航项：文字左对齐、大字。选中竖条见 main.qml navigationIndicator。
AbstractButton {
    id: root

    property var tokens
    property string iconName: ""

    checkable: false
    hoverEnabled: true
    implicitWidth: tokens.navigationWidth
    implicitHeight: tokens.navigationItemHeight
    padding: 0
    leftInset: 0
    rightInset: 0
    topInset: 0
    bottomInset: 0

    readonly property color ink: checked ? tokens.sidebarAccentText : tokens.sidebarText

    contentItem: Item {
        Row {
            anchors.left: parent.left
            anchors.leftMargin: 22
            anchors.verticalCenter: parent.verticalCenter
            spacing: 10

            SvgIcon {
                id: navIcon
                anchors.verticalCenter: parent.verticalCenter
                name: root.iconName
                size: 18
                texturedHost: navTexture.hasTexture
                background: root.checked ? root.tokens.sidebarAccent : root.tokens.sidebar
                color: root.ink
            }
            Label {
                id: navLabel
                SkinTextPlate {
                    label: navLabel
                    requiredForTexture: navTexture.hasTexture
                    tokens: root.tokens
                    preferredFill: root.checked ? root.tokens.sidebarAccent : root.tokens.sidebar
                }
                anchors.verticalCenter: parent.verticalCenter
                text: root.text
                color: root.ink
                font.family: root.tokens.fontFamily
                font.pixelSize: 16
                font.weight: root.checked ? Font.DemiBold : Font.Medium
                horizontalAlignment: Text.AlignLeft
                verticalAlignment: Text.AlignVCenter
            }
        }
    }

    background: Rectangle {
        SkinLayer {
            id: navTexture
            tokens: root.tokens
            slotId: "navigation/item-" + (root.checked ? "selected" : root.hovered ? "hover" : "normal")
        }

        objectName: root.objectName + "_background"
        radius: 0
        x: 0
        y: 0
        width: parent.width
        height: parent.height
        color: root.checked ? root.tokens.sidebarAccent : (root.hovered ? root.tokens.sidebarHover : "transparent")
    }

    // 选中竖条由 main.qml 中共享的 navigationIndicator 绘制（可在各项间滑动）；
    // 这里只负责新选中图标的描线动画。
    onCheckedChanged: if (checked) drawAnimation.restart()

    NumberAnimation {
        id: drawAnimation
        target: navIcon
        property: "drawProgress"
        from: 0
        to: 1
        duration: 520
        easing.type: Easing.InOutCubic
    }
}
