import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SettingsDialog {
    id: dialog
    objectName: "skinPreviewDialog"
    property var controller
    readonly property alias samples: previewSamples
    readonly property var model: controller ? controller.preview : null
    function words(en, zh) { return tokens && tokens.uiLanguage === "en" ? en : zh }
    title: words("Skin preview", "皮肤预览")
    preferredWidth: 720
    standardButtons: Dialog.Close
    onClosed: if (controller) controller.closePreview()

    onModelChanged: {
        if (model && !visible) open()
        else if (!model && visible) close()
    }

    contentItem: ScrollView {
        implicitHeight: Math.min(contentHeight, Overlay.overlay ? Overlay.overlay.height - 150 : 460)
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

        ColumnLayout {
            width: parent.width
            property bool isolatedSkinPreview: true
            spacing: 10

            UiLabel {
                tokens: dialog.tokens
                Layout.fillWidth: true
                text: dialog.model ? dialog.model.name : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }

            UiLabel {
                tokens: dialog.tokens
                Layout.fillWidth: true
                text: dialog.words("Sample controls. The preview does not send input.", "控件演示。预览不会发送输入。")
                wrapMode: Text.Wrap
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Repeater {
                    id: previewSamples
                    model: dialog.visible && dialog.model ? 2 : 0
                    delegate: Rectangle {
                        id: panel
                        required property int index
                        readonly property var appearanceTokens: appearance
                        objectName: index === 0 ? "skinPreviewLight" : "skinPreviewDark"
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        Layout.preferredHeight: contents.implicitHeight + 24
                        radius: appearance.cornerRadiusCard
                        color: appearance.background
                        border.width: 1
                        border.color: appearance.borderStrong

                        Tokens {
                            id: appearance
                            objectName: panel.index === 0 ? "skinPreviewLightTokens" : "skinPreviewDarkTokens"
                            previewMode: true
                            previewSkin: dialog.model
                            previewDark: panel.index === 1
                            previewLanguage: dialog.tokens.uiLanguage
                        }
                        SkinLayer {
                            anchors.margins: 1
                            tokens: appearance
                            slotId: "surfaces/window-bg"
                            textureOpacity: 0.19
                        }
                        ColumnLayout {
                            id: contents
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 5
                            UiLabel {
                                tokens: appearance
                                Layout.fillWidth: true
                                text: panel.index === 0 ? dialog.words("Light", "浅色") : dialog.words("Dark", "深色")
                            }
                            Item {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 42
                                SkinLayer {
                                    tokens: appearance
                                    slotId: "surfaces/titlebar"
                                    textureOpacity: 0.3
                                }
                                ButtonPointWordmark {
                                    anchors.left: parent.left
                                    anchors.verticalCenter: parent.verticalCenter
                                    maximumLabelWidth: parent.width - 38
                                    labelText: dialog.model && dialog.model.windowTitle ? dialog.model.windowTitle : "ButtonPoint"
                                    color: appearance.textPrimary
                                    artTokens: appearance
                                    useTitleArt: true
                                }
                            }
                            SectionFrame {
                                tokens: appearance
                                titleText: dialog.words("Settings", "设置")
                                SettingRow {
                                    tokens: appearance
                                    Layout.fillWidth: true
                                    titleText: dialog.words("Sample setting", "设置示例")
                                    CompactButton {
                                        tokens: appearance
                                        focusPolicy: Qt.NoFocus
                                        text: dialog.words("Open", "打开")
                                    }
                                }
                            }
                        }
                    }
                }
            }

            UiLabel {
                tokens: dialog.tokens
                Layout.fillWidth: true
                text: dialog.model ? dialog.model.details : ""
                visible: text.length > 0
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }

            CompactButton {
                tokens: dialog.tokens
                objectName: "confirmSkinPreview"
                visible: !!dialog.model && dialog.model.actionKind.length > 0
                enabled: dialog.controller && !dialog.controller.busy
                text: dialog.model && dialog.model.actionKind === "import"
                    ? dialog.words("Import and apply", "导入并应用") : dialog.words("Apply", "应用")
                onClicked: dialog.controller.confirmPreview()
            }
        }
    }
}
