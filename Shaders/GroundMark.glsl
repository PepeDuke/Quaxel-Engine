// The floor telegraphs painted on one pixel: shared by GroundMark.comp and the
// browser's voxel.frag (Source/Platform/Web), so both draw them alike. The
// includer declares its buffer of marks between the two halves:
//     #include "GroundMarkTypes.glsl"
//     layout(...) readonly buffer Marks { GroundMark marks[]; };
//     #include "GroundMark.glsl"

const uint SHAPE_CIRCLE = 0u;
const uint SHAPE_RING   = 1u;
const uint SHAPE_FAN    = 2u;
const uint SHAPE_LANE   = 3u;

const uint FLAG_PULL      = 1u;
const uint FLAG_OUTWARD   = 2u;
const uint FLAG_ARROWS    = 4u;
const uint FLAG_RECT_LANE = 8u;
const uint FLAG_NEXT_HIT  = 16u;

const float PI = 3.14159265;
const float TWO_PI = 6.28318530;

vec4 unpackArgb(uint c) {
    return vec4(
        float((c >> 16) & 255u),
        float((c >> 8) & 255u),
        float(c & 255u),
        float((c >> 24) & 255u)
    ) / 255.0;
}

// Distance from point p to line segment a..b in 2D.
float segDist(vec2 p, vec2 a, vec2 b) {
    vec2 ab = b - a;
    float l2 = dot(ab, ab);
    if (l2 < 1e-6) return length(p - a);
    float t = clamp(dot(p - a, ab) / l2, 0.0, 1.0);
    return length(p - (a + ab * t));
}

// Distance to a V-shaped chevron/barb with tip at tip, pointing along dir.
float chevronDist(vec2 p, vec2 tip, vec2 dir, float halfWidth, float backLen) {
    vec2 across = vec2(-dir.y, dir.x);
    vec2 root = tip - dir * backLen;
    float d1 = segDist(p, root - across * halfWidth, tip);
    float d2 = segDist(p, tip, root + across * halfWidth);
    return min(d1, d2);
}

void blendOver(inout vec3 dst, vec4 src) {
    dst = mix(dst, src.rgb, clamp(src.a, 0.0, 1.0));
}

