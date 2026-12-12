.pragma library

// Lightweight projections of the Apple worlds for the 180px square Canvas.
// All drawing is local, with a fixed number of paths per frame.
function oval(ctx, x, y, rx, ry, angle, start, end, stroke, weight) {
    ctx.save()
    ctx.translate(x, y)
    ctx.rotate(angle)
    ctx.scale(1, ry / rx)
    ctx.beginPath()
    ctx.arc(0, 0, rx, start, end)
    ctx.lineWidth = weight
    ctx.strokeStyle = stroke
    ctx.stroke()
    ctx.restore()
}

function plate(ctx, x, y, rx, ry, tilt, palette) {
    ctx.save()
    ctx.translate(x, y)
    ctx.rotate(tilt)
    ctx.scale(1, ry / rx)
    const satin = ctx.createLinearGradient(-rx, -rx, rx, rx)
    satin.addColorStop(0, "#e1ecef")
    satin.addColorStop(0.18, palette[1])
    satin.addColorStop(0.52, "#253236")
    satin.addColorStop(1, "#0b1115")
    ctx.beginPath()
    ctx.arc(0, 0, rx, 0, 2 * Math.PI)
    ctx.fillStyle = satin
    ctx.fill()
    ctx.strokeStyle = "#a9bec4"
    ctx.lineWidth = 1.6
    ctx.stroke()
    ctx.restore()
}

function drawRadio(ctx, w, h, palette, seed, phase, excursion, torque) {
    const motion = Math.sin(phase * 0.3) * excursion
    const tilt = (seed.z - 0.5) * 0.9 + motion * 0.1 + torque
    ctx.save()
    ctx.translate(w / 2, h / 2)
    ctx.rotate(tilt)
    const ring = "#b1c6c8"
    oval(ctx, 0, -h * 0.02, w * 0.43, h * 0.33, -0.5 + motion * 0.12, -2.6, 2.4, ring, 2)
    plate(ctx, -w * (0.25 - seed.x * 0.14), -h * 0.19, w * 0.19, h * 0.08, -0.52, palette)
    plate(ctx, w * 0.20, h * (0.15 - seed.z * 0.08), w * 0.20, h * 0.11, 0.54, palette)
    plate(ctx, -w * 0.04, -h * 0.30, w * 0.13, h * 0.04, -0.22, palette)
    oval(ctx, 0, 0, w * 0.38, h * 0.20, 0.4 - motion * 0.14, -2.8, 2.85, ring, 1.4)
    oval(ctx, -w * 0.02, h * 0.32, w * (0.23 + 0.06 * seed.w), h * 0.035, -0.09, -2.55, 2.55, ring, 2)
    ctx.restore()
}

function block(ctx, x, y, w, h, depth, palette) {
    const face = ctx.createLinearGradient(x, y, x + w, y)
    face.addColorStop(0, palette[0])
    face.addColorStop(0.07, "#183034")
    face.addColorStop(1, "#060e14")
    ctx.strokeStyle = palette[0]
    ctx.lineWidth = 0.8
    ctx.fillStyle = face
    ctx.fillRect(x, y, w, h)
    ctx.strokeRect(x, y, w, h)
    ctx.fillStyle = "#0e1b21"
    ctx.beginPath()
    ctx.moveTo(x + w, y)
    ctx.lineTo(x + w + depth, y - depth * 0.55)
    ctx.lineTo(x + w + depth, y + h - depth * 0.55)
    ctx.lineTo(x + w, y + h)
    ctx.closePath()
    ctx.fill()
    ctx.stroke()
}

function drawClub(ctx, w, h, palette, seed, phase, excursion) {
    const shift = Math.sin(phase * 0.15) * 4 * excursion
    ctx.save()
    ctx.translate(w * 0.5, h * 0.45)
    ctx.rotate((seed.z - 0.35) * 0.65 + shift * 0.009)
    ctx.lineWidth = 2
    ctx.strokeStyle = palette[0]
    ctx.strokeRect(-w * 0.21, -h * 0.28, w * 0.44, h * 0.50)
    ctx.rotate(0.22 + seed.x * 0.35)
    ctx.strokeStyle = palette[1]
    ctx.strokeRect(-w * 0.18, -h * 0.22, w * 0.38, h * 0.41)
    ctx.fillStyle = palette[0]
    for (let i = 0; i < 3; ++i)
        ctx.fillRect(-w * 0.12 + i * w * 0.12, -h * 0.27, 1.6, h * 0.22)
    ctx.restore()
    block(ctx, w * (0.12 + seed.x * 0.10) + shift, h * 0.32,
          w * 0.14, h * 0.55, w * 0.035, palette)
    block(ctx, w * (0.62 + seed.y * 0.08) - shift, h * 0.48,
          w * 0.18, h * 0.33, w * 0.045, palette)
    block(ctx, w * 0.23, h * 0.16, w * 0.47, h * 0.03, w * 0.018, palette)
}

