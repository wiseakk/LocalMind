import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window

    required property QtObject chat
    readonly property color ink: "#eef1f7"
    readonly property color muted: "#a7b3c6"
    readonly property color border: "#2b3547"
    readonly property color surface: "#181e2a"
    readonly property color accent: "#a9f1d0"
    readonly property bool compact: width < 670
    readonly property int gutter: compact ? 20 : 32

    width: 1060
    height: 760
    minimumWidth: 360
    minimumHeight: 480
    visible: true
    title: "LocalMind 2.0 — Native Preview 0.2"
    color: "#10141d"
    font.family: "Inter"
    font.pixelSize: 15
    palette.windowText: ink
    palette.text: ink
    palette.buttonText: ink
    palette.placeholderText: muted
    palette.base: surface
    palette.button: surface
    palette.highlight: accent
    palette.highlightedText: "#122820"

    component ActionButton: Button {
        id: action
        property bool primary: false
        implicitHeight: 42
        horizontalPadding: 16
        font.pixelSize: 14
        font.weight: Font.DemiBold
        contentItem: Label {
            text: action.text
            color: !action.enabled ? window.muted : action.primary ? "#122820" : window.ink
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 9
            color: action.primary && action.enabled ? (action.down ? "#80cda9" : window.accent)
                 : action.down || action.hovered ? "#232d3d" : window.surface
            border.width: action.visualFocus ? 2 : 1
            border.color: action.visualFocus ? "#71aeff" : window.border
        }
    }

    Dialog {
        id: confirmDelete
        objectName: "confirmDelete"
        anchors.centerIn: parent
        width: Math.min(380, window.width - 32)
        modal: true
        title: "Удалить диалог?"
        contentItem: Label {
            text: "Все сообщения этого диалога будут удалены из локальной истории."
            wrapMode: Text.WordWrap
        }
        background: Rectangle { color: window.surface; radius: 12 }
        footer: DialogButtonBox {
            background: Rectangle { color: window.surface; radius: 12 }
            ActionButton {
                text: "Отмена"
                DialogButtonBox.buttonRole: DialogButtonBox.RejectRole
            }
            ActionButton {
                text: "Удалить"
                objectName: "confirmButton"
                DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole
            }
        }
        onAccepted: window.chat.deleteChat(true)
    }

    Rectangle {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        height: toolbar.implicitHeight + 32
        color: "#131924"

        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            height: 1
            color: window.border
        }

        GridLayout {
            id: toolbar
            anchors.centerIn: parent
            width: Math.min(parent.width - 2 * window.gutter, 936)
            columns: window.compact ? 1 : 2
            rowSpacing: 12
            columnSpacing: 10

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2

                Label {
                    text: "LocalMind"
                    font.pixelSize: 23
                    font.weight: Font.DemiBold
                    color: window.ink
                }
                Label {
                    text: "2.0  /  Native Preview 0.2"
                    font.pixelSize: 12
                    color: window.muted
                }
            }

            RowLayout {
                Layout.fillWidth: window.compact
                spacing: 10

                ComboBox {
                    id: modelPicker
                    objectName: "modelPicker"
                    Layout.fillWidth: window.compact
                    Layout.preferredWidth: window.compact ? -1 : 268
                    implicitHeight: 42
                    Accessible.name: "Модель Ollama"
                    model: window.chat.models
                    currentIndex: window.chat.selectedIndex
                    displayText: count ? currentText : "Выберите модель Ollama"
                    enabled: window.chat.canSend
                    onActivated: index => window.chat.selectModel(index)

                    background: Rectangle {
                        radius: 9
                        color: modelPicker.down || modelPicker.hovered ? "#232d3d" : window.surface
                        border.width: modelPicker.visualFocus ? 2 : 1
                        border.color: modelPicker.visualFocus ? "#71aeff" : window.border
                    }
                }

                ActionButton {
                    text: "Обновить"
                    Accessible.name: "Обновить список моделей"
                    enabled: !window.chat.loading && !window.chat.busy && !window.chat.storing
                    onClicked: window.chat.refreshModels()
                }
            }
        }
    }

    ColumnLayout {
        anchors.top: header.bottom
        anchors.bottom: parent.bottom
        anchors.bottomMargin: window.compact ? 18 : 28
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(parent.width - 2 * window.gutter, 820)
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 12
            spacing: 8
            enabled: !window.chat.busy && !window.chat.storing && !window.chat.loading

            ComboBox {
                id: chatPicker
                objectName: "chatPicker"
                Accessible.name: "Диалоги"
                Layout.fillWidth: true
                Layout.minimumWidth: 60
                Layout.preferredWidth: 100
                implicitHeight: 40
                model: window.chat.titles
                currentIndex: window.chat.currentChat
                displayText: count ? currentText : "Новый чат"
                enabled: count > 0
                onActivated: index => window.chat.switchChat(index)
                contentItem: Label {
                    leftPadding: 8
                    rightPadding: 24
                    verticalAlignment: Text.AlignVCenter
                    text: chatPicker.displayText
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    color: window.ink
                }
                delegate: ItemDelegate {
                    required property string modelData
                    width: chatPicker.width
                    contentItem: Label {
                        text: modelData
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        color: window.ink
                    }
                }
                background: Rectangle {
                    radius: 9
                    color: window.surface
                    border.color: chatPicker.visualFocus ? window.accent : window.border
                }
            }

            ActionButton {
                objectName: "newChat"
                text: window.width < 460 ? "+" : "Новый чат"
                Accessible.name: "Создать диалог"
                onClicked: window.chat.createChat()
            }
            ActionButton {
                objectName: "deleteChat"
                text: "Удалить"
                enabled: window.chat.currentChat >= 0
                onClicked: confirmDelete.open()
            }
        }

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            Column {
                anchors.centerIn: parent
                width: parent.width
                spacing: 10
                visible: messages.count === 0

                Label {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    text: "Локальный чат"
                    color: window.ink
                    font.pixelSize: window.compact ? 28 : 38
                    font.weight: Font.DemiBold
                }

                Label {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    text: "Выберите модель Ollama и напишите сообщение."
                    color: window.muted
                }
            }

            ListView {
                id: messages
                objectName: "transcriptView"
                anchors.fill: parent
                anchors.topMargin: 18
                model: window.chat.transcript
                spacing: 14
                clip: true
                ScrollBar.vertical: ScrollBar {}

                property bool followLatest: true
                onMovementEnded: followLatest = atYEnd
                onCountChanged: positionViewAtEnd()
                onContentHeightChanged: if (followLatest && !moving) positionViewAtEnd()

                delegate: Item {
                    id: message
                    required property string speaker
                    required property string body
                    readonly property bool user: speaker === "user"
                    width: ListView.view.width - 10
                    height: card.implicitHeight

                    Rectangle {
                        id: card
                        anchors.left: message.user ? undefined : parent.left
                        anchors.right: message.user ? parent.right : undefined
                        width: parent.width * (window.compact ? 0.94 : message.user ? 0.70 : 0.88)
                        implicitHeight: copy.implicitHeight + 28
                        radius: 12
                        color: message.user ? "#1b302d" : window.surface
                        border.color: message.user ? "#36564e" : window.border

                        ColumnLayout {
                            id: copy
                            x: 16
                            y: 14
                            width: parent.width - 32
                            spacing: 6

                            Label {
                                text: message.user ? "Вы" : "LocalMind"
                                color: message.user ? window.accent : "#c4b8ff"
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }

                            TextEdit {
                                Layout.fillWidth: true
                                text: message.body || "…"
                                textFormat: TextEdit.PlainText
                                wrapMode: TextEdit.Wrap
                                readOnly: true
                                selectByMouse: true
                                color: window.ink
                                selectionColor: window.accent
                                selectedTextColor: "#122820"
                                font.pixelSize: 15
                            }
                        }
                    }
                }
            }
        }

        Label {
            Layout.fillWidth: true
            visible: text.length > 0
            text: window.chat.error || window.chat.status
            textFormat: Text.PlainText
            color: window.chat.error ? "#ffb3af" : window.muted
            wrapMode: Text.WordWrap
        }

        Rectangle {
            id: composerPanel
            Layout.fillWidth: true
            implicitHeight: composerRow.implicitHeight + 22
            color: "#151c27"
            radius: 12
            border.color: composer.activeFocus ? "#609780" : window.border

            RowLayout {
                id: composerRow
                anchors.centerIn: parent
                width: parent.width - 22
                spacing: 10

                ScrollView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(120, Math.max(50, composer.contentHeight + 20))
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                    TextArea {
                        id: composer
                        objectName: "composer"
                        placeholderText: "Напишите сообщение…"
                        Accessible.name: "Сообщение"
                        textFormat: TextEdit.PlainText
                        wrapMode: TextEdit.Wrap
                        background: null
                        topPadding: 10
                        Keys.onReturnPressed: event => {
                            if (event.modifiers === Qt.ControlModifier)
                                window.chat.send(text)
                            else
                                event.accepted = false
                        }
                    }
                }

                ActionButton {
                    id: send
                    objectName: "sendButton"
                    Layout.alignment: Qt.AlignBottom
                    primary: !window.chat.busy
                    text: window.chat.busy ? "Стоп" : "Отправить"
                    Accessible.name: window.chat.busy ? "Остановить генерацию" : "Отправить сообщение"
                    enabled: window.chat.busy ? !window.chat.stopping
                                              : window.chat.canSend && composer.text.trim().length > 0
                    onClicked: window.chat.busy ? window.chat.cancel() : window.chat.send(composer.text)
                }

                Connections {
                    target: window.chat
                    function onRestorePrompt(prompt) {
                        if (composer.text.length === 0)
                            composer.text = prompt
                    }
                    function onSessionOpened() {
                        composer.clear()
                        messages.followLatest = true
                        messages.positionViewAtEnd()
                    }
                    function onMessageSent() {
                        messages.followLatest = true
                        messages.positionViewAtEnd()
                        composer.clear()
                    }
                }
            }
        }
    }
}