// Paints the marks that cover a visible point of the world onto its display
// color. Gives whether any did. Only for faces that look up: walls and bodies
// (normal.y under GROUND_MARK_UP) are left alone.
const float GROUND_MARK_UP = 0.52;
bool paintGroundMarks(vec3 world, inout vec3 color, int count) {
    bool touched = false;

    for (int i = 0; i < count; ++i) {
        GroundMark m = marks[i];
        float heightTol = m.v2.z;
        if (abs(world.y - m.v0.y) > heightTol) continue;

        uint meta = m.meta;
        uint shape = meta & 255u;
        uint flags = (meta >> 8) & 255u;
        bool isPull = (flags & FLAG_PULL) != 0u;
        bool isOutward = (flags & FLAG_OUTWARD) != 0u;
        bool hasArrows = (flags & FLAG_ARROWS) != 0u;
        bool rectLane = (flags & FLAG_RECT_LANE) != 0u;
        bool nextHit = (flags & FLAG_NEXT_HIT) != 0u;

        float outerR = max(m.v0.w, 0.05);
        float innerR = max(m.v1.w, 0.0);
        float charge = clamp(m.v2.x, 0.0, 1.0);
        float halfAngle = m.v2.y;

        vec4 fillCol = unpackArgb(m.colors.x);
        vec4 edgeCol = unpackArgb(m.colors.y);
        vec4 glintCol = unpackArgb(m.colors.z);

        vec2 p = world.xz - m.v0.xz;
        float lineHalf = 0.055;
        float traceHalf = 0.045;

        if (shape == SHAPE_CIRCLE || shape == SHAPE_RING || shape == SHAPE_FAN) {
            float r = length(p);
            if (r > outerR + 0.25) continue;

            bool inAngle = true;
            float relAngle = 0.0;
            float sideEdgeD = 1e6;
            if (shape == SHAPE_FAN) {
                vec2 aim = m.v1.xz;
                float aimLen = length(aim);
                aim = aimLen > 1e-4 ? aim / aimLen : vec2(1.0, 0.0);
                vec2 leftDir = vec2(aim.x * cos(-halfAngle) - aim.y * sin(-halfAngle),
                                    aim.x * sin(-halfAngle) + aim.y * cos(-halfAngle));
                vec2 rightDir = vec2(aim.x * cos(halfAngle) - aim.y * sin(halfAngle),
                                     aim.x * sin(halfAngle) + aim.y * cos(halfAngle));
                float a = atan(p.y, p.x) - atan(aim.y, aim.x);
                a = mod(a + PI, TWO_PI) - PI;
                relAngle = a;
                inAngle = abs(a) <= halfAngle;
                sideEdgeD = min(segDist(p, vec2(0.0), leftDir * outerR),
                                segDist(p, vec2(0.0), rightDir * outerR));
            } else {
                relAngle = atan(p.y, p.x);
            }

            float minR = (shape == SHAPE_RING) ? innerR : 0.0;
            bool inside = inAngle && (r <= outerR) && (r >= minR);

            float outerRimD = inAngle ? abs(r - outerR) : 1e6;
            float innerRimD = (shape == SHAPE_RING && innerR > 0.0 && inAngle) ? abs(r - innerR) : 1e6;
            float borderD = min(outerRimD, sideEdgeD);

            if (!inside && borderD > lineHalf * 2.0 && innerRimD > lineHalf * 2.0) continue;

            touched = true;
            if (inside) {
                blendOver(color, fillCol);
            }

            // Outer rim (and fan side edges)
            if (borderD < lineHalf) {
                float aa = 1.0 - smoothstep(lineHalf * 0.55, lineHalf, borderD);
                vec4 ec = edgeCol;
                // Sweep charge highlight along the outer arc
                if (nextHit && outerRimD < lineHalf) {
                    float frac = (shape == SHAPE_FAN)
                        ? (relAngle + halfAngle) / max(2.0 * halfAngle, 1e-4)
                        : mod(relAngle + TWO_PI, TWO_PI) / TWO_PI;
                    if (frac < charge) ec = glintCol;
                }
                ec.a *= aa;
                blendOver(color, ec);
            }

            // Inner safe-eye rim for hollow rings
            if (innerRimD < lineHalf) {
                float aa = 1.0 - smoothstep(lineHalf * 0.55, lineHalf, innerRimD);
                vec4 ic = nextHit ? glintCol : edgeCol;
                ic.a *= aa;
                blendOver(color, ic);
            }

            // Animated charge wave + directional barbs inside the active shape
            if (nextHit && inside) {
                float startR = isPull ? outerR : minR;
                float endR = isPull ? max(minR, min(1.0, outerR * 0.25)) : outerR;
                float traceR = mix(startR, endR, charge);

                // Dashed moving charge ring
                float sectorCount = (shape == SHAPE_FAN) ? 8.0 : 16.0;
                float angNorm = (shape == SHAPE_FAN)
                    ? (relAngle + halfAngle) / max(2.0 * halfAngle, 1e-4)
                    : mod(relAngle + TWO_PI, TWO_PI) / TWO_PI;
                float segFrac = fract(angNorm * sectorCount);
                float traceD = abs(r - traceR);
                if (traceD < traceHalf && segFrac < 0.72) {
                    float aa = 1.0 - smoothstep(traceHalf * 0.5, traceHalf, traceD);
                    vec4 tc = edgeCol;
                    tc.a *= aa;
                    blendOver(color, tc);
                }

                // Directional barbs (inward for Pull, outward for Outward)
                if (isPull || isOutward) {
                    float barbCount = (shape == SHAPE_FAN) ? 6.0 : 12.0;
                    float span = (shape == SHAPE_FAN) ? (2.0 * halfAngle) : TWO_PI;
                    float stepA = span / barbCount;
                    float baseA = (shape == SHAPE_FAN)
                        ? atan(m.v1.z, m.v1.x) - halfAngle
                        : 0.0;
                    float localA = (shape == SHAPE_FAN)
                        ? (relAngle + halfAngle)
                        : mod(relAngle + TWO_PI, TWO_PI);
                    float idx = floor(localA / stepA + 0.5);
                    idx = clamp(idx, 0.0, barbCount);
                    float barbA = baseA + idx * stepA;
                    vec2 dir = vec2(cos(barbA), sin(barbA));
                    vec2 tip = dir * traceR;
                    vec2 barbDir = isPull ? -dir : dir;
                    float bd = chevronDist(p, tip, barbDir, 0.18, 0.36);
                    if (bd < traceHalf) {
                        float aa = 1.0 - smoothstep(traceHalf * 0.5, traceHalf, bd);
                        vec4 bc = glintCol;
                        bc.a *= aa;
                        blendOver(color, bc);
                    }
                }
            }
        } else if (shape == SHAPE_LANE) {
            vec2 span = m.v1.xz - m.v0.xz;
            float len = length(span);
            if (len < 1e-4) continue;
            vec2 along = span / len;
            vec2 side = vec2(-along.y, along.x);

            float u = dot(p, along);
            float v = dot(p, side);

            // Quick AABB reject
            if (u < -outerR - 0.25 || u > len + outerR + 0.25 || abs(v) > outerR + 0.25) continue;

            float sd;
            if (rectLane) {
                vec2 q = vec2(abs(u - len * 0.5) - len * 0.5, abs(v) - outerR);
                sd = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0);
            } else {
                float uClamped = clamp(u, 0.0, len);
                sd = length(vec2(u - uClamped, v)) - outerR;
            }

            if (sd > lineHalf * 2.0) continue;

            touched = true;
            if (sd <= 0.0) {
                blendOver(color, fillCol);
            }

            // Crisp lane border
            float borderD = abs(sd);
            if (borderD < lineHalf) {
                float aa = 1.0 - smoothstep(lineHalf * 0.55, lineHalf, borderD);
                vec4 ec = edgeCol;
                ec.a *= aa;
                blendOver(color, ec);
            }

            // Inner converging rails + travelling arrowheads along the lane
            if (nextHit && sd <= 0.0) {
                if (!rectLane) {
                    float traceR = outerR * (1.0 - charge);
                    float uClamped = clamp(u, 0.0, len);
                    float traceD = abs(length(vec2(u - uClamped, v)) - traceR);
                    if (traceD < traceHalf) {
                        float aa = 1.0 - smoothstep(traceHalf * 0.5, traceHalf, traceD);
                        vec4 tc = edgeCol;
                        tc.a *= aa;
                        blendOver(color, tc);
                    }
                }
                if (hasArrows) {
                    float spacing = max(1.4, len / 5.0);
                    float offset = fract(charge * 2.0) * spacing;
                    float slot = floor((u - offset) / spacing + 0.5);
                    float tipU = slot * spacing + offset;
                    if (tipU > 0.45 && tipU < len - 0.15) {
                        vec2 tip = along * tipU;
                        float bd = chevronDist(p, tip, along, outerR * 0.56, 0.46);
                        if (bd < traceHalf) {
                            float aa = 1.0 - smoothstep(traceHalf * 0.5, traceHalf, bd);
                            vec4 bc = glintCol;
                            bc.a *= aa;
                            blendOver(color, bc);
                        }
                    }
                }
            }
        }
    }

    return touched;
}
