// The page's end of the MCP bridge (Docs/Mcp.md). Tools/Web/agent.py opens the
// page in a browser of its own and gives it quaxelHost over the DevTools
// protocol; no other page has that, so without it nothing listens.
//
// Only a debug build has any of this: emcc compiles this file with the profile's
// own optimization level, and Quaxel.Web.dkp sets MCP for debug alone. A profile
// that is optimized and still sets MCP fails to link instead of leaving it out.
#ifndef __OPTIMIZE__
#include <emscripten.h>
#include <stdint.h>
#include <uchar.h>

EM_JS(int, qx_agent_open, (const char16_t *pipe), {
    if (typeof quaxelHost !== 'function' || globalThis.quaxelAgent) return 0;
    const graphics = Quaxel.graphics;
    const agent = globalThis.quaxelAgent = {
        tell: message => quaxelHost(JSON.stringify(message)),
        incoming: [],
        offset: 0,
        gone: false,
        wanted: [],
        busy: [false, false, false, false],
        done: [],
        hear(text) { this.incoming.push(Uint8Array.fromBase64(text)); },
        // The canvases can only be read before the browser shows them, so the
        // copy is made at once. The game doesn't wait for the packing.
        async keep({slot, path, shrink}) {
            const {scene, overlay} = graphics;
            const width = Math.max(1, Math.floor(overlay.width / shrink));
            const height = Math.max(1, Math.floor(overlay.height / shrink));
            let ok = 0;
            try {
                const canvas = new OffscreenCanvas(width, height);
                const picture = canvas.getContext('2d', {alpha: false});
                picture.drawImage(scene, 0, 0, width, height);
                picture.drawImage(overlay, 0, 0, width, height);
                const blob = await canvas.convertToBlob(shrink > 1 ? {type: 'image/jpeg', quality: 0.85} : {type: 'image/png'});
                this.tell({op: 'write', path, data: new Uint8Array(await blob.arrayBuffer()).toBase64()});
                ok = 1;
            } catch (error) { console.error('Taking a picture', error); }
            this.busy[slot] = false;
            this.done.push([slot, ok, width, height]);
        }
    };
    const end = graphics.end;
    graphics.end = function() {
        const drawn = end.call(this);
        for (const wanted of agent.wanted.splice(0)) agent.keep(wanted);
        return drawn;
    };
    agent.tell({op: 'open', pipe: UTF16ToString(Number(pipe))});
    return 1;
});

EM_JS(int, qx_agent_read, (uint8_t *data, int capacity), {
    const agent = globalThis.quaxelAgent;
    const part = agent?.incoming[0];
    if (!part) return agent?.gone ? -1 : 0;
    const count = Math.min(capacity, part.length - agent.offset);
    HEAPU8.set(part.subarray(agent.offset, agent.offset + count), Number(data));
    agent.offset += count;
    if (agent.offset === part.length) {
        agent.incoming.shift();
        agent.offset = 0;
    }
    return count;
});

EM_JS(int, qx_agent_write, (const uint8_t *data, int count), {
    const at = Number(data);
    globalThis.quaxelAgent?.tell({op: 'send', data: HEAPU8.slice(at, at + count).toBase64()});
    return count;
});

EM_JS(int, qx_agent_request_picture, (const char16_t *path, int shrink), {
    const agent = globalThis.quaxelAgent;
    const slot = agent ? agent.busy.indexOf(false) : -1;
    if (slot < 0) return -1;
    agent.busy[slot] = true;
    agent.wanted.push({slot, path: UTF16ToString(Number(path)), shrink});
    return slot;
});

// Slot, whether it worked, width and height.
EM_JS(int, qx_agent_take_picture, (int *out), {
    const done = globalThis.quaxelAgent?.done.shift();
    if (!done) return 0;
    HEAP32.set(done, Number(out) / 4);
    return 1;
});

EM_JS(void, qx_agent_note, (const char16_t *path, const char16_t *text), {
    globalThis.quaxelAgent?.tell({op: 'note', path: UTF16ToString(Number(path)), text: UTF16ToString(Number(text))});
});

EM_JS(void, qx_agent_remove, (const char16_t *path), {
    globalThis.quaxelAgent?.tell({op: 'remove', path: UTF16ToString(Number(path))});
});
#endif
