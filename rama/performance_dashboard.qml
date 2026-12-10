import QtQuick
import QtQuick.Controls

Rectangle {
    color: backend.background_color

    Column {
        anchors.fill: parent
        anchors.margins: 28
        spacing: 18

        Text {
            text: "Performance & Resources"
            color: backend.text_color
            font.pixelSize: 26
            font.weight: Font.DemiBold
            Accessible.name: text
        }
        Text {
            width: parent.width
            text: "Opt-in, numeric-only measurements. Rama does not capture URLs, page text, or keystrokes."
            color: backend.dim_color
            wrapMode: Text.Wrap
            Accessible.name: text
        }

        Row {
            width: parent.width
            spacing: 12
            MetricCard {
                width: (parent.width - 24) / 3
                label: "Window paint-event interval"
                value: backend.paint_summary
            }
            MetricCard {
                width: (parent.width - 24) / 3
                label: "Interaction to next paint"
                value: backend.interaction_summary
            }
            MetricCard {
                width: (parent.width - 24) / 3
                label: "Qt Quick frame interval"
                value: backend.frame_summary
            }
        }

        Rectangle {
            width: parent.width
            height: 94
            radius: 12
            color: backend.card_color
            border.color: backend.border_color
            Column {
                anchors.fill: parent
                anchors.margins: 14
                spacing: 8
                Text {
                    text: backend.pressure_status
                    color: backend.text_color
                    font.weight: Font.DemiBold
                    Accessible.name: text
                }
                Text {
                    text: backend.resource_summary + "\n" + backend.tab_summary
                    color: backend.dim_color
                    wrapMode: Text.Wrap
                    Accessible.name: text
                }
            }
        }

        Row {
            spacing: 10
            Button {
                text: backend.capture_action
                onClicked: backend.toggle_capture()
                Accessible.name: text
            }
            Button {
                text: "Clear samples"
                onClicked: backend.clear_samples()
                Accessible.name: text
            }
            Button {
                text: "Export numeric report…"
                onClicked: backend.export_report()
                Accessible.name: text
            }
        }

        Text {
            width: parent.width
            text: backend.capture_status + "  ·  Window paint events are not guaranteed display refresh times."
            color: backend.dim_color
            wrapMode: Text.Wrap
            Accessible.name: text
        }
    }

    component MetricCard: Rectangle {
        required property string label
        required property string value
        height: 132
        radius: 12
        color: backend.card_color
        border.color: backend.border_color
        Column {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 10
            Text {
                text: label
                color: backend.dim_color
                font.pixelSize: 14
                wrapMode: Text.Wrap
                Accessible.name: text
            }
            Text {
                width: parent.width
                text: value
                color: backend.text_color
                font.pixelSize: 15
                font.weight: Font.DemiBold
                wrapMode: Text.Wrap
                Accessible.name: text
            }
        }
    }
}
