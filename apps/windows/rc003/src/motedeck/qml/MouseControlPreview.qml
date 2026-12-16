import QtQuick
import QtQuick.Window

// Offscreen preview shell for the private mouse-control page. Not a product window.
Window {
    id: window
    width: 1100
    height: 1280
    visible: true
    title: "ButtonPoint"
    color: tokens.background
    SkinLayer {
        tokens: tokens
        slotId: "surfaces/preview"
        textureOpacity: 0.26
    }


    Tokens {
        id: tokens
    }

    Row {
        anchors.fill: parent

        Rectangle {
            width: tokens.navigationWidth
            height: parent.height
            color: tokens.sidebar

            Column {
                anchors.top: parent.top
                anchors.topMargin: 64
                width: parent.width
                spacing: 4

                NavButton {
                    tokens: tokens
                    text: "设备"
                    iconName: "link"
                    width: parent.width
                }
                NavButton {
                    tokens: tokens
                    text: "按键"
                    iconName: "keys"
                    width: parent.width
                }
                NavButton {
                    tokens: tokens
                    text: "语音"
                    iconName: "mic"
                    width: parent.width
                }
                NavButton {
                    objectName: "previewMouseTab"
                    tokens: tokens
                    text: "鼠标控制"
                    iconName: "mouse"
                    checked: true
                    width: parent.width
                }
            }
        }

        MouseControlPage {
            width: window.width - tokens.navigationWidth
            height: window.height
            tokens: tokens
        }
    }
}
