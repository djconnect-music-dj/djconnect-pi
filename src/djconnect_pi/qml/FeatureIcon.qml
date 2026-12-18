import QtQuick
import "BrandTheme.js" as BrandTheme
import "DJSessionMenuDrawing.js" as MenuDrawing

Canvas {
        id: menuIcon
        property string iconName: "more"
        property color iconColor: BrandTheme.colors.text
        property real strokeWidth: 2.4
        property bool heroGradient: false
        property var gradientColors: []
        property real whiteSweep: -1
        property string outputType: ""
        readonly property string outputGlyph: {
            switch (outputType.trim().toLowerCase()) {
            case "computer":
            case "tv":
                return "output"
            case "headphones":
                return "headphones"
            case "phone":
            case "smartphone":
                return "phone"
            default:
                return "speaker"
            }
        }

        implicitWidth: 32
        implicitHeight: 32
        onIconNameChanged: requestPaint()
        onOutputGlyphChanged: if (iconName === "output_device") requestPaint()
        onIconColorChanged: requestPaint()
        onStrokeWidthChanged: requestPaint()
        onHeroGradientChanged: requestPaint()
        onGradientColorsChanged: requestPaint()
        onWhiteSweepChanged: requestPaint()
        onPaint: {
            const iconName = menuIcon.iconName === "output_device" ? outputGlyph : menuIcon.iconName
            var ctx = getContext("2d")
            var w = width
            var h = height
            if (iconName === "session") {
                MenuDrawing.draw(ctx, w, h, menuIcon.iconColor, [])
                return
            }
            var s = Math.min(w, h)
            var x = (w - s) / 2
            var y = (h - s) / 2
            function px(v) { return x + v * s / 32 }
            function py(v) { return y + v * s / 32 }
            function line(x1, y1, x2, y2) {
                ctx.beginPath()
                ctx.moveTo(px(x1), py(y1))
                ctx.lineTo(px(x2), py(y2))
                ctx.stroke()
            }
            function circle(cx, cy, r, fill) {
                ctx.beginPath()
                ctx.arc(px(cx), py(cy), r * s / 32, 0, Math.PI * 2)
                if (fill) ctx.fill()
                else ctx.stroke()
            }
            function roundRect(x0, y0, ww, hh, rr) {
                ctx.beginPath()
                ctx.moveTo(px(x0 + rr), py(y0))
                ctx.lineTo(px(x0 + ww - rr), py(y0))
                ctx.quadraticCurveTo(px(x0 + ww), py(y0), px(x0 + ww), py(y0 + rr))
                ctx.lineTo(px(x0 + ww), py(y0 + hh - rr))
                ctx.quadraticCurveTo(px(x0 + ww), py(y0 + hh), px(x0 + ww - rr), py(y0 + hh))
                ctx.lineTo(px(x0 + rr), py(y0 + hh))
                ctx.quadraticCurveTo(px(x0), py(y0 + hh), px(x0), py(y0 + hh - rr))
                ctx.lineTo(px(x0), py(y0 + rr))
                ctx.quadraticCurveTo(px(x0), py(y0), px(x0 + rr), py(y0))
                ctx.closePath()
                ctx.stroke()
            }
            function star(cx, cy, r) {
                ctx.beginPath()
                for (var i = 0; i < 8; i++) {
                    var a = -Math.PI / 2 + i * Math.PI / 4
                    var radius = i % 2 === 0 ? r : r * 0.42
                    var sx = px(cx) + Math.cos(a) * radius * s / 32
                    var sy = py(cy) + Math.sin(a) * radius * s / 32
                    if (i === 0) ctx.moveTo(sx, sy)
                    else ctx.lineTo(sx, sy)
                }
                ctx.closePath()
                ctx.fill()
            }

            ctx.clearRect(0, 0, w, h)
            ctx.strokeStyle = menuIcon.iconColor
            ctx.fillStyle = menuIcon.iconColor
            const stops = gradientColors.length > 1 ? gradientColors : heroGradient ? ["#1F73FF", "#D638F5"] : []
            if (stops.length) {
                var colors = ctx.createLinearGradient(0, 0, w, h)
                for (let index = 0; index < stops.length; index++)
                    colors.addColorStop(index / (stops.length - 1), stops[index])
                ctx.strokeStyle = colors
                ctx.fillStyle = colors
            }
            ctx.lineWidth = menuIcon.strokeWidth
            ctx.lineCap = "round"
            ctx.lineJoin = "round"

            function waveform() {
                var heights = [8, 16, 24, 12, 20, 8]
                for (var b = 0; b < heights.length; b++) line(6 + b * 4, 16 - heights[b] / 2, 6 + b * 4, 16 + heights[b] / 2)
            }
            function microphone() {
                roundRect(12, 5, 8, 14, 4)
                ctx.beginPath(); ctx.arc(px(16), py(16), 8 * s / 32, 0, Math.PI); ctx.stroke()
                line(16, 24, 16, 28); line(12, 28, 20, 28)
            }
            // Same Pi-owned transport geometry as Main.qml's existing controls.
            function transportTriangle(dir, offset) {
                var cx = px(16) + offset * s
                var cy = py(16)
                ctx.beginPath()
                ctx.moveTo(cx - dir * s * 0.12, cy - s * 0.20)
                ctx.lineTo(cx - dir * s * 0.12, cy + s * 0.20)
                ctx.lineTo(cx + dir * s * 0.18, cy)
                ctx.closePath(); ctx.fill()
            }
            if (iconName === "play") {
                transportTriangle(1, 0)
            } else if (iconName === "play_circle") {
                ctx.beginPath()
                ctx.arc(px(16), py(16), s * 0.39, 0, Math.PI * 2)
                ctx.stroke()
                transportTriangle(1, 0)
            } else if (iconName === "pause") {
                ctx.fillRect(px(16) - s * 0.18, py(16) - s * 0.22, s * 0.11, s * 0.44)
                ctx.fillRect(px(16) + s * 0.07, py(16) - s * 0.22, s * 0.11, s * 0.44)
            } else if (iconName === "previous") {
                transportTriangle(-1, -0.05); transportTriangle(-1, 0.17)
                ctx.fillRect(px(16) - s * 0.30, py(16) - s * 0.24, s * 0.07, s * 0.48)
            } else if (iconName === "next") {
                transportTriangle(1, 0.05); transportTriangle(1, -0.17)
                ctx.fillRect(px(16) + s * 0.23, py(16) - s * 0.24, s * 0.07, s * 0.48)
            } else if (iconName === "repeat" || iconName === "repeat_one") {
                line(6, 10, 26, 10)
                line(22, 6, 26, 10)
                line(22, 14, 26, 10)
                line(26, 22, 6, 22)
                line(10, 18, 6, 22)
                line(10, 26, 6, 22)
                if (iconName === "repeat_one") {
                    ctx.font = "bold " + Math.max(8, s * 0.29) + "px sans-serif"
                    ctx.textAlign = "center"
                    ctx.textBaseline = "middle"
                    ctx.fillText("1", px(16), py(16))
                }
            } else if (iconName === "shuffle") {
                line(5, 9, 10, 9)
                line(10, 9, 23, 23)
                line(23, 23, 27, 23)
                line(23, 19, 27, 23)
                line(23, 27, 27, 23)
                line(5, 23, 10, 23)
                line(10, 23, 23, 9)
                line(23, 9, 27, 9)
                line(23, 5, 27, 9)
                line(23, 13, 27, 9)
            } else if (iconName === "seek_back_15" || iconName === "seek_forward_15") {
                var backward = iconName === "seek_back_15"
                ctx.save()
                if (backward) {
                    ctx.translate(px(32) + px(0), 0)
                    ctx.scale(-1, 1)
                }
                ctx.beginPath()
                ctx.lineCap = "round"
                ctx.arc(px(16), py(17), s * 0.34, -0.42 * Math.PI, 1.26 * Math.PI)
                ctx.stroke()
                // Mirror only the rounded ring and its tangent arrowhead.
                ctx.beginPath()
                ctx.moveTo(px(23), py(6.5))
                ctx.lineTo(px(16), py(2))
                ctx.lineTo(px(16), py(11))
                ctx.closePath()
                ctx.fill()
                ctx.restore()
                ctx.font = "bold " + Math.round(s * 0.33) + "px sans-serif"
                ctx.textAlign = "center"
                ctx.textBaseline = "middle"
                ctx.fillText("15", px(16), py(17))
            } else if (iconName === "waveform" || iconName === "mood_groove" || iconName === "presence_talkative") {
                waveform()
            } else if (iconName === "mood_chill") {
                ctx.beginPath(); ctx.moveTo(px(19), py(5))
                ctx.bezierCurveTo(px(5), py(3), px(3), py(25), px(18), py(27))
                ctx.bezierCurveTo(px(23), py(27), px(27), py(23), px(27), py(20))
                ctx.bezierCurveTo(px(13), py(25), px(9), py(11), px(19), py(5)); ctx.fill()
            } else if (iconName === "mood_energy") {
                ctx.beginPath(); ctx.moveTo(px(19),py(3));ctx.lineTo(px(7),py(18));ctx.lineTo(px(15),py(18))
                ctx.lineTo(px(12),py(29));ctx.lineTo(px(26),py(13));ctx.lineTo(px(18),py(13));ctx.closePath();ctx.fill()
            } else if (iconName === "mood_party") {
                ctx.beginPath();ctx.moveTo(px(5),py(27));ctx.lineTo(px(11),py(12));ctx.lineTo(px(22),py(23));ctx.closePath();ctx.stroke()
                line(14, 9, 17, 5);line(20, 13, 26, 10);line(23, 19, 28, 19)
                circle(24, 5, 1.4, true);circle(9, 6, 1.4, true);circle(27, 26, 1.4, true)
            } else if (iconName === "presence_music_only") {
                line(17, 5, 17, 24);line(17,5,25,8);circle(13,24,4,true)
            } else if (iconName === "presence_occasional") {
                roundRect(5,7,22,16,4);line(11,23,9,27)
            } else if (iconName === "presence_balanced") {
                roundRect(4,6,16,13,3);line(9,19,7,23);roundRect(13,13,15,12,3);line(22,25,25,28)
            } else if (iconName === "presence_presenter") {
                microphone()
            } else if (iconName === "persona_festival_dj") {
                // A stage microphone is diagonal; the separately selectable presenter uses an upright mic.
                circle(23, 8, 4.7, true)
                ctx.beginPath()
                ctx.moveTo(px(19), py(11)); ctx.lineTo(px(23), py(15))
                ctx.lineTo(px(9), py(26)); ctx.lineTo(px(6), py(23))
                ctx.closePath(); ctx.stroke()
                line(7, 25, 4, 28); line(15, 21, 15, 29)
            } else if (iconName === "persona_home_dj") {
                line(4,15,16,5);line(16,5,28,15);line(8,13,8,27);line(8,27,24,27);line(24,27,24,13)
                line(13,27,13,19);line(13,19,19,19);line(19,19,19,27)
            } else if (iconName === "persona_radio_dj") {
                roundRect(4,10,24,17,3);line(7,10,23,4);circle(21,19,4,false);line(8,16,13,16);line(8,21,13,21)
            } else if (iconName === "persona_club_dj") {
                circle(16,16,11,false);circle(16,16,3,false);line(19,8,24,13);line(8,19,13,24)
            } else if (iconName === "session_persona") {
                circle(16,16,11,false);circle(16,12,3.5,false)
                ctx.beginPath();ctx.arc(px(16),py(24),7*s/32,Math.PI,Math.PI*2);ctx.stroke()
            } else if (iconName === "search") {
                circle(14, 14, 8, false); line(20, 20, 27, 27)
            } else if (iconName === "send") {
                line(5, 14, 28, 4); line(28, 4, 19, 28); line(19, 28, 14, 19)
                line(14, 19, 5, 14); line(14, 19, 28, 4)
            } else if (iconName === "forecast_clock") {
                circle(16, 16, 11, false); line(16, 9, 16, 16); line(16, 16, 21, 19)
            } else if (iconName === "forecast_target") {
                circle(16, 16, 11, false); circle(16, 16, 6, false); circle(16, 16, 2, true)
            } else if (iconName === "forecast_horizon") {
                ctx.beginPath()
                ctx.arc(px(16), py(20), 7 * s / 32, Math.PI, Math.PI * 2)
                ctx.stroke()
                line(4, 20, 28, 20)
                line(9, 25, 23, 25)
                line(16, 6, 16, 9)
                line(6, 10, 8, 12)
                line(26, 10, 24, 12)
            } else if (iconName === "history") {
                ctx.beginPath(); ctx.arc(px(16), py(16), 10 * s / 32, -Math.PI * 0.8, Math.PI * 0.8); ctx.stroke()
                line(8, 5, 7, 12); line(7, 12, 13, 11)
                line(16, 10, 16, 16); line(16, 16, 21, 19)
            } else if (iconName === "persona") {
                circle(16, 11, 4, false)
                ctx.beginPath(); ctx.arc(px(16), py(26), 9 * s / 32, Math.PI, Math.PI * 2); ctx.stroke()
            } else if (iconName === "output") {
                roundRect(4, 5, 24, 17, 2)
                line(10, 27, 22, 27); line(16, 22, 16, 27)
            } else if (iconName === "headphones") {
                ctx.beginPath()
                ctx.arc(px(16), py(16), 10 * s / 32, Math.PI, Math.PI * 2)
                ctx.stroke()
                line(6, 16, 6, 23); line(26, 16, 26, 23)
                roundRect(5, 17, 6, 10, 2)
                roundRect(21, 17, 6, 10, 2)
            } else if (iconName === "phone") {
                roundRect(9, 3, 14, 26, 3)
                line(14, 25, 18, 25)
            } else if (iconName === "speaker") {
                roundRect(8, 4, 16, 24, 2)
                circle(16, 11, 2, true)
                circle(16, 20, 4, false)
            } else if (iconName === "image") {
                roundRect(3, 5, 26, 22, 2)
                circle(11, 12, 2, false)
                line(5, 23, 13, 16); line(13, 16, 19, 23)
                line(17, 21, 23, 15); line(23, 15, 27, 19)
            } else if (iconName === "vibecast") {
                line(4, 5, 26, 5); line(26, 5, 26, 17)
                line(4, 5, 4, 21); line(4, 21, 15, 21)
                line(8, 25, 14, 25)
                ctx.beginPath(); ctx.arc(px(24), py(28), 6 * s / 32, -2.45, -0.69); ctx.stroke()
                ctx.beginPath(); ctx.arc(px(24), py(28), 3 * s / 32, -2.35, -0.79); ctx.stroke()
                circle(24, 28, 1, true)
            } else if (iconName === "voice" || iconName === "voice_muted") {
                line(6, 13, 11, 13); line(11, 13, 17, 8); line(17, 8, 17, 24)
                line(17, 24, 11, 19); line(11, 19, 6, 19); line(6, 19, 6, 13)
                if (iconName === "voice_muted") {
                    line(21, 13, 27, 19); line(27, 13, 21, 19)
                } else {
                    ctx.beginPath(); ctx.arc(px(18), py(16), 6 * s / 32, -1, 1); ctx.stroke()
                    ctx.beginPath(); ctx.arc(px(18), py(16), 10 * s / 32, -1, 1); ctx.stroke()
                }
            } else if (iconName === "music") {
                line(13, 10, 13, 23)
                line(13, 10, 22, 7)
                line(22, 7, 22, 19)
                circle(10, 23, 3.2, true)
                circle(19, 19, 3.2, true)
            } else if (iconName === "disc") {
                circle(16, 16, 11, false)
                circle(16, 16, 2.5, false)
                ctx.beginPath()
                ctx.arc(px(16), py(16), 7 * s / 32, -Math.PI * 0.9, -Math.PI * 0.55)
                ctx.stroke()
            } else if (iconName === "control") {
                line(8, 10, 24, 10); circle(13, 10, 3, false)
                line(8, 16, 24, 16); circle(20, 16, 3, false)
                line(8, 22, 24, 22); circle(11, 22, 3, false)
            } else if (iconName === "chat") {
                roundRect(6, 8, 14, 11, 3)
                line(11, 19, 9, 23)
                roundRect(13, 13, 13, 10, 3)
                line(21, 23, 24, 26)
            } else if (iconName === "queue") {
                ctx.beginPath()
                ctx.moveTo(px(6), py(7)); ctx.lineTo(px(10), py(9.5)); ctx.lineTo(px(6), py(12)); ctx.closePath(); ctx.fill()
                line(13, 9.5, 26, 9.5)
                line(7, 16, 26, 16)
                line(7, 22.5, 26, 22.5)
            } else if (iconName === "more") {
                circle(9, 16, 2.2, true); circle(16, 16, 2.2, true); circle(23, 16, 2.2, true)
            } else if (iconName === "book") {
                ctx.beginPath()
                ctx.moveTo(px(16), py(9))
                ctx.quadraticCurveTo(px(10), py(4), px(4), py(8))
                ctx.lineTo(px(4), py(25))
                ctx.quadraticCurveTo(px(10), py(21), px(16), py(26))
                ctx.quadraticCurveTo(px(22), py(21), px(28), py(25))
                ctx.lineTo(px(28), py(8))
                ctx.quadraticCurveTo(px(22), py(4), px(16), py(9))
                ctx.lineTo(px(16), py(26))
                ctx.stroke()
            } else if (iconName === "newspaper") {
                roundRect(5, 6, 22, 20, 2)
                line(9, 11, 23, 11)
                roundRect(9, 15, 5, 6, 1)
                line(18, 15, 23, 15)
                line(18, 21, 23, 21)
            } else if (iconName === "megaphone") {
                ctx.beginPath()
                ctx.moveTo(px(5), py(12)); ctx.lineTo(px(12), py(12)); ctx.lineTo(px(22), py(7))
                ctx.lineTo(px(22), py(25)); ctx.lineTo(px(12), py(20)); ctx.lineTo(px(5), py(20))
                ctx.closePath(); ctx.stroke()
                line(9, 20, 12, 26)
                line(26, 12, 28, 10); line(26, 16, 29, 16); line(26, 20, 28, 22)
            } else if (iconName === "lock") {
                ctx.beginPath()
                ctx.arc(px(16), py(12), 6 * s / 32, Math.PI, Math.PI * 2)
                ctx.stroke()
                line(10, 12, 10, 15)
                line(22, 12, 22, 15)
                roundRect(7, 15, 18, 13, 3)
                circle(16, 21, 1.4, true)
            } else if (iconName === "sparkles") {
                star(19, 19, 11); star(8, 8, 5); star(23, 5, 3)
            } else if (iconName === "playlists") {
                line(10, 7, 22, 7); line(8, 10, 24, 10)
                roundRect(7, 12, 18, 13, 2)
            } else if (iconName === "musicdna") {
                ctx.beginPath()
                ctx.moveTo(px(8), py(8))
                ctx.bezierCurveTo(px(24), py(8), px(8), py(24), px(24), py(24))
                ctx.moveTo(px(24), py(8))
                ctx.bezierCurveTo(px(8), py(8), px(24), py(24), px(8), py(24))
                ctx.stroke()
                line(10, 13, 22, 13)
                line(10, 19, 22, 19)
            } else if (iconName === "trackInsight") {
                ctx.beginPath()
                ctx.moveTo(px(5), py(17))
                ctx.lineTo(px(8), py(17))
                ctx.bezierCurveTo(px(9), py(12), px(10.5), py(12), px(11.5), py(17))
                ctx.lineTo(px(13.2), py(22))
                ctx.lineTo(px(15.3), py(8))
                ctx.lineTo(px(18.1), py(24))
                ctx.lineTo(px(20.2), py(14))
                ctx.bezierCurveTo(px(21.4), py(17), px(22.4), py(17), px(24), py(17))
                ctx.lineTo(px(27), py(17))
                ctx.stroke()
                line(5, 25, 27, 25)
            } else if (iconName === "discover") {
                ctx.save()
                ctx.translate(px(17), py(17))
                ctx.rotate(-Math.PI / 4)
                var unit = s / 32
                ctx.beginPath()
                ctx.moveTo(-1.6 * unit, -8.4 * unit)
                ctx.arc(0, -8.4 * unit, 1.6 * unit, Math.PI, 0)
                ctx.lineTo(1.6 * unit, 9.4 * unit)
                ctx.arc(0, 9.4 * unit, 1.6 * unit, 0, Math.PI)
                ctx.closePath()
                ctx.stroke()
                ctx.fillRect(-1.6 * unit, -9 * unit, 3.2 * unit, 7 * unit)
                ctx.restore()
                star(21, 7, 4.5)
                star(7, 19, 3.7)
                star(11, 25, 2.4)
            } else if (iconName === "thumbs_down") {
                roundRect(23, 6, 5, 12, 1)
                ctx.beginPath()
                ctx.moveTo(px(23), py(8))
                ctx.lineTo(px(20), py(5))
                ctx.lineTo(px(9), py(5))
                ctx.quadraticCurveTo(px(6), py(5), px(5), py(8))
                ctx.lineTo(px(4), py(15))
                ctx.quadraticCurveTo(px(4), py(18), px(7), py(18))
                ctx.lineTo(px(13), py(18))
                ctx.lineTo(px(12), py(24))
                ctx.quadraticCurveTo(px(12), py(29), px(16), py(26))
                ctx.lineTo(px(23), py(17))
                ctx.stroke()
            } else if (iconName === "checkmark") {
                ctx.beginPath()
                ctx.moveTo(px(7), py(16))
                ctx.lineTo(px(13), py(22))
                ctx.lineTo(px(25), py(10))
                ctx.stroke()
            } else if (iconName === "heart" || iconName === "heart_filled") {
                ctx.beginPath()
                ctx.moveTo(px(16), py(25))
                ctx.bezierCurveTo(px(7), py(19), px(5), py(13), px(8.5), py(9.5))
                ctx.bezierCurveTo(px(11.5), py(6.5), px(15), py(8.5), px(16), py(11))
                ctx.bezierCurveTo(px(17), py(8.5), px(20.5), py(6.5), px(23.5), py(9.5))
                ctx.bezierCurveTo(px(27), py(13), px(25), py(19), px(16), py(25))
                ctx.closePath()
                if (iconName === "heart_filled") ctx.fill()
                else ctx.stroke()
            } else if (iconName === "mood") {
                circle(16, 16, 10, false)
                circle(12, 13, 1.4, true)
                circle(20, 13, 1.4, true)
                ctx.beginPath()
                ctx.arc(px(16), py(17), 5, Math.PI * 0.15, Math.PI * 0.85)
                ctx.stroke()
            } else if (iconName === "game_racket") {
                ctx.save()
                ctx.translate(px(18), py(12))
                ctx.rotate(Math.PI / 4)
                ctx.beginPath(); ctx.ellipse(-s * 0.21, -s * 0.28, s * 0.42, s * 0.56); ctx.stroke()
                ctx.beginPath(); ctx.moveTo(0, s * 0.27); ctx.lineTo(0, s * 0.51); ctx.stroke()
                for (var racketLine = -1; racketLine <= 1; racketLine++) {
                    var offset = racketLine * s * 0.10
                    ctx.beginPath(); ctx.moveTo(offset, -s * 0.21); ctx.lineTo(offset, s * 0.21); ctx.stroke()
                    ctx.beginPath(); ctx.moveTo(-s * 0.16, offset); ctx.lineTo(s * 0.16, offset); ctx.stroke()
                }
                ctx.restore()
            } else if (iconName === "game_plane") {
                ctx.beginPath()
                ctx.moveTo(px(5), py(13)); ctx.lineTo(px(12), py(13)); ctx.lineTo(px(9), py(4))
                ctx.lineTo(px(13), py(4)); ctx.lineTo(px(20), py(13)); ctx.lineTo(px(26), py(13))
                ctx.quadraticCurveTo(px(32), py(16), px(26), py(19)); ctx.lineTo(px(20), py(19))
                ctx.lineTo(px(13), py(28)); ctx.lineTo(px(9), py(28)); ctx.lineTo(px(12), py(19))
                ctx.lineTo(px(5), py(19)); ctx.lineTo(px(2), py(23)); ctx.lineTo(px(2), py(9))
                ctx.closePath(); ctx.fill()
            } else if (iconName === "game_maze") {
                for (var row = 0; row < 3; row++)
                    for (var col = 0; col < 3; col++) roundRect(4 + col * 9, 4 + row * 9, 6, 6, 1)
            } else if (iconName === "gamepad") {
                ctx.beginPath()
                ctx.moveTo(px(8), py(20))
                ctx.quadraticCurveTo(px(10), py(12), px(14), py(14))
                ctx.lineTo(px(18), py(14))
                ctx.quadraticCurveTo(px(22), py(12), px(24), py(20))
                ctx.quadraticCurveTo(px(25), py(25), px(21), py(23))
                ctx.lineTo(px(18), py(20))
                ctx.lineTo(px(14), py(20))
                ctx.lineTo(px(11), py(23))
                ctx.quadraticCurveTo(px(7), py(25), px(8), py(20))
                ctx.stroke()
                line(11, 18, 15, 18); line(13, 16, 13, 20)
                circle(20, 17, 1.2, true); circle(23, 20, 1.2, true)
            } else if (iconName === "settings") {
                circle(16, 16, 5, false)
                for (var i = 0; i < 8; i++) {
                    var a = i * Math.PI / 4
                    line(16 + Math.cos(a) * 8, 16 + Math.sin(a) * 8, 16 + Math.cos(a) * 11, 16 + Math.sin(a) * 11)
                }
            } else if (iconName === "copy") {
                roundRect(11, 4, 15, 20, 2)
                line(8, 10, 6, 10); line(6, 10, 6, 28); line(6, 28, 20, 28)
            } else if (iconName === "text_cursor") {
                line(16, 7, 16, 25)
                line(12, 7, 20, 7)
                line(12, 25, 20, 25)
            } else if (iconName === "external_link") {
                ctx.beginPath()
                ctx.moveTo(px(15), py(8))
                ctx.lineTo(px(7), py(8))
                ctx.lineTo(px(7), py(25))
                ctx.lineTo(px(24), py(25))
                ctx.lineTo(px(24), py(17))
                ctx.stroke()
                line(15, 17, 26, 6)
                line(18, 6, 26, 6); line(26, 6, 26, 14)
            } else if (iconName === "share") {
                ctx.beginPath()
                ctx.moveTo(px(11), py(13)); ctx.lineTo(px(7), py(13)); ctx.lineTo(px(7), py(27))
                ctx.lineTo(px(25), py(27)); ctx.lineTo(px(25), py(13)); ctx.lineTo(px(21), py(13))
                ctx.stroke()
                line(16, 18, 16, 5)
                line(11, 10, 16, 5); line(16, 5, 21, 10)
            } else if (iconName === "document") {
                roundRect(8, 4, 16, 24, 2)
                line(12, 11, 20, 11); line(12, 16, 20, 16); line(12, 21, 17, 21)
            } else if (iconName === "privacy") {
                ctx.beginPath(); ctx.moveTo(px(16), py(4)); ctx.lineTo(px(26), py(8)); ctx.lineTo(px(25), py(18)); ctx.quadraticCurveTo(px(23), py(25), px(16), py(29)); ctx.quadraticCurveTo(px(9), py(25), px(7), py(18)); ctx.lineTo(px(6), py(8)); ctx.closePath(); ctx.stroke()
                line(16, 11, 16, 21)
            } else if (iconName === "back") {
                line(20, 7, 11, 16); line(11, 16, 20, 25)
            } else if (iconName === "chevron_right") {
                ctx.beginPath(); ctx.moveTo(px(12), py(7)); ctx.lineTo(px(21), py(16))
                ctx.lineTo(px(12), py(25)); ctx.stroke()
            } else if (iconName === "arrow_up") {
                line(16, 25, 16, 7)
                line(8, 15, 16, 7); line(16, 7, 24, 15)
            } else if (iconName === "arrow_down") {
                line(16, 7, 16, 25)
                line(8, 17, 16, 25); line(16, 25, 24, 17)
            } else if (iconName === "logs") {
                roundRect(9, 6, 13, 18, 2)
                line(13, 11, 18, 11); line(13, 16, 17, 16)
                circle(21, 22, 3.5, false); line(23.5, 24.5, 26, 27)
            } else if (iconName === "trash") {
                line(10, 11, 22, 11)
                line(13, 11, 13.8, 25)
                line(18.2, 25, 19, 11)
                line(12, 11, 12.8, 25)
                line(19.2, 25, 20, 11)
                line(14, 8, 18, 8)
                line(15, 6, 17, 6)
                roundRect(11, 11, 10, 15, 1.5)
            } else if (iconName === "undo") {
                ctx.beginPath()
                ctx.moveTo(px(7), py(12))
                ctx.lineTo(px(20), py(12))
                ctx.bezierCurveTo(px(30), py(12), px(30), py(25), px(20), py(25))
                ctx.lineTo(px(15), py(25))
                ctx.stroke()
                line(7, 12, 13, 6)
                line(7, 12, 13, 18)
            } else if (iconName === "help") {
                ctx.beginPath()
                ctx.moveTo(px(10), py(11))
                ctx.bezierCurveTo(px(10), py(3), px(23), py(3), px(23), py(11))
                ctx.bezierCurveTo(px(23), py(16), px(16), py(16), px(16), py(21))
                ctx.stroke()
                circle(16, 26, 1.5, true)
            } else if (iconName === "info") {
                circle(16, 16, 10, false)
                line(16, 15, 16, 22); circle(16, 10.5, 1.2, true)
            } else if (iconName === "warning") {
                ctx.beginPath()
                ctx.moveTo(px(16), py(5))
                ctx.lineTo(px(28), py(26))
                ctx.lineTo(px(4), py(26))
                ctx.closePath()
                ctx.stroke()
                line(16, 12, 16, 18)
                circle(16, 22, 1.2, true)
            } else if (iconName === "globe") {
                circle(16, 16, 11, false)
                line(5, 16, 27, 16)
                ctx.beginPath(); ctx.moveTo(px(8), py(9)); ctx.quadraticCurveTo(px(16), py(13), px(24), py(9)); ctx.stroke()
                ctx.beginPath(); ctx.moveTo(px(8), py(23)); ctx.quadraticCurveTo(px(16), py(19), px(24), py(23)); ctx.stroke()
                ctx.beginPath(); ctx.moveTo(px(16), py(5)); ctx.bezierCurveTo(px(8), py(10), px(8), py(22), px(16), py(27)); ctx.stroke()
                ctx.beginPath(); ctx.moveTo(px(16), py(5)); ctx.bezierCurveTo(px(24), py(10), px(24), py(22), px(16), py(27)); ctx.stroke()
            } else if (iconName === "close") {
                line(9, 9, 23, 23)
                line(23, 9, 9, 23)
            } else if (iconName === "fullscreen") {
                line(7, 13, 7, 7); line(7, 7, 13, 7)
                line(19, 7, 25, 7); line(25, 7, 25, 13)
                line(25, 19, 25, 25); line(25, 25, 19, 25)
                line(13, 25, 7, 25); line(7, 25, 7, 19)
            } else if (iconName === "stop") {
                roundRect(8, 8, 16, 16, 2)
                ctx.fill()
            } else if (iconName === "end") {
                ctx.strokeStyle = BrandTheme.colors.danger
                circle(16, 16, 10, false)
                line(12, 12, 20, 20); line(20, 12, 12, 20)
            } else if (iconName === "refresh") {
                const radius = 10.5
                const tipX = 16 + radius * Math.SQRT1_2
                const tipY = 17 - radius * Math.SQRT1_2
                ctx.beginPath()
                ctx.arc(px(16), py(17), radius * s / 32, Math.PI / 10, Math.PI * 7 / 4)
                ctx.moveTo(px(tipX), py(tipY - 6))
                ctx.lineTo(px(tipX), py(tipY))
                ctx.lineTo(px(tipX - 6), py(tipY))
                ctx.stroke()
            }

            if (heroGradient && whiteSweep >= 0) {
                var light = ctx.createConicalGradient(w / 2, h / 2, whiteSweep * Math.PI * 2)
                light.addColorStop(0, "transparent")
                light.addColorStop(0.70, "transparent")
                light.addColorStop(0.78, Qt.rgba(1, 1, 1, 0.04))
                light.addColorStop(0.90, Qt.rgba(1, 1, 1, 0.25))
                light.addColorStop(0.96, Qt.rgba(1, 1, 1, 0.82))
                light.addColorStop(0.985, Qt.rgba(1, 1, 1, 0.18))
                light.addColorStop(1, "transparent")
                ctx.save()
                ctx.globalCompositeOperation = "source-atop"
                ctx.fillStyle = light
                ctx.fillRect(0, 0, w, h)
                ctx.restore()
            }
        }

}
