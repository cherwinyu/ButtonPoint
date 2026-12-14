import QtQuick
import QtQuick.Controls

TextField {
    id: root

    property var tokens

    implicitHeight: tokens ? tokens.controlHeight : 26
    leftPadding: 7
    rightPadding: 7
    topPadding: 0
    bottomPadding: 0
    verticalAlignment: TextInput.AlignVCenter
    color: tokens.textPrimary
    placeholderTextColor: enabled
        ? tokens.readableInk(tokens.disabledText, tokens.textSecondary, tokens.fieldBackground)
        : tokens.disabledText
    selectionColor: tokens.accent
    selectedTextColor: tokens.accentText
    font.family: tokens.fontFamily
    font.pixelSize: tokens.fontSizeControl

    background: Rectangle {
        SkinLayer {
            id: fieldTexture
            tokens: root.tokens
            slotId: "controls/field"
        }

        radius: root.tokens.cornerRadiusControl
        color: root.tokens.fieldBackground
        border.width: root.tokens.hairlineWidth
        border.color: root.activeFocus ? root.tokens.focusColor : root.tokens.border
        Rectangle {
            anchors.fill: parent
            anchors.margins: 3
            visible: fieldTexture.hasTexture
            radius: 3
            color: root.tokens.fieldBackground
        }
    }
}