function drawFestival(ctx, w, h, palette, phase, dynamics) {
    ctx.save()
    ctx.fillStyle = "#080b19"
    ctx.fillRect(0, 0, w, h)
    ctx.globalCompositeOperation = "screen"
    for (let index = 0; index < 7; ++index) {
        const angle = phase * 0.20 + index * 2 * Math.PI / 7
        const swing = Math.sin(angle)
        const x = (0.5 + (0.18 + 0.28 * dynamics) * swing) * w
        const y = (0.5 + (0.16 + 0.24 * dynamics) * Math.cos(angle * 0.8)) * h
        const tint = palette[index % 3]
        const glow = ctx.createRadialGradient(x, y, 0, x, y, w * 0.43)
        glow.addColorStop(0, tint)
        glow.addColorStop(1, "transparent")
        ctx.globalAlpha = 119 / 255
        ctx.fillStyle = glow
        ctx.fillRect(x - w * 0.43, y - w * 0.43, w * 0.86, w * 0.86)
        ctx.globalAlpha = 136 / 255
        ctx.lineWidth = 0.65
        ctx.strokeStyle = tint
        ctx.beginPath()
        ctx.moveTo(0.5 * w, 0.72 * h)
        ctx.lineTo(x + swing * 0.3 * w, y - 0.4 * h)
        ctx.stroke()
    }
    ctx.restore()
}

function drawContact(ctx, w, h, palette, touches, clock) {
    ctx.save()
    ctx.globalCompositeOperation = "screen"
    for (const touch of touches) {
        const x = (touch.x + 1) * w / 2
        const y = (1 - touch.y) * h / 2
        const radius = w * 0.12
        ctx.globalAlpha = Math.min(1, touch.strength * 0.25) * Math.exp(-1.8 * (clock - touch.at))
        const glow = ctx.createRadialGradient(x, y, 0, x, y, radius)
        glow.addColorStop(0, palette[2])
        glow.addColorStop(1, "transparent")
        ctx.fillStyle = glow
        ctx.fillRect(x - radius, y - radius, 2 * radius, 2 * radius)
    }
    ctx.restore()
}

function paint(ctx, persona, w, h, palette, seed, phase, dynamics, excursion, touches, clock) {
    if (persona === "festival_dj") {
        drawFestival(ctx, w, h, palette, phase, dynamics)
    } else if (persona === "radio_dj") {
        let torque = 0
        for (const touch of touches) {
            const dx = touch.x + 0.2
            const dy = touch.y - 0.3
            torque -= 0.10 * touch.strength * Math.exp(-4 * (dx * dx + dy * dy) - 1.8 * (clock - touch.at))
        }
        drawRadio(ctx, w, h, palette, seed, phase, excursion, torque)
    } else if (persona === "club_dj") {
        drawClub(ctx, w, h, palette, seed, phase, excursion)
    }
    if (touches.length)
        drawContact(ctx, w, h, palette, touches, clock)
}

// The wide scene's three foreground pools and free bubbles projected into the
// square field. The curved studio bands give the liquid a visible surface.
function drawHome(ctx, w, h, palette, c, time, excursion) {
    const eye = 4.28
    const focal = h * 0.5 * (2.6 / 1.05)
    function pool(x, y, z, radius, elongation, tilt) {
        const f = focal / (eye - z)
        const r = radius * f
        ctx.save()
        ctx.translate(w / 2 + x * f, h / 2 - y * f)
        ctx.rotate(tilt)
        ctx.scale(1, elongation)
        const light = ctx.createRadialGradient(-r * 0.28, -r * 0.34, r * 0.025, 0, 0, r)
        light.addColorStop(0, "#c0f6f7")
        light.addColorStop(0.13, palette[0])
        light.addColorStop(0.41, "#0c4247")
        light.addColorStop(0.85, "#0a1c24")
        light.addColorStop(1, palette[0])
        ctx.beginPath()
        ctx.arc(0, 0, r, 0, 2 * Math.PI)
        ctx.fillStyle = light
        ctx.fill()
        ctx.clip()
        ctx.lineWidth = Math.max(0.65, r * 0.085)
        ctx.strokeStyle = palette[1]
        ctx.beginPath()
        ctx.moveTo(-r * 0.48, -r * 1.12)
        ctx.bezierCurveTo(r * 0.04, -r * 0.62, r * 0.23, r * 0.36, -r * 0.34, r * 1.08)
        ctx.stroke()
        ctx.strokeStyle = palette[0]
        ctx.beginPath()
        ctx.moveTo(r * 0.40, -r * 1.10)
        ctx.bezierCurveTo(-r * 0.73, -r * 0.55, r * 0.27, r * 0.36, r * 0.69, r * 0.87)
        ctx.stroke()
        ctx.restore()
    }
    const group = Math.min(1, Math.max(0, (c.y - 0.15) / 0.65))
    const shift = (c.x - 0.5) * 0.65
    pool(-0.95, -2.05 + Math.sin(time * 0.20) * 0.12, 0.25, 1.20, 1, -0.05)
    pool(1.38, 1.78, -0.30, 0.96, 1, 0.12)
    if (group > 0.63) {
        pool(-0.42 + shift, 0.88 + Math.sin(time * 0.35) * 0.12 * excursion, 0, 0.72, 1.05, -0.6)
        pool(
            0.06 + shift + group * 0.45, 0.51 - group * 0.25, 0.08 + Math.cos(time * 0.43) * 0.12 * excursion,
            0.5 + c.y * 0.10, 1.1, 0.45)
    }
    else {pool(-0.18 + shift, 0.64 + Math.sin(time * 0.35) * 0.12 * excursion, 0.10, 0.70, 1.6, -0.55)} pool(
        0.70 + Math.sin(time * 0.54 + c.w * 6) * 0.10, 1.17, 0.40, 0.13, 1, 0.1)
    pool(0.73, -1.06 + Math.cos(time * 0.48) * 0.12, 0.55, 0.19 + c.w * 0.06, 1, 0.4)
    pool(-0.80 + Math.cos(time * 0.40) * 0.08, -0.10, 0.45, 0.09, 1, -0.4)
}
