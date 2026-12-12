#version 440
// Radio, Club and Festival geometry from Apple 85db0b27 VibeScape.metal.
// The Pi draws one confirmed world at a time with a bounded 48-step solid pass.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 resolutionTime;
    vec4 composition;
    vec4 paletteMotion;
    vec4 shape;
    vec4 secondary;
    vec4 accent;
    vec4 style;
    vec4 touch0;
    vec4 touch1;
    vec4 touch2;
    vec4 touch3;
};
vec3 rotX(vec3 p, float a) {
    float c = cos(a), s = sin(a);
    return vec3(p.x, c * p.y - s * p.z, s * p.y + c * p.z);
}
vec3 rotY(vec3 p, float a) {
    float c = cos(a), s = sin(a);
    return vec3(c * p.x + s * p.z, p.y, -s * p.x + c * p.z);
}
vec3 rotZ(vec3 p, float a) {
    float c = cos(a), s = sin(a);
    return vec3(c * p.x - s * p.y, s * p.x + c * p.y, p.z);
}
float screenImpulse(vec2 point, vec4 touch) {
    if (touch.w < 0.5)
        return 0;
    float r = length(point - touch.xy), onset = touch.w > 1.0 ? 0.08 : 0.16;
    return -0.075 * touch.w * exp(-r * r / 0.045) * smoothstep(0.0, onset, touch.z) * exp(-touch.z * 1.8) *
           (1 - smoothstep(2.0, 2.6, touch.z));
}
float combinedImpulse(vec2 p) {
    if (max(max(touch0.w, touch1.w), max(touch2.w, touch3.w)) < 0.5)
        return 0;
    float v = screenImpulse(p, touch0) + screenImpulse(p, touch1) + screenImpulse(p, touch2) +
              screenImpulse(p, touch3);
    float limit = 0.10 * max(1.0, max(max(touch0.w, touch1.w), max(touch2.w, touch3.w)));
    return limit * tanh(v / limit);
}
vec3 primaryColor() {
    return pow(paletteMotion.xyz, vec3(2.2));
}
vec3 secondaryColor() {
    return pow(secondary.xyz, vec3(2.2));
}
vec3 accentColor() {
    return pow(accent.xyz, vec3(2.2));
}
vec3 studio(vec3 r) {
    float sharp = mix(85.0, 18.0, shape.y);
    float l = max(dot(r, normalize(vec3(-0.8, 0.25, 0.6))), 0.0);
    float rr = max(dot(r, normalize(vec3(0.8, -0.15, 0.6))), 0.0);
    float top = max(dot(r, normalize(vec3(0.1, 0.95, 0.15))), 0.0);
    vec3 col = secondaryColor() * 0.014;
    col += primaryColor() * (pow(l, sharp) * 8.0 + pow(l, 6.0) * 0.5);
    col += secondaryColor() * (pow(rr, sharp * 0.7) * 7.0 + pow(rr, 5.0) * 0.3);
    col += accentColor() * (pow(top, sharp * 0.5) * 6.0 + pow(top, 8.0) * 0.35);
    col += primaryColor() * exp(-pow(abs(r.x + 0.45 * r.y - 0.12), 2.0) * 150.0) * 4;
    col += secondaryColor() * exp(-pow(abs(r.x - 0.55 * r.y + 0.22), 2.0) * 180.0) * 3.2;
    return col +
           vec3(0.7, 0.8, 1) * pow(max(dot(r, normalize(vec3(-0.25, 0.5, 0.8))), 0.0), sharp * 2) * 0.25;
}
float cylinder(vec3 p, float r, float h) {
    vec2 d = abs(vec2(length(p.xz), p.y)) - vec2(r, h);
    return min(max(d.x, d.y), 0.0) + length(max(d, 0.0));
}
float hoop(vec3 p, float r, float tube, float arc) {
    float d = length(vec2(length(p.xz) - r, p.y)) - tube;
    return max(d, (abs(atan(p.z, p.x)) - arc) * r * 0.7);
}
float radioField(vec3 p, float t) {
    vec4 c = composition;
    float ex = style.w, evo = style.x;
    p = rotZ(p, (c.z - 0.5) * 1.4);
    p.x *= mix(0.82, 1.20, c.y);
    p.y *= mix(0.78, 1.22, c.w);
    float torque = combinedImpulse(vec2(-0.2, 0.3)) * 1.4;
    p = rotY(p, (c.x - 0.5) * 0.35 + sin(t * 0.12) * 0.12 * style.y);
    vec3 q = rotZ(rotX(p - vec3(-0.95 + 0.75 * c.x, 0.85 - 1.2 * c.y, 0.12), 0.4 + 0.3 * sin(t * 0.31) * ex),
                  -0.28 + c.y * 0.4 + torque);
    q.y -= (0.06 + 0.20 * shape.z) * (q.x * q.x - 0.35 * q.z * q.z);
    float d = cylinder(q, 0.43 + c.z * 0.40, 0.035) - 0.012;
    q = rotZ(rotX(p - vec3(0.25 + 0.70 * c.x, -0.75 + 0.85 * c.z, -0.18), 0.65 + 0.22 * cos(t * 0.27) * ex),
             0.5 - t * 0.10);
    q.y -= (0.06 + 0.20 * shape.z) * (q.z * q.z + 0.25 * q.x * q.x);
    d = min(d, cylinder(q, 0.44 + c.y * 0.40, 0.026) - 0.012);
    q = rotZ(rotX(p - vec3(-0.15 + 0.3 * c.z, 0.70 + 0.4 * c.x, -0.45), 0.45 + 0.15 * sin(t * 0.22) * ex),
             -0.4 + t * 0.08);
    q.y -= (0.04 + 0.14 * shape.z) * q.x * q.x;
    d = min(d, cylinder(q, 0.30 + c.z * 0.28, 0.022) - 0.008);
    q = rotZ(rotX(p - vec3(-0.06, 0.10, -0.12), 0.65 + t * 0.09 + 0.18 * sin(t * 0.21) * evo),
             0.35 + 0.25 * sin(t * 0.18));
    d = min(d, hoop(q, 1.05 + c.w * 0.36, 0.028, 2.35 + c.y * 0.55));
    q = rotX(rotZ(p - vec3(0.12, -0.1, 0.18), -0.55 - t * 0.11 + 0.14 * sin(t * 0.19) * evo),
             0.85 + 0.25 * cos(t * 0.20));
    d = min(d, hoop(q, 1.02, 0.028, 2.85));
    q = rotZ(p - vec3(-0.23, -1.05, -0.20), 0.12 + 0.14 * sin(t * 0.2) * ex);
    d = min(d, hoop(rotX(q, 0.30), 0.80, 0.022, 2.55));
    q = rotZ(rotX(p - vec3(0.45, 0.24, -0.35), 0.55), 0.7 + sin(t * 0.17) * 0.4 * ex);
    d = min(d, cylinder(q, 0.016, 1.10));
    d = min(d, length(p - vec3(0.95, 0.86 + 0.10 * sin(t * 0.27), 0.40)) - 0.16);
    return min(d, length(p - vec3(-0.44, -0.77, 0.28)) - 0.09);
}
float box(vec3 p, vec3 b) {
    vec3 q = abs(p) - b;
    return length(max(q, 0.0)) + min(max(q.x, max(q.y, q.z)), 0.0);
}
float boxEdge(vec3 p, vec3 b) {
    vec3 q = abs(abs(p) - b);
    return min(max(q.x, q.y), min(max(q.x, q.z), max(q.y, q.z)));
}
float frameBox(vec3 p, vec3 b, float width) {
    return max(box(p, b), -box(p, vec3(b.xy - width, b.z + 0.1)));
}
vec2 clubField(vec3 p, float t) {
    vec4 c = composition;
    float ex = style.w;
    p = rotY(p, 0.12 * sin(t * 0.14) * style.y + (c.w - 0.5) * 0.85);
    vec3 qa = rotY(p - vec3(-1.0 + 0.40 * c.z + sin(t * 0.15) * 0.12 * ex, -0.52 + c.x * 0.80, 0.15),
                   0.08 + c.x * 0.16);
    vec3 ba = vec3(0.23 + 0.15 * c.x, 0.65 + c.y * 0.75, 0.36);
    float d = box(qa, ba), edge = boxEdge(qa, ba);
    vec3 qb = rotY(
        p - vec3(0.50 + c.y * 0.65 + cos(t * 0.17) * 0.16 * ex, -0.80 + c.z * 0.6, -0.10 - c.x * 0.9), -0.2);
    vec3 bb = vec3(0.34, 0.55 + c.x * 0.4, 0.28);
    float candidate = box(qb, bb);
    if (candidate < d) {
        d = candidate;
        edge = boxEdge(qb, bb);
    }
    vec3 qc = rotZ(p - vec3(-0.50 + c.x, 0.14, -0.95 - c.w), 0.06 * sin(t * 0.18) * ex);
    vec3 bc = vec3(0.75 + c.z * 0.50, 0.80 + c.y * 0.55, 0.065);
    candidate = frameBox(qc, bc, 0.065);
    if (candidate < d) {
        d = candidate;
        edge = min(boxEdge(qc, bc), boxEdge(qc, vec3(bc.xy - 0.065, bc.z)));
    }
    vec3 qd = rotZ(rotY(p - vec3(-0.85 + c.y * 1.7, -0.35 + c.w * 1.1, -1.7 - c.z * 1.0), 0.15 + c.x * 0.25),
                   0.05 + c.z * 0.70 + 0.08 * cos(t * 0.16) * style.x);
    vec3 bd = vec3(0.60 + c.x * 0.3, 0.85, 0.065);
    candidate = frameBox(qd, bd, 0.045);
    if (candidate < d) {
        d = candidate;
        edge = min(boxEdge(qd, bd), boxEdge(qd, vec3(bd.xy - 0.045, bd.z)));
    }
    vec3 qe = rotZ(rotY(p - vec3(-0.20, 1.33, -0.6), 0.25), 0.15 * sin(t * 0.14));
    vec3 be = vec3(1.25, 0.075, 0.22);
    candidate = box(qe, be);
    if (candidate < d) {
        d = candidate;
        edge = boxEdge(qe, be);
    }
    vec3 qf = rotZ(rotX(p - vec3(1.35, 0.78, -1.0), 0.20), 0.3 + c.z * 0.3 + sin(t * 0.16) * 0.10 * ex);
    candidate = frameBox(qf, vec3(0.45, 0.55, 0.05), 0.035);
    if (candidate < d) {
        d = candidate;
        edge = min(boxEdge(qf, vec3(0.45, 0.55, 0.05)), boxEdge(qf, vec3(0.415, 0.515, 0.05)));
    }
    // A suspended lattice occupies different space as the composition evolves.
    for (int j = 0; j < 3; ++j) {
        vec3 qg =
            rotZ(rotY(p - vec3(-0.85 + 0.5 * float(j), 0.65, -1.5), 0.30), 0.25 + c.x * 0.7 + 0.22 * shape.z);
        vec3 bg = vec3(0.022, 0.45 + c.w * 0.35, 0.045);
        candidate = box(qg, bg);
        if (candidate < d) {
            d = candidate;
            edge = boxEdge(qg, bg);
        }
    }
    return p.y + 1.32 < d ? vec2(p.y + 1.32, 100) : vec2(d, edge);
}

