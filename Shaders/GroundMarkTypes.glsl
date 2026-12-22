// One telegraph, 64 bytes, as QuaxelGroundMarkPacket writes it. The words that
// aren't numbers are kept as uint: a color read as a float can be a NaN, which
// a GPU may change.
struct GroundMark {
    vec4 v0;     // origin.xyz, outerRadius
    vec4 v1;     // endOrAim.xyz, innerRadius
    vec3 v2;     // charge, halfAngle, heightTolerance
    uint meta;   // shape | flags << 8
    uvec4 colors; // fill, edge, glint, pad (0xAARRGGBB)
};
