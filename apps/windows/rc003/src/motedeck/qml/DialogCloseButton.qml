import QtQuick
import QtQuick.Controls

ToolButton {
    id: root

    property var tokens
    signal closeRequested()

    implicitWidth: 28
    implicitHeight: 28
    hoverEnabled: true

    contentItem: Item {
        Rectangle {
            anchors.centerIn: parent
            width: 20
            height: 20
            radius: 4
            visible: root.tokens.hasCustomSkin
            color: visible ? root.tokens.contrastPlate(closeGlyph.color, root.tokens.surface) : "transparent"
        }

        SkinLayer {
            anchors.fill: undefined
            anchors.centerIn: parent
            width: 14
            height: 14
            tokens: root.tokens
            slotId: "icons/close"
            textureOpacity: 0.23
        }
        IconGlyph {
            id: closeGlyph
            anchors.centerIn: parent
            tokens: root.tokens
            glyph: "\uE711"
            glyphSize: 13
            color: root.hovered ? root.tokens.textPrimary : root.tokens.textSecondary
        }
    }

    background: Rectangle {
        SkinLayer {
            tokens: root.tokens
            slotId: "controls/window-button-" + (root.down ? "pressed" : root.hovered ? "hover" : "normal")
        }

        radius: root.tokens.cornerRadiusControl
        color: root.hovered ? root.tokens.surfaceMuted : "transparent"
    }

    onClicked: closeRequested()
    Accessible.name: qsTr("关闭")
}
