import QtQuick 2.15

Item {
    id: root
    width: 110
    height: 44

    property string label: ""
    property string valueText: ""
    property var series: []

    Column {
        anchors.fill: parent
        spacing: 2

        Row {
            spacing: 6
            Text {
                text: label
                color: "#6ea8ff"
                font.pixelSize: 9
                font.bold: true
                font.letterSpacing: 1.2
            }
            Text {
                text: valueText
                color: "#e0eaff"
                font.pixelSize: 10
                font.bold: true
            }
        }

        Canvas {
            id: canvas
            width: parent.width
            height: 22

            onPaint: {
                var ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)

                if (!series || series.length < 2) return

                // Gradient fill under the line
                var gradient = ctx.createLinearGradient(0, 0, 0, height)
                gradient.addColorStop(0, "rgba(74, 140, 255, 0.35)")
                gradient.addColorStop(1, "rgba(74, 140, 255, 0.0)")

                // Build path
                ctx.beginPath()
                for (var i = 0; i < series.length; i++) {
                    var x = (i / (series.length - 1)) * width
                    var y = height - (series[i] / 100) * height
                    if (i === 0) ctx.moveTo(x, y)
                    else ctx.lineTo(x, y)
                }

                // Fill under curve
                ctx.lineTo(width, height)
                ctx.lineTo(0, height)
                ctx.closePath()
                ctx.fillStyle = gradient
                ctx.fill()

                // Glow line
                ctx.beginPath()
                for (var j = 0; j < series.length; j++) {
                    var xj = (j / (series.length - 1)) * width
                    var yj = height - (series[j] / 100) * height
                    if (j === 0) ctx.moveTo(xj, yj)
                    else ctx.lineTo(xj, yj)
                }
                ctx.strokeStyle = "#6ea8ff"
                ctx.lineWidth = 2
                ctx.shadowColor = "#4a8cff"
                ctx.shadowBlur = 6
                ctx.stroke()
                ctx.shadowBlur = 0
            }

            Connections {
                target: root
                function onSeriesChanged() { canvas.requestPaint() }
            }
        }
    }
}
