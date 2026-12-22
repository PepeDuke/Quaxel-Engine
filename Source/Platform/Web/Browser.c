#include <emscripten.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <uchar.h>

// Input lives in wasm memory so polling 256 keys costs no JS calls.
static int input_state[264];

// Duck strings cross the C ABI as zero-terminated UTF-16.
// Files persist through browser.js, which wraps FS.close and FS.unlink.
EM_JS_DEPS(qx_strings, "$UTF16ToString,$FS");

EM_JS(void, qx_set_frame_rate_limit, (int fps), {
    Quaxel.frameRateLimit = fps;
});

// Events only arrive while the game waits for a frame, so one copy per frame is exact.
EM_ASYNC_JS(int, qx_wait_frame, (int *state), {
    await new Promise(requestAnimationFrame);
    Quaxel.copyInput(HEAP32, Number(state) / 4);
    return 1;
});
int qx_frame(void) { return qx_wait_frame(input_state); }
// Opening and resizing change the size the game reads before its next frame.
EM_JS(int, qx_open_window, (const char16_t *title, int w, int h, int *state), {
    document.title = UTF16ToString(Number(title));
    const result = Quaxel.resize(w,h);
    Quaxel.copyInput(HEAP32, Number(state) / 4);
    return result;
});
EM_JS(int, qx_resize_window, (int w, int h, int *state), {
    const result = Quaxel.resize(w,h);
    Quaxel.copyInput(HEAP32, Number(state) / 4);
    return result;
});
int qx_window(const char16_t *title, int w, int h) { return qx_open_window(title, w, h, input_state); }
int qx_resize(int w, int h) { return qx_resize_window(w, h, input_state); }
EM_JS(int, qx_icon, (const char16_t *path), { return Quaxel.icon(UTF16ToString(Number(path)), FS); });
// Pasting arrives as a browser paste event, kept until the game takes it.
EM_JS(int, qx_read_clipboard, (char16_t *out, int max), {
    const text = Quaxel.pasted || '';
    Quaxel.pasted = '';
    const n = Math.min(text.length, max);
    const at = Number(out) / 2;
    for (let i = 0; i < n; i++) HEAPU16[at + i] = text.charCodeAt(i);
    return n;
});
EM_JS(int, qx_write_clipboard, (const char16_t *text), {
    if (!navigator.clipboard) return 0;
    navigator.clipboard.writeText(UTF16ToString(Number(text))).catch(() => {});
    return 1;
});
// Opens a web page in a new tab, which gets no hold on this one.
EM_JS(int, qx_open_page, (const char16_t *url), {
    window.open(UTF16ToString(Number(url)), '_blank', 'noopener,noreferrer');
    return 1;
});
// Opens a page in its own window, keeping a hold on it to hand it a message.
EM_JS(int, qx_open_popup, (const char16_t *url, const char16_t *message), {
    return Quaxel.openWindow(UTF16ToString(Number(url)), UTF16ToString(Number(message))) ? 1 : 0;
});
// Typed characters and editing keys, queued by browser.js in the order they came.
EM_JS(int, qx_take_text, (void), {
    const queue = Quaxel.textQueue;
    return queue && queue.length ? queue.shift() : 0;
});
EM_JS(void, qx_clear_text, (void), { Quaxel.textQueue = []; });
EM_JS(void, qx_push_text, (int code), {
    (Quaxel.textQueue ||= []).push(code);
});
int qx_input(int index) {
    if (index < 0 || index >= 264) return 0;
    int value = input_state[index];
    // Wheel notches and the stall flag are consumed by reading them.
    if (index == 260 || index == 263) input_state[index] = 0;
    return value;
}
EM_JS(int, qx_audio, (int action, const short *samples), {
    return Quaxel.audio(action, HEAP16, Number(samples) / 2);
});
EM_JS(int, qx_start_timing, (void), { return Quaxel.graphics.profiler.startTiming() ? 1 : 0; });
EM_ASYNC_JS(int, qx_finish_timing, (void), { return await Quaxel.graphics.profiler.finishTiming(); });
EM_JS(double, qx_frame_ms, (int i), { return Quaxel.graphics.profiler.timedFrames[i]; });
EM_JS(int, qx_start, (void), { return Quaxel.graphics.start(); });
// Duck fills one mapping and immediately unmaps it. The GPU owns persistent volume data.
static int *staging;
static int capacity, mapped_words, handles;
static int map_words(int words, void **mapped) {
    *mapped = NULL;
    if (words < 0) return 0;
    if (!staging || capacity < words) {
        int *next = realloc(staging, (size_t)(words ? words : 1) * sizeof(int));
        if (!next) return 0;
        staging = next;
        capacity = words;
    }
    *mapped = staging;
    mapped_words = words;
    return 1;
}
int qx_map(int previous, int words, void **mapped) {
    if (previous >= handles || !map_words(words, mapped)) return -1;
    return previous < 0 ? handles++ : previous;
}
int qx_map_atlas(int words, void **mapped) { return map_words(words, mapped); }
EM_JS(void, qx_upload_words, (int handle, const int *data, int words), {
    const start = Number(data) / 4;
    Quaxel.graphics.upload(handle, HEAP32.subarray(start,start+words));
});
void qx_upload(int handle) {
    qx_upload_words(handle, staging, mapped_words);
}
EM_JS(void, qx_bounds, (int handle, int low, int high), {
    Quaxel.graphics.setBounds(handle, low, high);
});
EM_JS(int, qx_begin, (const float *matrix), {
    return Quaxel.graphics.begin(matrix ? HEAPF32.subarray(Number(matrix)/4,Number(matrix)/4+16) : null);
});
EM_JS(int, qx_trace, (int handle,const float *matrix,float l,float t,float r,float b,const float *axes,int fade), {
    return Quaxel.graphics.trace(handle,HEAPF32.slice(Number(matrix)/4,Number(matrix)/4+16),
        l,t,r,b,HEAPF32.slice(Number(axes)/4,Number(axes)/4+9),fade);
});
EM_JS(void, qx_windows, (const float *data,int count), {
    Quaxel.graphics.windows=HEAPF32.slice(Number(data)/4,Number(data)/4+Math.min(count,8)*8);
});
EM_JS(int, qx_point, (const float *data), {
    Quaxel.graphics.points.push(HEAPF32.slice(Number(data)/4,Number(data)/4+8));
    return 1;
});
EM_JS(int, qx_ground_mark, (const uint32_t *data), {
    return Quaxel.graphics.groundMark(HEAPU32.subarray(Number(data)/4,Number(data)/4+16));
});
EM_JS(int, qx_light, (const float *matrix,const float *lighting), {
    return Quaxel.graphics.light(HEAPF32.subarray(Number(matrix)/4,Number(matrix)/4+16),
        HEAPF32.subarray(Number(lighting)/4,Number(lighting)/4+16));
});
EM_JS(int, qx_ui, (int x,int y,int w,int h,unsigned color,unsigned first,unsigned last,int cell), {
    return Quaxel.graphics.ui(x,y,w,h,color>>>0,first>>>0,last>>>0,cell);
});
EM_JS(int, qx_mesh, (const float *vertices,int n,const uint32_t *indices,int count), {
    return Quaxel.graphics.mesh(HEAPF32.subarray(Number(vertices)/4,Number(vertices)/4+n*6),
        HEAPU32.subarray(Number(indices)/4,Number(indices)/4+count));
});
EM_JS(int, qx_draw, (int mesh,const float *matrix), {
    return Quaxel.graphics.draw(mesh,HEAPF32.subarray(Number(matrix)/4,Number(matrix)/4+16));
});
EM_JS(int, qx_end, (void), { return Quaxel.graphics.end(); });
EM_JS(void, stop_graphics, (void), { Quaxel.graphics.stop(); });

