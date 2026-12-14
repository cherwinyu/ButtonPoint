import QtQuick

Rectangle {
    id: root
    property Item label
    property var tokens
    property color preferredFill: "white"
    property bool requiredForTexture: false

    color: label && tokens ? tokens.contrastPlate(label.color, preferredFill) : preferredFill

    visible: requiredForTexture && label !== null && label.visible
    width: label ? Math.min(label.width, label.implicitWidth) + 6 : 0
    height: label ? Math.min(parent.height, label.implicitHeight + 2) : 0
    anchors.left: label ? label.left : undefined
    anchors.leftMargin: -3
    anchors.verticalCenter: label ? label.verticalCenter : undefined
    radius: 3
    z: -1
}
