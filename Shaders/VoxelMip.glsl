// Negative entries encode the largest aligned empty cube containing this
// brick. Its side is a power of two, so the entry itself is the bit mask
// that rounds a cell down to the cube origin. Stop only if the clipped ray
// ends inside that cube. Otherwise retain the original 8-cell crossings:
// bypassing an internal plane can change the face selected at a corner.
bool emptyToEnd(int entry, ivec3 cell, ivec3 lastCell) {
    ivec3 changed = cell ^ lastCell;
    return entry < 0 && ((changed.x | changed.y | changed.z) & entry) == 0;
}
