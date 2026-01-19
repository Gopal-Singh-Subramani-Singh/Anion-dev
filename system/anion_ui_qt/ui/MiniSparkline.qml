import QtQuick 2.15

Item {
    id: root
    width: 110
    height: 40

    property string label: ""
    property string valueText: ""
    property var series: []

    Column {
        anchors.fill: parent
        spacing: 2

        Row {
            spacing: 6
            Text { text: label; color: "#9aa4b2"; font.pixelSize: 10 }
            Text { text: valueText; color: "#e7ecf5"; font.pixelSize: 10 }
        }

        Canvas {
            id: canvas
            width: parent.width
            height: 18

            onPaint: {
                var ctx = getContext("2d")
                ctx.clearRect(0,0,width,height)

                if (!series || series.length < 2) return

                ctx.strokeStyle = "#6ea8ff"
                ctx.lineWidth = 1.5
                ctx.beginPath()

                for (var i=0; i<series.length; i++) {
                    var x = (i/(series.length-1))*width
                    var y = height - (series[i]/100)*height
                    if (i === 0) ctx.moveTo(x,y)
                    else ctx.lineTo(x,y)
                }
                ctx.stroke()
            }

            Connections {
                target: root
                function onSeriesChanged() { canvas.requestPaint() }
            }
        }
    }
}
