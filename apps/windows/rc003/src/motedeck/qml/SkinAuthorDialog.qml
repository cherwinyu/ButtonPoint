import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs as QuickDialogs
import QtQuick.Layouts

SettingsDialog {
    id: dialog
    objectName: "skinAuthorDialog"
    property var controller
    property url workspace
    property url archiveSource
    property bool showFileResults: false
    function words(en, zh) { return tokens && tokens.uiLanguage === "en" ? en : zh }
    title: words("Skin Builder", "皮肤制作")
    preferredWidth: 620
    standardButtons: Dialog.Close

    function templateOptions() {
        const metadata = {}
        const fields = {name: skinName, author: author, version: version, description: description, source: source}
        for (const key in fields) {
            const value = fields[key].text.trim()
            if (value.length)
                metadata[key] = value
        }
        return {
            metadata: metadata,
            platform: ["dual", "windows", "android"][platform.currentIndex],
            theme: ["both", "light", "dark"][theme.currentIndex],
            variant: variant.currentIndex === 0 ? "basic" : "complete",
            example: example.currentIndex === 0 ? "" : "eva08",
            windowTitle: windowTitle.enabled ? windowTitle.text.trim() : "",
            editorial: editorial.enabled && editorial.checked
        }
    }

    contentItem: ScrollView {
        implicitHeight: Math.min(535, Overlay.overlay ? Overlay.overlay.height - 135 : 535)
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

        ColumnLayout {
            width: parent.width
            spacing: 8
            UiLabel {
                tokens: dialog.tokens
                Layout.fillWidth: true
                text: dialog.words(
                    "Export a template, extract it, then replace the PNGs in your editor. Use guides/slots.tsv to find each image.",
                    "导出并解压模板，再用图片编辑器替换 PNG。可在 guides/slots.tsv 中查找素材路径和尺寸。")
                wrapMode: Text.Wrap
            }
            GridLayout {
                Layout.fillWidth: true
                columns: 2
                TextField {
                    id: skinName
                    Layout.fillWidth: true
                    placeholderText: dialog.words("Package name", "皮肤包名称")
                    Accessible.name: placeholderText
                }
                TextField {
                    id: author
                    Layout.fillWidth: true
                    placeholderText: dialog.words("Author", "作者")
                    Accessible.name: placeholderText
                }
                TextField {
                    id: version
                    Layout.fillWidth: true
                    placeholderText: dialog.words("Version", "版本")
                    Accessible.name: placeholderText
                }
                TextField {
                    id: source
                    Layout.fillWidth: true
                    placeholderText: dialog.words("Artwork source", "素材来源")
                    Accessible.name: placeholderText
                }
                TextField {
                    id: description
                    Layout.columnSpan: 2
                    Layout.fillWidth: true
                    placeholderText: dialog.words("Description", "简介")
                    Accessible.name: placeholderText
                }
                SelectionComboBox {
                    id: platform
                    tokens: dialog.tokens
                    objectName: "authorPlatformSelector"
                    Layout.fillWidth: true
                    Accessible.name: dialog.words("Platform", "平台")
                    model: [dialog.words("Both platforms", "双端"), "Windows", "Android"]
                }
                SelectionComboBox {
                    id: theme
                    tokens: dialog.tokens
                    Layout.fillWidth: true
                    Accessible.name: dialog.words("Theme", "主题")
                    model: [dialog.words("Both themes", "双主题"), dialog.words("Light", "浅色"), dialog.words("Dark", "深色")]
                }
                SelectionComboBox {
                    id: variant
                    tokens: dialog.tokens
                    Layout.fillWidth: true
                    Accessible.name: dialog.words("Template size", "模板范围")
                    model: [dialog.words("Basic", "基础"), dialog.words("Complete", "完整")]
                    enabled: example.currentIndex === 0
                }
                SelectionComboBox {
                    id: example
                    tokens: dialog.tokens
                    Layout.fillWidth: true
                    Accessible.name: dialog.words("Starting template", "制作起点")
                    model: dialog.controller && dialog.controller.hasExampleTemplate
                           ? [dialog.words("Default appearance", "默认外观"), "EVA 08"]
                           : [dialog.words("Default appearance", "默认外观")]
                }
                TextField {
                    id: windowTitle
                    Layout.fillWidth: true
                    enabled: platform.currentIndex !== 2
                    placeholderText: dialog.words("Windows title", "Windows 窗口标题")
                    Accessible.name: placeholderText
                }
                CheckBox {
                    id: editorial
                    enabled: windowTitle.enabled
                    text: dialog.words("Editorial device page", "设备页刊物样式")
                }
            }
            CompactButton {
                tokens: dialog.tokens
                enabled: dialog.controller && !dialog.controller.busy
                text: dialog.words("Export template ZIP", "导出模板 ZIP")
                onClicked: exportTemplate.open()
            }
            UiLabel {
                tokens: dialog.tokens
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
                textFormat: Text.PlainText
                text: dialog.workspace.toString()
                visible: text.length > 0
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                CompactButton {
                    tokens: dialog.tokens
                    text: dialog.words("Preview folder", "预览素材目录")
                    enabled: dialog.controller && !dialog.controller.busy && dialog.workspace.toString().length > 0
                    onClicked: dialog.controller.previewAuthorSource(dialog.workspace)
                }
                CompactButton {
                    tokens: dialog.tokens
                    text: dialog.words("Choose and validate folder", "选择并校验素材目录")
                    enabled: dialog.controller && !dialog.controller.busy
                    onClicked: chooseFolder.open()
                }
                CompactButton {
                    tokens: dialog.tokens
                    text: dialog.words("Choose and validate ZIP", "选择并校验 ZIP")
                    enabled: dialog.controller && !dialog.controller.busy
                    onClicked: chooseArchive.open()
                }
                CompactButton {
                    tokens: dialog.tokens
                    text: dialog.words("Build ZIP", "打包 ZIP")
                    enabled: dialog.controller && !dialog.controller.busy && dialog.workspace.toString().length > 0
                    onClicked: buildZip.open()
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                visible: dialog.archiveSource.toString().length > 0
                UiLabel {
                    tokens: dialog.tokens
                    Layout.fillWidth: true
                    text: dialog.words("To edit the selected ZIP, fill the form and choose what to replace. Empty fields in a replaced group are cleared.",
                                       "编辑所选 ZIP 时，填写上方表单并选择要替换的资料。勾选替换的分组内，空字段将被清除。")
                    wrapMode: Text.Wrap
                }
                CheckBox {
                    id: replaceMetadata
                    text: dialog.words("Replace skin information", "替换皮肤信息")
                }
                CheckBox {
                    id: replaceWindows
                    text: dialog.words("Replace Windows title and layout", "替换 Windows 标题和版式")
                }
                CompactButton {
                    tokens: dialog.tokens
                    text: dialog.words("Save edited ZIP", "保存编辑后的 ZIP")
                    enabled: dialog.controller && !dialog.controller.busy && (replaceMetadata.checked || replaceWindows.checked)
                    onClicked: saveEditedZip.open()
                }
            }
            UiLabel {
                tokens: dialog.tokens
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
                textFormat: Text.PlainText
                text: dialog.controller ? (dialog.controller.hasError ? dialog.controller.status : dialog.controller.authorResult) : ""
                visible: text.length > 0
            }
            CompactButton {
                tokens: dialog.tokens
                visible: dialog.controller ? dialog.controller.authorDetails.length > 0 : false
                text: dialog.showFileResults ? dialog.words("Hide file results", "隐藏逐文件结果")
                                             : dialog.words("Show file results", "查看逐文件结果")
                onClicked: dialog.showFileResults = !dialog.showFileResults
            }
            UiLabel {
                tokens: dialog.tokens
                Layout.fillWidth: true
                visible: dialog.showFileResults && text.length > 0
                text: dialog.controller ? dialog.controller.authorDetails : ""
                textFormat: Text.PlainText
                wrapMode: Text.WrapAnywhere
            }
        }
    }
    QuickDialogs.FolderDialog {
        id: chooseFolder
        title: dialog.words("Open the extracted skin folder", "打开解压后的皮肤目录")
        onAccepted: {
            dialog.workspace = selectedFolder
            dialog.controller.inspectAuthorSource(selectedFolder)
        }
    }
    QuickDialogs.FileDialog {
        id: chooseArchive
        title: dialog.words("Validate a skin", "校验皮肤")
        nameFilters: ["ButtonPoint (*.clickpilotskin *.zip)"]
        onAccepted: {
            dialog.archiveSource = selectedFile
            replaceMetadata.checked = false
            replaceWindows.checked = false
            dialog.controller.inspectAuthorSource(selectedFile)
        }
    }
    QuickDialogs.FileDialog {
        id: exportTemplate
        title: dialog.words("Save a new template", "保存新模板")
        fileMode: QuickDialogs.FileDialog.SaveFile
        defaultSuffix: "zip"
        nameFilters: ["ZIP (*.zip)"]
        onAccepted: dialog.controller.exportAuthorTemplate(selectedFile, dialog.templateOptions())
    }
    QuickDialogs.FileDialog {
        id: buildZip
        title: dialog.words("Save a new skin package", "保存新皮肤包")
        fileMode: QuickDialogs.FileDialog.SaveFile
        defaultSuffix: "zip"
        nameFilters: ["ZIP (*.zip)"]
        onAccepted: dialog.controller.buildAuthorSource(dialog.workspace, selectedFile)
    }
    QuickDialogs.FileDialog {
        id: saveEditedZip
        title: dialog.words("Save the edited skin as a new ZIP", "将编辑后的皮肤另存为 ZIP")
        fileMode: QuickDialogs.FileDialog.SaveFile
        defaultSuffix: "zip"
        nameFilters: ["ZIP (*.zip)"]
        onAccepted: {
            const options = dialog.templateOptions()
            options.replaceMetadata = replaceMetadata.checked
            options.replaceWindows = replaceWindows.checked
            dialog.controller.editAuthorArchive(dialog.archiveSource, selectedFile, options)
        }
    }
}
