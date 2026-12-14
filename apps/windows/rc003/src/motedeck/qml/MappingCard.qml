import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Shapes

// 300×56 卡片：键帽、手势格，按键总览另有单键间隔输入框。
AbstractButton {
    id: root

    property var tokens
    property string cardId: ""
    property string buttonName: ""
    property real keyLabelWidth: 36
    property var effectiveMapping: ({})
    property bool selected: false
    property bool voiceAction: false
    // 物理语音键：点按标签用「点按」，三栏都展示。editor_mic 是编辑抽屉里的同一颗键。
    readonly property bool voiceMicButton: cardId === "mic" || cardId.endsWith("_mic")
    readonly property bool mouseSim: effectiveMapping.mouseSim === true
    property bool exposeObjectNames: true
    property bool showDelay: false
    property bool delayReadOnly: false
    property int delayMs: 0
    property bool delayUsesDefault: true
    property bool delayApplies: true
    property int delayMinMs: 0
    property int delayMaxMs: 500
    // 放在右侧面板里当手势选择器时打开：点某个格就切到那个手势。
    property bool selectableGestures: false
    property string activeGesture: "single_click"
    signal gesturePicked(string gesture)
    signal delayCommit(int value)
    signal delayReset()

    hoverEnabled: true
    implicitWidth: 300
    implicitHeight: 56
    leftPadding: 8
    rightPadding: 8
    topPadding: 0
    bottomPadding: 0
    objectName: exposeObjectNames ? "editMapping_" + cardId : ""
    Accessible.name: qsTr("%1 按键映射").arg(qsTr(buttonName))

    function displayBinding(text) {
        const shortcuts = {
            "Escape": "Esc",
            "Return": "Enter",
            "回车": "Enter",
            "Delete": "Del",
            "Delete（退格）": "Del",
            "退格": "Del",
            "方向上": "↑",
            "方向下": "↓",
            "方向左": "←",
            "方向右": "→",
            "系统音量 +": "Vol +",
            "系统音量 −": "Vol -"
        }
        if (shortcuts[text])
            return shortcuts[text]
        return text ? qsTr(text).replace(/\s*\+\s*/g, " + ") : ""
    }

    // 用等宽字体显示单键和组合键，英文动作名称仍可换行。
    function isKeyCode(text) {
        return /^[A-Za-z0-9+\-]+$/.test(text)
            || /^[A-Za-z0-9\-]+(?: \+ [A-Za-z0-9\-]+)+$/.test(text)
    }

    component ValueBlock: Item {
        id: block
        property string text: ""
        property bool empty: false
        property bool mono: false
        property bool active: false
        property bool wrap: false
        property string labelObjectName: ""
        property string accessibleText: ""
        property alias label: valueLabel
        readonly property bool keyChord: block.mono && block.text.includes(" + ")
        readonly property bool multiline: block.wrap
            || (!block.empty && (!block.mono || block.keyChord)
                && valueMetrics.advanceWidth > valueLabel.width)
        readonly property bool wrappedChord: block.multiline && block.keyChord

        Layout.fillWidth: true
        implicitHeight: block.multiline ? valueLabel.maximumLineCount * valueLabel.lineHeight + 2 : 24
        Layout.preferredHeight: implicitHeight

        TextMetrics {
            id: valueMetrics
            font: valueLabel.font
            text: block.text
        }

        Rectangle {
            anchors.fill: parent
            visible: !block.empty
            radius: 7
            color: block.active
                ? root.tokens.accentSoft
                : root.selected ? root.tokens.surface : root.tokens.surfaceMuted
            border.width: block.active || root.selected
                ? root.tokens.hairlineWidth : 0
            border.color: block.active ? root.tokens.accent : root.tokens.accentLine
        }

        Shape {
            anchors.fill: parent
            visible: block.empty
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeColor: root.tokens.borderStrong
                strokeWidth: root.tokens.hairlineWidth
                strokeStyle: ShapePath.DashLine
                dashPattern: [3, 2]
                fillColor: "transparent"
                PathRectangle {
                    x: 0.5
                    y: 0.5
                    width: block.width - 1
                    height: block.height - 1
                    radius: 6.5
                }
            }
        }

        UiLabel {
            id: valueLabel
            objectName: block.labelObjectName
            anchors.fill: parent
            anchors.leftMargin: 4
            anchors.rightMargin: 4
            tokens: root.tokens
            kind: bodyKind
            text: block.text
            Accessible.name: block.accessibleText
            color: block.empty ? root.tokens.textTertiary : root.tokens.textPrimary
            font.family: block.mono ? root.tokens.fontFamilyMono : root.tokens.fontFamily
            font.pixelSize: root.tokens.fontSizeMappingKey
            font.weight: block.empty ? Font.Normal : Font.Medium
            wrapMode: block.multiline ? Text.Wrap : Text.NoWrap
            maximumLineCount: block.wrappedChord ? 3 : block.multiline ? 2 : 1
            lineHeightMode: block.multiline ? Text.FixedHeight : Text.ProportionalHeight
            lineHeight: block.wrap ? 15 : block.wrappedChord ? 12 : block.multiline ? 14 : 1.0
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
    }

    component GestureCell: ColumnLayout {
        id: cell
        property string gestureId: ""
        property string gestureLabel: ""
        property string bindingText: ""
        property string noteText: ""
        property string valueObjectName: ""
        readonly property bool active:
            root.selectableGestures && root.activeGesture === cell.gestureId
        readonly property bool empty:
            !bindingText || bindingText.trim().length === 0
            || bindingText.trim() === "未设置"
        readonly property bool usingNote:
            !empty && noteText && noteText.trim().length > 0
            && noteText.trim() !== "未命名"
        readonly property string shownText: empty
            ? qsTr("未设置")
            : usingNote
                ? noteText.trim() : root.displayBinding(bindingText.trim())

        Layout.fillWidth: true
        Layout.preferredWidth: 1
        Layout.alignment: Qt.AlignVCenter
        spacing: 2
        // 面板里没选中的手势格淡一些；鼠标拂过时提亮，引导点击切换。
        opacity: !root.selectableGestures || cell.active
            ? 1.0 : (cellHover.hovered ? 0.85 : 0.45)
        Behavior on opacity { NumberAnimation { duration: 120 } }

        // 面板里当手势开关用：点这个格就是把动作写给这个手势。
        TapHandler {
            enabled: root.selectableGestures
            onTapped: root.gesturePicked(cell.gestureId)
        }
        HoverHandler {
            id: cellHover
            enabled: root.selectableGestures
            cursorShape: Qt.PointingHandCursor
        }

        UiLabel {
            id: gestureTitle
            tokens: root.tokens
            kind: noteKind
            Layout.fillWidth: true
            Layout.preferredHeight: 14
            text: cell.gestureLabel
            color: cell.active ? root.tokens.accent : root.tokens.textTertiary
            font.pixelSize: root.tokens.fontSizeSmall
            font.weight: Font.Normal
            lineHeight: 1.0
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            HoverHandler { id: gestureHover }
            CompactToolTip {
                tokens: root.tokens
                active: (gestureHover.hovered || valueHover.hovered) && !cell.empty
                    && (root.mouseSim || cell.usingNote || valueBlock.label.truncated)
                text: {
                    return cell.usingNote
                        ? cell.noteText.trim() + " · " + cell.bindingText.trim()
                        : cell.bindingText.trim()
                }
            }
        }

        ValueBlock {
            id: valueBlock
            text: cell.shownText
            empty: cell.empty
            mono: !cell.empty && !cell.usingNote && root.isKeyCode(cell.shownText)
            wrap: root.mouseSim
            active: cell.active
            labelObjectName: cell.valueObjectName
            accessibleText: cell.usingNote
                ? cell.noteText.trim() + " · " + cell.bindingText.trim()
                : cell.empty ? cell.shownText : cell.bindingText.trim()
            HoverHandler { id: valueHover }
        }
    }

    component VoicePausedCell: ColumnLayout {
        Layout.fillWidth: true
        Layout.preferredWidth: 2
        Layout.columnSpan: 2
        Layout.alignment: Qt.AlignVCenter
        spacing: 2

        UiLabel {
            tokens: root.tokens
            kind: noteKind
            Layout.fillWidth: true
            Layout.preferredHeight: 14
            text: qsTr("双击 / 长按")
            color: root.tokens.textTertiary
            font.pixelSize: root.tokens.fontSizeSmall
            lineHeight: 1.0
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        ValueBlock {
            text: qsTr("语音模式下暂停")
            empty: false
            labelObjectName: root.exposeObjectNames
                ? "mappingVoicePausedText_" + root.cardId : ""
        }
    }

    background: Rectangle {
        readonly property bool ownsPlate: root.tokens.ownsPlate(
            "mapping/card-" + (root.selected ? "selected" : root.hovered ? "hover" : "normal"))
        SkinLayer {
            tokens: root.tokens
            slotId: "mapping/card-" + (root.selected ? "selected" : root.hovered ? "hover" : "normal")
            textureOpacity: parent.ownsPlate ? 1 : 0.3
        }

        radius: root.tokens.cornerRadiusCard
        color: ownsPlate ? "transparent" : root.selected ? root.tokens.accentSoft : root.tokens.surface
        border.width: ownsPlate ? 0 : root.tokens.hairlineWidth
        border.color: root.selected
            ? root.tokens.accent
            : root.hovered
                ? root.tokens.borderStrong : root.tokens.cardBorder

        // 选中外圈：0 0 0 4px halo
        Rectangle {
            visible: root.selected
            anchors.fill: parent
            anchors.margins: -4
            z: -1
            radius: parent.radius + 4
            color: "transparent"
            border.width: 4
            border.color: root.tokens.halo
        }
    }

    contentItem: GridLayout {
        columns: root.showDelay ? 5 : 4
        columnSpacing: 6
        rowSpacing: 0

        // 键帽 .k：36×36，圆角 10，底边 2px
        Rectangle {
            Layout.preferredWidth: 36
            Layout.preferredHeight: 36
            Layout.alignment: Qt.AlignVCenter
            readonly property bool ownsPlate: !root.selected && root.tokens.ownsPlate("mapping/keycap")
            radius: 10
            color: ownsPlate ? "transparent" : root.selected ? root.tokens.accent : root.tokens.borderStrong
            Rectangle {
                anchors.fill: parent
                anchors.bottomMargin: 2
                radius: 10
                visible: !parent.ownsPlate
                color: root.selected ? root.tokens.accent : root.tokens.surfaceMuted
                border.width: root.tokens.hairlineWidth
                border.color: root.selected ? root.tokens.accent : root.tokens.line
            }

            SkinLayer {
                tokens: root.tokens
                slotId: "mapping/keycap"
                textureOpacity: parent.ownsPlate ? 1 : 0.24
            }

            MappingKeyLabel {
                objectName: root.exposeObjectNames ? "mappingKeyCell_" + root.cardId : ""
                tokens: root.tokens
                anchors.fill: parent
                anchors.bottomMargin: 2
                text: qsTr(root.buttonName)
                color: root.selected ? root.tokens.accentText : root.tokens.textPrimary
                Accessible.name: text
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }
        }

        GestureCell {
            objectName: root.exposeObjectNames ? "mappingSingleCell_" + root.cardId : ""
            gestureId: "single_click"
            gestureLabel: root.voiceMicButton ? qsTr("点按") : qsTr("单击")
            bindingText: root.effectiveMapping.singleText || ""
            noteText: root.effectiveMapping.singleNote || ""
            valueObjectName: root.exposeObjectNames
                ? "mappingSinglePrimaryText_" + root.cardId : ""
        }

        GestureCell {
            objectName: root.exposeObjectNames ? "mappingDoubleCell_" + root.cardId : ""
            visible: !root.voiceAction || root.voiceMicButton
            gestureId: "double_click"
            gestureLabel: root.voiceMicButton ? qsTr("双击（非语音）") : qsTr("双击")
            bindingText: root.effectiveMapping.doubleText || ""
            noteText: root.effectiveMapping.doubleNote || ""
            valueObjectName: root.exposeObjectNames
                ? "mappingDoublePrimaryText_" + root.cardId : ""
        }

        GestureCell {
            objectName: root.exposeObjectNames ? "mappingLongCell_" + root.cardId : ""
            visible: !root.voiceAction || root.voiceMicButton
            gestureId: "long_press"
            gestureLabel: root.voiceMicButton ? qsTr("按住说话") : qsTr("长按")
            bindingText: root.effectiveMapping.longText || ""
            noteText: root.effectiveMapping.longNote || ""
            valueObjectName: root.exposeObjectNames
                ? "mappingLongPrimaryText_" + root.cardId : ""
        }

        VoicePausedCell {
            objectName: root.exposeObjectNames
                ? "mappingVoicePausedCell_" + root.cardId : ""
            visible: root.voiceAction && !root.voiceMicButton
        }

        ColumnLayout {
            id: delayColumn
            visible: root.showDelay
            readonly property int fieldWidth: 64
            Layout.preferredWidth: fieldWidth
            Layout.maximumWidth: fieldWidth
            Layout.alignment: Qt.AlignVCenter
            spacing: 2

            UiLabel {
                visible: root.delayApplies
                tokens: root.tokens
                kind: noteKind
                Layout.fillWidth: true
                Layout.preferredHeight: 14
                text: qsTr("间隔 ms")
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }

            CompactTextField {
                id: delayField
                visible: root.delayApplies
                objectName: root.exposeObjectNames && root.showDelay
                    ? "mappingDelayField_" + root.cardId : ""
                tokens: root.tokens
                Layout.fillWidth: true
                Layout.maximumWidth: delayColumn.fieldWidth
                Layout.preferredHeight: 20
                horizontalAlignment: TextInput.AlignHCenter
                inputMethodHints: Qt.ImhDigitsOnly
                readOnly: root.delayReadOnly
                activeFocusOnTab: !readOnly
                Accessible.name: qsTr("%1 判定间隔（毫秒）").arg(qsTr(root.buttonName))
                text: String(root.delayMs)
                onEditingFinished: {
                    if (!readOnly && /^\d+$/.test(text)) {
                        const value = Math.min(root.delayMaxMs, Math.max(root.delayMinMs, Number(text)))
                        root.delayCommit(value)
                    }
                    text = String(root.delayMs)
                }
                Connections {
                    target: root
                    function onDelayMsChanged() {
                        if (!delayField.activeFocus)
                            delayField.text = String(root.delayMs)
                    }
                }
            }

            UiLabel {
                objectName: root.exposeObjectNames ? "mappingDelayInherited_" + root.cardId : ""
                visible: root.delayApplies && root.delayUsesDefault
                tokens: root.tokens
                kind: noteKind
                Layout.fillWidth: true
                Layout.preferredHeight: 14
                text: qsTr("默认")
                horizontalAlignment: Text.AlignHCenter
            }

            CompactLink {
                objectName: root.exposeObjectNames ? "mappingDelayReset_" + root.cardId : ""
                visible: root.delayApplies && !root.delayUsesDefault
                enabled: !root.delayReadOnly
                tokens: root.tokens
                Layout.alignment: Qt.AlignHCenter
                Layout.maximumWidth: delayColumn.fieldWidth
                Layout.preferredHeight: 18
                text: qsTr("使用默认")
                font.weight: Font.Normal
                onClicked: {
                    root.delayReset()
                    delayField.text = String(root.delayMs)
                }
            }

            UiLabel {
                objectName: root.exposeObjectNames ? "mappingDelayNoWait_" + root.cardId : ""
                visible: !root.delayApplies
                tokens: root.tokens
                kind: noteKind
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("按住说话，无单击等待")
                horizontalAlignment: Text.AlignHCenter
            }
        }
    }
}