void qx_stop(void) {
    stop_graphics();

    free(staging);
    staging = NULL;
    handles = capacity = 0;
}

EM_JS(int, qx_caster, (int handle, const float *matrix, const float *bounds), {
    const offset=Number(matrix)/4;
    Quaxel.graphics.casters.push({handle,matrix:HEAPF32.slice(offset,offset+16),
        bounds:bounds ? HEAPF32.slice(Number(bounds)/4,Number(bounds)/4+6) : null});
    return 1;
});

EM_JS(int, qx_pages, (int pages), { return Quaxel.graphics.ensurePages(pages); });
EM_JS(int, qx_reset, (int slot), { return Quaxel.graphics.resetEffect(slot); });
EM_JS(int, qx_params, (int slot,const void *data,int bytes), {
    return Quaxel.graphics.effectParams(slot,HEAPU8.subarray(Number(data),Number(data)+bytes));
});
EM_JS(int, qx_bake, (int slot,int volume,const float *matrix,int x,int y,int z), {
    return Quaxel.graphics.bake(slot,volume,HEAPF32.subarray(Number(matrix)/4,Number(matrix)/4+16),x,y,z);
});
EM_JS(int, qx_simulate, (int slot,int step,float seconds), {
    return Quaxel.graphics.simulate(slot,step,seconds);
});
EM_JS(int, qx_stamp, (int slot,int tick), { return Quaxel.graphics.stamp(slot,tick); });
EM_ASYNC_JS(int, qx_read_slot, (int slot,int words,void *destination), {
    if (!destination) return 0;
    const result=await Quaxel.graphics.readSlot(slot,words);
    if (!result) return 0;
    HEAPU32.set(result,Number(destination)/4);
    return 1;
});
