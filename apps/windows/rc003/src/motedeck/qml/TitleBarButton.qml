import QtQuick
import QtQuick.Controls

// 标题栏右上角的窗口按钮（最小化 / 最大化 / 关闭）：40×32，圆角 8，16px 线条图标。
AbstractButton {
    id: root
    property var tokens
    property string kind: "minimize"

    implicitWidth: 40
    implicitHeight: 32
    hoverEnabled: true
    padding: 0
    leftInset: 0
    rightInset: 0
    topInset: 0
    bottomInset: 0

    readonly property bool isClose: kind === "close"

    background: Rectangle {
        SkinLayer {
            tokens: root.tokens
            slotId: "controls/window-button-" + (root.down ? "pressed" : root.hovered ? "hover" : "normal")
            textureOpacity: 0.75
        }

        radius: 8
        color: root.isClose && root.hovered
            ? "#c42b1c"
            : root.pressed ? root.tokens.borderStrong
                : root.hovered ? root.tokens.hover
                    : "transparent"
        Behavior on color { ColorAnimation { duration: 80 } }
    }

    contentItem: Item {
        implicitWidth: 40
        implicitHeight: 32

        Rectangle {
            anchors.centerIn: parent
            width: 22
            height: 22
            radius: 4
            visible: root.tokens.hasCustomSkin
            color: visible ? root.tokens.contrastPlate(chromeGlyph.color, root.tokens.surface) : "transparent"
        }

        SvgIcon {
            id: chromeGlyph
            anchors.centerIn: parent
            keepProgramGlyph: true
            size: 16
            name: root.kind === "minimize" ? "min"
                : root.kind === "maximize" ? "max"
                    : root.kind === "restore" ? "restore" : "close"
            skinTokens: root.tokens
            color: root.isClose && root.hovered ? "#ffffff" : root.tokens.textSecondary
        }
    }
}