float field(vec3 p, float t, int family) {
    return family == 1 ? radioField(p, t) : clubField(p, t).x;
}
vec3 renderSolid(vec2 uv, float t, int family) {
    float aspect = resolutionTime.x / resolutionTime.y;
    float fit = max(0.0, 0.75 / aspect - 1.0) * 1.6;
    vec3 eye = vec3(0, 0, (family == 1 ? 3.35 + shape.x * 0.55 : 3.20 + shape.x * 0.60) + fit);
    vec3 ray = normalize(vec3(uv * 1.05, -2.6));
    float distance = 0, d = 0;
    for (int i = 0; i < 48; ++i) {
        d = field(eye + ray * distance, t, family);
        if (d < 0.0025 || distance > 10)
            break;
        distance += max(d * 0.78, 0.001);
    }
    vec3 col = mix(secondaryColor(), primaryColor(), 0.5) * 0.003;
    if (family == 2) {
        float floorLine = exp(-pow(abs(uv.y + 0.72), 2.0) * 300);
        col += mix(primaryColor(), accentColor(), 0.5) * floorLine * 0.12;
    }
    if (d < 0.006 && distance < 10) {
        vec3 p = eye + ray * distance;
        const float e = 0.002;
        vec3 n = normalize(vec3(field(p + vec3(e, 0, 0), t, family) - field(p - vec3(e, 0, 0), t, family),
                                field(p + vec3(0, e, 0), t, family) - field(p - vec3(0, e, 0), t, family),
                                field(p + vec3(0, 0, e), t, family) - field(p - vec3(0, 0, e), t, family)));
        float fresnel = pow(1 - max(dot(n, -ray), 0.0), 3.0);
        if (family == 1) {
            float diffuse = max(dot(n, normalize(vec3(-0.5, 0.8, 0.6))), 0.0);
            float brush = 0.94 + 0.06 * sin(p.y * 110 + p.z * 45);
            vec3 reflected = reflect(ray, n);
            float softbox = pow(max(dot(reflected, normalize(vec3(-0.35, 0.85, 0.40))), 0.0), 10.0) * 4.0 +
                            pow(max(dot(reflected, normalize(vec3(0.65, -0.35, 0.65))), 0.0), 16.0) * 3.5;
            col = (studio(reflected) * 0.85 + vec3(0.95, 0.96, 1.0) * softbox) * brush;
            col += mix(vec3(0.4), primaryColor(), 0.15) * (0.025 + diffuse * 0.10);
            // Broad neutral studio bands reveal the curved satin plate faces.
            col += vec3(0.82, 0.86, 0.90) * exp(-pow(abs(reflected.y - 0.20), 2.0) * 12.0) * 0.65;
            col += mix(primaryColor(), accentColor(), 0.5) * pow(fresnel, 2.0) * 0.12;
            col *= 0.82 + 0.18 * smoothstep(0.0, 0.6, field(p + n * 0.18, t, family));
        } else {
            float ed = clubField(p, t).y;
            float rim = exp(-ed * 90.0);
            col = studio(reflect(ray, n)) * 0.035 + secondaryColor() * 0.002;
            col += mix(primaryColor(), accentColor(), 0.5 + 0.45 * sin(p.y * 1.3 + p.z * 0.8)) * rim * 2.2;
            col += primaryColor() * pow(fresnel, 2.0) * 0.035;
            if (p.y < -1.30) {
                vec3 reflected = reflect(ray, n);
                float span = 0;
                for (int k = 0; k < 32; ++k) {
                    float stepDistance = clubField(p + n * 0.012 + reflected * span, t).x;
                    if (stepDistance < 0.003 || span > 8)
                        break;
                    span += max(stepDistance * 0.8, 0.002);
                }
                if (span < 8) {
                    vec3 rp = p + n * 0.012 + reflected * span;
                    float re = clubField(rp, t).y;
                    col += mix(primaryColor(), accentColor(), 0.5 + 0.4 * sin(rp.y + rp.z)) *
                           exp(-re * 65.0) * 0.35;
                }
                col += mix(primaryColor(), secondaryColor(), 0.5) * 0.004;
            }
        }
    }
    // Shared local contact response: controlled light over rigid materials.
    // It never bends architecture into liquid or persists as a scene patch.
    col += mix(primaryColor(), accentColor(), 0.5) * abs(combinedImpulse(uv)) * 3.5;
    col *= 0.68 + 0.32 * exp(-dot(uv, uv) * 0.23);
    return pow(max(col / (col + 0.65), vec3(0)), vec3(1.0 / 2.2));
}
vec3 renderFestivalLasers(vec2 uv) {
    vec2 size = resolutionTime.xy;
    // Mirror the original VibeCast fan in top-origin screen coordinates.
    vec2 pixel = vec2(uv.x, 1.0 - uv.y) * size;
    vec2 origin = vec2(0.5, 0.72) * size;
    float dynamics = paletteMotion.w;
    float time = resolutionTime.z * 0.20;

    vec3 color = vec3(8.0, 11.0, 25.0) / 255.0;
    for (int index = 0; index < 7; ++index) {
        float phase = time + float(index) * 6.2831853 / 7.0;
        float swing = sin(phase);
        vec2 glowCenter =
            vec2(0.5 + (0.18 + 0.28 * dynamics) * swing, 0.5 + (0.16 + 0.24 * dynamics) * cos(phase * 0.8)) *
            size;
        float glow = max(0.0, 1.0 - distance(pixel, glowCenter) / (size.x * 0.43));
        vec2 end = glowCenter + vec2(swing * 0.3, -0.4) * size;
        vec2 ray = end - origin;
        float along = clamp(dot(pixel - origin, ray) / max(dot(ray, ray), 1.0), 0.0, 1.0);
        float beam = 1.0 - smoothstep(0.4, 1.3, distance(pixel, origin + along * ray));
        vec3 tint = index == 0 || index == 3 || index == 6 ? paletteMotion.xyz
                    : index == 1 || index == 4             ? secondary.xyz
                                                           : accent.xyz;
        color += (1.0 - color) * tint * glow * (119.0 / 255.0);
        color += (1.0 - color) * tint * beam * (136.0 / 255.0);
    }
    vec2 centered = (uv * 2 - 1) * vec2(size.x / size.y, 1.0);
    color += (1.0 - color) * accent.xyz * abs(combinedImpulse(centered));
    return color;
}

void main() {
    vec2 uv = vec2(qt_TexCoord0.x, 1.0 - qt_TexCoord0.y);
    int family = int(resolutionTime.w);
    vec3 color;
    if (family == 3)
        color = renderFestivalLasers(uv);
    else
        color = renderSolid((uv * 2.0 - 1.0) * vec2(resolutionTime.x / resolutionTime.y, 1.0),
                            resolutionTime.z, family);
    fragColor = vec4(color, 1.0) * qt_Opacity;
}
