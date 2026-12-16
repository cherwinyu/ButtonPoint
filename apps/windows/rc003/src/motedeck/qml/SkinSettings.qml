import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs as QuickDialogs
import QtQuick.Layouts

SectionFrame {
    id: root
    objectName: "skinSettingsSection"
    titleText: words("Appearance and skins", "外观与皮肤")
    verticalPadding: 12
    Layout.fillWidth: true

    readonly property var controller: tokens ? tokens.skinController : null
    property string chosenId: ""
    property string updateId: ""
    property bool managementExpanded: false
    readonly property bool chosenBuiltin: selector.currentIndex >= 0
        && selector.currentIndex < selector.model.length
        && selector.model[selector.currentIndex].builtin === true
    readonly property string appliedIdentity: controller ? controller.currentId : ""
    onAppliedIdentityChanged: {
        chosenId = appliedIdentity
        Qt.callLater(syncChoice)
    }

    function words(en, zh) { return tokens && tokens.uiLanguage === "en" ? en : zh }

    function syncChoice() {
        if (!controller)
            return
        let index = selector.indexOfValue(chosenId)
        if (index < 0)
            index = selector.indexOfValue(controller.currentId)
        selector.currentIndex = index < 0 ? 0 : index
        chosenId = selector.currentValue || ""
    }

    ColumnLayout {
        spacing: 8
        Layout.fillWidth: true

        UiLabel {
            tokens: root.tokens
            Layout.fillWidth: true
            text: root.words("Current skin", "当前皮肤") + " · " + (root.controller ? root.controller.currentName : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.fillWidth: true

            SelectionComboBox {
                id: selector
                objectName: "installedSkinSelector"
                Layout.fillWidth: true
                tokens: root.tokens
                textRole: "name"
                valueRole: "id"
                model: [{ id: "", name: root.words("Default appearance", "默认外观") }].concat(
                    root.controller ? root.controller.installations : []
                )
                onModelChanged: Qt.callLater(root.syncChoice)
                onActivated: function(index) { root.chosenId = valueAt(index) }
            }

            CompactButton {
                tokens: root.tokens
                objectName: "previewSelectedSkin"
                text: root.words("Preview", "预览")
                enabled: root.controller && !root.controller.busy && !root.controller.conflictName
                onClicked: root.controller.previewInstalled(root.chosenId)
            }
            CompactButton {
                tokens: root.tokens
                objectName: "applySelectedSkin"
                text: root.words("Apply", "应用")
                enabled: root.controller && !root.controller.busy
                onClicked: root.controller.applySkin(root.chosenId)
            }


        }

        Flow {
            Layout.fillWidth: true
            spacing: 8

            CompactButton {
                tokens: root.tokens
                text: root.words("Import skin", "导入皮肤")
                enabled: root.controller && !root.controller.busy && !root.controller.conflictName
                onClicked: {
                    root.updateId = ""
                    chooseFile.open()
                }
            }

            // This action keeps the app-owned button style.
            Button {
                objectName: "restoreBuiltInAppearanceButton"
                text: root.words("Restore default", "恢复默认外观")
                enabled: !!root.controller
                onClicked: root.controller.restoreDefault()
            }

            CompactButton {
                tokens: root.tokens
                text: root.managementExpanded ? root.words("Hide management", "收起管理")
                    : root.words("Manage skins", "管理皮肤")
                onClicked: root.managementExpanded = !root.managementExpanded
            }

            CompactButton {
                tokens: root.tokens
                objectName: "openSkinAuthor"
                enabled: root.controller && !root.controller.busy
                text: root.words("Skin Builder", "皮肤制作")
                onClicked: authorDialog.open()
            }
        }

        Flow {
            Layout.fillWidth: true
            spacing: 8
            visible: root.managementExpanded

            CompactButton {
                tokens: root.tokens
                text: root.words("Update", "更新")
                enabled: !root.chosenBuiltin && !!root.chosenId && root.controller && !root.controller.busy && !root.controller.conflictName
                onClicked: {
                    root.updateId = root.chosenId
                    chooseFile.open()
                }
            }

            CompactButton {
                tokens: root.tokens
                text: root.words("Rename", "重命名")
                enabled: !root.chosenBuiltin && !!root.chosenId && root.controller && !root.controller.busy
                onClicked: {
                    renameInput.text = selector.currentText
                    renameDialog.open()
                }
            }

            CompactButton {
                tokens: root.tokens
                text: root.words("Delete", "删除")
                enabled: !root.chosenBuiltin && !!root.chosenId && root.controller && !root.controller.busy
                    && root.chosenId !== root.controller.currentId
                onClicked: deleteDialog.open()
            }
            CompactButton {
                tokens: root.tokens
                text: root.words("Previous version", "恢复上一版本")
                enabled: root.controller && !root.controller.busy && root.controller.canRollback
                onClicked: root.controller.rollback()
            }

            CompactButton {
                tokens: root.tokens
                text: root.words("Save official template", "保存官方模板")
                enabled: root.controller && !root.controller.busy
                onClicked: saveFile.open()
            }

            CompactButton {
                tokens: root.tokens
                text: root.words("Creator guide", "制作说明")
                onClicked: helpDialog.open()
            }
        }

        UiLabel {
            Layout.fillWidth: true
            tokens: root.tokens
            visible: !!text
            objectName: "skinImportStatus"
            color: root.controller && root.controller.hasError ? root.tokens.errorColor : root.tokens.textPrimary
            text: root.controller ? root.controller.status : ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }

        RowLayout {
            visible: root.controller && !!root.controller.conflictName
            Layout.fillWidth: true
            UiLabel {
                Layout.fillWidth: true
                tokens: root.tokens
                text: root.controller ? root.controller.conflictName : ""
                textFormat: Text.PlainText
                elide: Text.ElideRight
            }
            CompactButton {
                tokens: root.tokens
                text: root.words("Replace", "替换已有")
                onClicked: root.controller.acceptImport(true)
            }
            CompactButton {
                tokens: root.tokens
                text: root.words("Save separately", "另存新皮肤")
                onClicked: root.controller.acceptImport(false)
            }
            CompactButton {
                tokens: root.tokens
                text: root.words("Cancel", "取消")
                onClicked: root.controller.cancelImport()
            }
        }

        RowLayout {
            visible: root.controller && root.controller.waiting
            CompactButton {
                tokens: root.tokens
                text: root.words("Cancel pending change", "取消待应用更改")
                onClicked: root.controller.cancelApply()
            }
        }

        CompactButton {
            tokens: root.tokens
            visible: root.controller && !!root.controller.details
            text: root.words("Package details", "查看皮肤包详情")
            onClicked: detailDialog.open()
        }
    }

    SkinAuthorDialog {
        id: authorDialog
        tokens: root.tokens
        controller: root.controller
    }

    SkinPreviewDialog {
        tokens: root.tokens
        controller: root.controller
    }

    QuickDialogs.FileDialog {
        id: chooseFile
        title: root.words("Import a skin", "导入皮肤")
        fileMode: QuickDialogs.FileDialog.OpenFile
        nameFilters: [root.words("ButtonPoint skins (*.zip *.clickpilotskin)", "ButtonPoint 皮肤 (*.zip *.clickpilotskin)"), "All files (*)"]
        onAccepted: root.controller.previewArchive(selectedFile, root.updateId)
    }

    QuickDialogs.FileDialog {
        id: saveFile
        title: root.words("Save ButtonPoint skin template", "保存 ButtonPoint 皮肤模板")
        fileMode: QuickDialogs.FileDialog.SaveFile
        nameFilters: ["ZIP (*.zip)"]
        defaultSuffix: "zip"
        onAccepted: root.controller.saveTemplate(selectedFile)
    }

    SettingsDialog {
        id: deleteDialog
        tokens: root.tokens
        preferredWidth: 470
        title: root.words("Delete the selected skin?", "删除所选皮肤？")
        standardButtons: Dialog.Ok | Dialog.Cancel
        onAccepted: root.controller.deleteSkin(root.chosenId)
    }

    SettingsDialog {
        id: renameDialog
        tokens: root.tokens
        preferredWidth: 470
        title: root.words("Rename skin", "重命名皮肤")
        standardButtons: Dialog.Ok | Dialog.Cancel
        onAccepted: root.controller.renameSkin(root.chosenId, renameInput.text)
        contentItem: CompactTextField {
            id: renameInput
            tokens: root.tokens
            maximumLength: 80
            selectByMouse: true
        }
    }

    SettingsDialog {
        id: helpDialog
        tokens: root.tokens
        preferredWidth: 470
        title: root.words("Create a skin", "制作皮肤")
        standardButtons: Dialog.Ok
        contentItem: UiLabel {
            tokens: root.tokens
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: root.words(
                "Save and extract the official template. Keep each PNG's path and dimensions. Include the app icon, title artwork, taskbar icon and badge under each theme's app folder. The template guide explains the optional title in skin.json. Compress and import the entire ZIP. Use Update for an existing skin, or Restore default at any time.",
                "保存并解压官方模板。替换 PNG 时保留路径和尺寸。应用图标、标题图片、任务栏图标和角标放在对应主题的 app 目录。模板说明中列出了 skin.json 的可选窗口标题。将完整皮肤压缩为 ZIP 后导入。已有皮肤可选择更新，也可随时恢复默认外观。"
            )
        }
    }

    SettingsDialog {
        id: detailDialog
        tokens: root.tokens
        preferredWidth: 470
        title: root.words("Package and artwork details", "皮肤包与素材详情")
        standardButtons: Dialog.Ok
        contentItem: ScrollView {
            implicitHeight: Math.min(370, Overlay.overlay ? Overlay.overlay.height - 140 : 370)
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            UiLabel {
                width: detailDialog.availableWidth - 16
                tokens: root.tokens
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                text: root.controller ? root.controller.details : ""
            }
        }
    }
}
