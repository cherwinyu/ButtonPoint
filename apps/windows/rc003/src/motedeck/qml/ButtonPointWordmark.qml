import QtQuick

// ButtonPoint 标题字标：小铜印 + 文字，随主题换色，适合标题栏矮高度。
Item {
    id: root

    property real markHeight: 12
    property color color: "#1A1916"
    property alias markSource: mark.source
    property string labelText: "ButtonPoint"
    property real maximumLabelWidth: label.implicitWidth + badgeSpace
    property var artTokens: null
    property bool useTitleArt: false
    readonly property var titleArt: useTitleArt && artTokens ? artTokens.imageAsset("app/title") : ({})
    readonly property bool hasTitleArt: !!titleArt.source
    readonly property bool legacyAsuka: !!titleArt.legacyAsuka
    // Only the final 144 pixels of the old 512×128 title contain the 02 badge.
    readonly property real badgeWidth: Math.round(implicitHeight * 144 / 128)
    readonly property real badgeSpace: legacyAsuka ? badgeWidth + 4 : 0

    implicitHeight: Math.max(Math.round(markHeight * 1.7), hasTitleArt ? 26 : 16)
    implicitWidth: mark.width + 8 + labelArea.width

    Row {
        spacing: 8
        anchors.verticalCenter: parent.verticalCenter

        Image {
            id: mark
            width: root.implicitHeight
            height: root.implicitHeight
            source: (root.legacyAsuka && root.artTokens.imageAsset("app/icon").source) || "assets/brand-mark.svg"
            sourceSize.width: width * 2
            sourceSize.height: height * 2
            smooth: true
            fillMode: Image.PreserveAspectFit
        }

        Item {
            id: labelArea
            width: Math.min(root.maximumLabelWidth, root.hasTitleArt && !root.legacyAsuka
                            ? root.implicitHeight * 4 : label.implicitWidth + root.badgeSpace)
            height: root.implicitHeight

            Text {
                id: label
                anchors.fill: parent
                anchors.rightMargin: badgeClip.visible ? root.badgeSpace : 0
                visible: root.legacyAsuka || !titleTexture.hasTexture
                text: root.legacyAsuka ? "ButtonPoint" : root.labelText
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: root.legacyAsuka ? root.artTokens.textPrimary : root.color
                font.family: Qt.platform.os === "osx" ? "PingFang SC" : "Segoe UI Variable Display"
                font.pixelSize: root.legacyAsuka ? Math.round(root.implicitHeight * 0.625) : Math.round(root.markHeight * 1.7)
                font.weight: root.legacyAsuka ? Font.Bold : Font.DemiBold
                verticalAlignment: Text.AlignVCenter
            }
            Item {
                id: badgeClip
                anchors.right: parent.right
                width: root.legacyAsuka ? root.badgeWidth : parent.width
                height: parent.height
                clip: root.legacyAsuka
                visible: !root.legacyAsuka || parent.width > root.badgeSpace

                SkinLayer {
                    id: titleTexture
                    objectName: "skinTitleArt"
                    anchors.fill: undefined
                    anchors.right: parent.right
                    width: root.legacyAsuka ? root.implicitHeight * 4 : parent.width
                    height: parent.height
                    tokens: root.artTokens
                    slotId: root.useTitleArt && root.artTokens ? "app/title" : ""
                }
            }
        }
    }
}
