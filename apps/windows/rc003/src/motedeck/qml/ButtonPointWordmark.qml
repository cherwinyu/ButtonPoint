import QtQuick

// ButtonPoint 标题字标：小铜印 + 文字，随主题换色，适合标题栏矮高度。
Item {
    id: root

    property real markHeight: 12
    property color color: "#1A1916"
    property alias markSource: mark.source
    property string labelText: "ButtonPoint"
    property real maximumLabelWidth: label.implicitWidth
    property var artTokens: null
    property bool useTitleArt: false
    readonly property bool hasTitleArt: !!(useTitleArt && artTokens && artTokens.imageAsset("app/title").source)

    implicitHeight: Math.max(Math.round(markHeight * 1.7), hasTitleArt ? 26 : 16)
    implicitWidth: mark.width + 8 + labelArea.width

    Row {
        spacing: 8
        anchors.verticalCenter: parent.verticalCenter

        Image {
            id: mark
            width: root.implicitHeight
            height: root.implicitHeight
            source: "assets/brand-mark.svg"
            sourceSize.width: width * 2
            sourceSize.height: height * 2
            smooth: true
            fillMode: Image.PreserveAspectFit
        }

        Item {
            id: labelArea
            width: Math.min(root.maximumLabelWidth, root.hasTitleArt ? root.implicitHeight * 4 : label.implicitWidth)
            height: root.implicitHeight

            Text {
                id: label
                anchors.fill: parent
                visible: !titleTexture.hasTexture
                text: root.labelText
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: root.color
                font.family: Qt.platform.os === "osx" ? "PingFang SC" : "Segoe UI Variable Display"
                font.pixelSize: Math.round(root.markHeight * 1.7)
                font.weight: Font.DemiBold
                verticalAlignment: Text.AlignVCenter
            }
            SkinLayer {
                id: titleTexture
                objectName: "skinTitleArt"
                tokens: root.artTokens
                slotId: root.useTitleArt && root.artTokens ? "app/title" : ""
            }
        }
    }
}
