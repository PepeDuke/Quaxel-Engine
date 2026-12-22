// What the game keeps in this browser. Some browsers refuse storage to a page
// embedded in another site: the game still runs, and keeps things until it closes.
//
// A host such as itch.io serves everyone's games from one address, so they all
// share one localStorage, and a game that clears it takes our saves along. There
// (shared) every file is copied to a database too, and comes back from it when
// all of ours are gone at once.
const Store = {
    local: (() => {
        try {
            localStorage.setItem('quaxel-probe', '1');
            localStorage.removeItem('quaxel-probe');
            return localStorage;
        } catch { return null; }
    })(),
    memory: new Map(),
    database: null,
    get(key) { return this.local ? this.local.getItem(key) : this.memory.get(key) ?? null; },
    // Throws when the browser has no room left.
    set(key, value) {
        if (this.local) this.local.setItem(key, value);
        else this.memory.set(key, value);
        this.copy(files => files.put(value, key));
    },
    remove(key) {
        if (this.local) this.local.removeItem(key);
        else this.memory.delete(key);
        this.copy(files => files.delete(key));
    },
    keys(prefix) { return (this.local ? Object.keys(this.local) : Array.from(this.memory.keys())).filter(key => key.startsWith(prefix)); },
    copy(change) {
        if (!this.database) return;
        try { change(this.database.transaction('files','readwrite').objectStore('files')); }
        catch (error) { console.warn('Copying a save', error); }
    },
    // Opens the copies, and puts them back if every file of this game is gone.
    async guard(prefix) {
        const answer = request => new Promise((done, failed) => {
            request.onsuccess = () => done(request.result);
            request.onerror = request.onblocked = () => failed(request.error);
        });
        try {
            const opening = indexedDB.open('quaxel-saves', 1);
            opening.onupgradeneeded = () => opening.result.createObjectStore('files');
            this.database = await answer(opening);
            const found = this.keys(prefix);
            if (found.length) {
                for (const key of found) this.copy(files => files.put(this.get(key), key));
                return;
            }
            const files = this.database.transaction('files').objectStore('files');
            const range = IDBKeyRange.bound(prefix, prefix + '\uffff');
            const [keys, values] = await Promise.all([answer(files.getAllKeys(range)), answer(files.getAll(range))]);
            keys.forEach((key, i) => this.set(key, values[i]));
        } catch (error) { console.warn('No second copy of saves here', error); }
    }
};

const Quaxel = {
    graphics: new BrowserGraphics(document.querySelector('#scene'), document.querySelector('#overlay')),
    state: new Int32Array(264),
    // Presses and releases since the last frame, and what that frame showed:
    // a click or tap shorter than a frame must still be seen, for one frame,
    // where it was made (the same rules as Source/Platform/Windows/HeldInput.dk).
    pressed: new Uint8Array(258),
    lifted: new Uint8Array(258),
    shown: new Uint8Array(258),
    pressAt: [0, 0],
    hold(index, down) {
        const was = this.state[index];
        this.state[index] = Number(down);
        if (down && !was) {
            this.pressed[index] = 1;
            if (index >= 256) this.pressAt = [this.state[258], this.state[259]];
        }
        if (!down && was) this.lifted[index] = 1;
    },
    letGo(from, to) {
        for (const held of [this.state, this.pressed, this.lifted, this.shown]) held.fill(0, from, to);
    },
    showHeld(heap, at) {
        const {state, pressed, lifted, shown} = this;
        for (let i = 0; i < 258; i++) {
            if (shown[i]) {
                shown[i] = Number(state[i] && !lifted[i]);
                lifted[i] = 0;
                if (shown[i]) pressed[i] = 0;
            } else {
                shown[i] = Number(state[i] || pressed[i]);
                if (i >= 256 && pressed[i]) [heap[at + 258], heap[at + 259]] = this.pressAt;
                pressed[i] = 0;
                if (!shown[i]) lifted[i] = 0;
            }
            heap[at + i] = shown[i];
        }
    },
    audioContext: null,
    nextAudio: 0,
    requestedWidth: 960,
    requestedHeight: 540,
    renderScale: '1',

    // Opens a page in a window of its own. When it says it's ready, it alone gets
    // the message: any other page that ends up in that window has another origin.
    openWindow(url, message) {
        const origin = new URL(url).origin;
        const opened = window.open(url, '_blank', 'popup,width=460,height=640');
        if (!opened) return false;
        removeEventListener('message', this.windowAsks);
        this.windowAsks = event => {
            if (event.source === opened && event.origin === origin && event.data === 'quaxel-window-ready') opened.postMessage({quaxelMessage: message}, origin);
        };
        addEventListener('message', this.windowAsks);
        return true;
    },

    // Copies held state into the game's memory. Wheel notches and the stall
    // flag accumulate there until the game reads them.
    copyInput(heap, at) {
        const state = this.state;
        heap[at + 258] = state[258];
        heap[at + 259] = state[259];
        this.showHeld(heap, at);
        heap[at + 260] += state[260];
        heap[at + 261] = state[261];
        heap[at + 262] = state[262];
        heap[at + 263] |= state[263];
        state[260] = state[263] = 0;
    },
    resize(w,h) {
        if (w < 1 || h < 1) return 0;
        this.requestedWidth = w;
        this.requestedHeight = h;
        this.fit();
        return 1;
    },
    fit() {
        // A hidden or collapsed iframe reports a 0x0 viewport; WebGPU rejects empty textures.
        const height = Math.max(1, Math.min(innerHeight, this.requestedHeight));
        const width = Math.max(1, Math.round(height * innerWidth / Math.max(innerHeight,1)));
        const {scene,overlay} = this.graphics;
        if (overlay.width !== width) overlay.width = width;
        if (overlay.height !== height) overlay.height = height;
        const scale = devicePixelRatio * Number(this.renderScale);
        const sceneWidth = this.renderScale === 'game' ? width : Math.max(1, Math.round(innerWidth * scale));
        const sceneHeight = this.renderScale === 'game' ? height : Math.max(1, Math.round(innerHeight * scale));
        if (scene.width !== sceneWidth) scene.width = sceneWidth;
        if (scene.height !== sceneHeight) scene.height = sceneHeight;
        this.state[261] = width;
        this.state[262] = height;
    },
    bindDisplay(game) {
        const select = document.querySelector('#render-scale');
        const key = 'quaxel-settings/' + game + '/render-scale';
        const saved = Store.get(key);
        if (Array.from(select.options).some(option => option.value === saved)) select.value = saved;
        this.renderScale = select.value;
        select.addEventListener('change', () => {
            this.renderScale = select.value;
            this.fit();
            this.keep(key, select.value);
        });
        const watchPixelRatio = () => {
            this.fit();
            matchMedia('(resolution: ' + devicePixelRatio + 'dppx)')
                .addEventListener('change', watchPixelRatio, {once:true});
        };
        watchPixelRatio();
        // The Performance stats checkbox is commented out in shell.html. Without
        // it only ?profile shows the overlay, and a setting saved by it is ignored.
        const profile = new URLSearchParams(location.search).has('profile');
        const stats = document.querySelector('#performance-stats');
        const statsKey = 'quaxel-settings/' + game + '/performance-stats';
        if (stats) {
            stats.checked = profile || Store.get(statsKey) === '1';
            stats.addEventListener('change', () => { showStats(); this.keep(statsKey, stats.checked ? '1' : '0'); });
        }
        const showStats = () => this.graphics.profiler?.show(stats ? stats.checked : profile);
        this.showStats = showStats;
        document.querySelector('#display').addEventListener('focusin', () => this.letGo(0,258));
    },
    // Text fields read these in order: a character's UTF-16 unit, or -keyCode
    // for an editing key (repeating as the system repeats it), or -1001 copy
    // and -1002 cut. A paste queues -1003 when its text has arrived.
    textQueue: [],
    queueText(e, editing) {
        const queue = this.textQueue;
        if (queue.length >= 256) return;
        if (editing) {
            if (e.keyCode === 67) queue.push(-1001);
            else if (e.keyCode === 88) queue.push(-1002);
            return;
        }
        const k = e.keyCode;
        if (k === 8 || k === 9 || k === 13 || k === 27 || (k >= 35 && k <= 40) || k === 46) { queue.push(-k); return; }
        if (e.key.length === 1 || (e.key.length === 2 && e.key.charCodeAt(0) >= 0xD800)) {
            for (let i = 0; i < e.key.length; i++) queue.push(e.key.charCodeAt(i));
        }
    },
    bindInput() {
        const canvas = this.graphics.scene;
        const keys = this.state;
        const unlock = () => {
            if (!this.audioContext) this.audioContext = new AudioContext();
            if (this.audioContext.state === 'suspended') this.audioContext.resume().catch(console.warn);
        };
        for (const event of ['keydown','keyup']) addEventListener(event, e => {
            if (e.target.closest?.('#display')) return;
            if (e.keyCode >= 112 && e.keyCode <= 123) return;
            const down = e.type === 'keydown';
            // Ctrl+C, Ctrl+V and Ctrl+X reach the game, and the browser still
            // fires its paste event, which brings the pasted text.
            const editing = e.ctrlKey && !e.metaKey && (e.keyCode === 67 || e.keyCode === 86 || e.keyCode === 88);
            if (down && (e.metaKey || e.ctrlKey) && !editing) return;
            if (down) unlock();
            if (down) this.queueText(e, editing);
            this.hold(e.keyCode & 255, down);
            if (editing) this.hold(17, true);
            else e.preventDefault();
        });
        addEventListener('paste', e => {
            if (e.target.closest?.('#display')) return;
            this.pasted = e.clipboardData?.getData('text/plain') || '';
            this.textQueue.push(-1003);
            e.preventDefault();
        });
        const pointer = e => {
            const rect = canvas.getBoundingClientRect();
            keys[258] = Math.floor((e.clientX - rect.left) * this.state[261] / rect.width);
            keys[259] = Math.floor((e.clientY - rect.top) * this.state[262] / rect.height);
            this.hold(256, Boolean(e.buttons & 1));
            this.hold(257, Boolean(e.buttons & 2));
        };
        canvas.onpointerdown = e => { unlock(); canvas.setPointerCapture(e.pointerId); pointer(e); };
        canvas.onpointermove = canvas.onpointerup = pointer;
        canvas.onpointercancel = () => this.letGo(256,258);
        canvas.oncontextmenu = e => e.preventDefault();
        canvas.addEventListener('wheel', e => {
            keys[260] -= Math.sign(e.deltaY);
            e.preventDefault();
        }, {passive:false});
        addEventListener('blur', () => { this.letGo(0,258); keys[263] = 1; });
        document.addEventListener('visibilitychange', () => { keys[263] = 1; });
        addEventListener('resize', () => this.fit());
    },
    audio(action, heap, offset) {
        const ctx = this.audioContext;
        if (action === 3) { this.nextAudio = 0; return 1; }
        if (action === 0) return 1;
        if (action === 1) return Number(ctx?.state === 'running' && this.nextAudio < ctx.currentTime + 0.075);
        if (!ctx || ctx.state !== 'running') return 0;
        const buffer = ctx.createBuffer(2,800,48000);
        for (let ch=0; ch<2; ch++) {
            const channel = buffer.getChannelData(ch);
            for (let i=0; i<800; i++) channel[i] = heap[offset + 2*i + ch]/32768;
        }
        const source = ctx.createBufferSource();
        source.buffer = buffer;
        source.connect(ctx.destination);
        this.nextAudio = Math.max(ctx.currentTime,this.nextAudio);
        source.start(this.nextAudio);
        this.nextAudio += buffer.duration;
        return 1;
    },
    icon(path,fs) {
        try {
            const icon = document.querySelector("link[rel=icon]") || document.createElement('link');
            if (icon.href.startsWith('blob:')) URL.revokeObjectURL(icon.href);
            icon.rel = 'icon';
            icon.href = URL.createObjectURL(new Blob([fs.readFile(path)]));
            document.head.append(icon);
            return 1;
        } catch { return 0; }
    },
    save(path, bytes) {
        if (bytes === null) { Store.remove(this.prefix + path); return 0; }
        return this.keep(this.prefix + path, bytes.toBase64());
    },
    keep(key, value) {
        try {
            Store.set(key, value);
            if (!Store.local) this.warn('This browser blocks saving on this page. What you save here is gone when you close it.');
            return 0;
        } catch (error) {
            console.error('Saving', key, error);
            this.warn('This browser has no room left for this site, so your last save was not kept.');
            return -1;
        }
    },
    // Tells the player once, over the game, until clicked.
    warn(message) {
        if (this.warned === message) return;
        this.warned = message;
        const notice = document.querySelector('#notice');
        notice.textContent = message;
        notice.hidden = false;
        notice.onclick = () => notice.hidden = true;
    },
    // What this browser can't do that the game needs, or ''.
    async missing() {
        const lacks = [];
        if (!navigator.gpu || !await navigator.gpu.requestAdapter().catch(() => null)) lacks.push('WebGPU graphics');
        if (!WebAssembly.Suspending) lacks.push('WebAssembly stack switching');
        // The smallest module with a 64-bit memory.
        if (!WebAssembly.validate(new Uint8Array([0,97,115,109,1,0,0,0,5,3,1,4,1]))) lacks.push('64-bit WebAssembly');
        if (!Uint8Array.fromBase64) lacks.push('Base64 for saved games');
        return lacks.join(', ');
    },
    // Arguments for the game. On this computer the URL may give them, as in
    // ?arg=--start&arg=mill. Anywhere else it must not: a link to the real site
    // could then send a player's login to someone else's server. There they
    // come only from launch.json, which the site's owner serves. It may also
    // name a storage of its own, so a test copy of the game on the same site
    // keeps its saves and logins apart: {"arguments": [...], "storage": "staging"}.
    // "shared": true says that strangers' pages have the same address, as on
    // itch.io. The game hears --shared-storage: it must keep no secrets here.
    async launchArguments(game) {
        const response = await fetch('launch.json', {cache:'no-cache'});
        if (!response.ok && response.status !== 404) throw Error('launch.json returned ' + response.status);
        const {arguments: listed, storage, shared} = response.ok ? await response.json() : {};
        if (storage) this.prefix = 'quaxel/' + game + '@' + storage + '/';
        let args = Array.isArray(listed) ? listed.map(String) : [];
        if (['localhost','127.0.0.1','[::1]'].includes(location.hostname)) {
            const given = new URLSearchParams(location.search).getAll('arg');
            if (given.length) args = given;
        }
        this.shared = shared === true;
        if (this.shared) args.push('--shared-storage');
        return args;
    },
    // Downloads a file, telling the bar how far it is.
    async download(url, bytes, progress) {
        const response = await fetch(url);
        if (!response.ok) throw Error(url + ' returned ' + response.status);
        const parts = [];
        let got = 0;
        for await (const part of response.body) {
            parts.push(part);
            got += part.length;
            progress(Math.min(1, got / bytes));
        }
        return new Blob(parts);
    },
    async launch(game, filesUrl) {
        const status = document.querySelector('#status');
        const text = document.querySelector('#status-text');
        const bar = document.querySelector('#loading');
        const fail = error => { status.hidden=false; bar.hidden=true; text.textContent=String(error?.message ?? error); console.error(error); };
        addEventListener('error', e => fail(e.message));
        addEventListener('unhandledrejection', e => fail(e.reason));
        try {
            const lacks = await this.missing();
            if (lacks) throw Error(game + ' can\'t run in this browser. It lacks: ' + lacks + '.\nPlease use an up-to-date Chrome or Edge on a computer.');
            this.prefix = 'quaxel/' + game + '/';
            this.bindDisplay(game);
            this.bindInput();
            // Every file but the page itself has its content's hash in its
            // name, so a browser may keep it and never mixes two versions.
            const files = await fetch(filesUrl).then(r => {
                if (!r.ok) throw Error('The game was just updated. Please reload the page.');
                return r.json();
            });
            const named = path => files.names[path] ?? path;
            const fetchOk = async path => {
                const url = named(path);
                const response = await fetch(url);
                if (!response.ok) throw Error(url + ' returned ' + response.status);
                return response;
            };
            bar.hidden = false;
            const [args, index, pack] = await Promise.all([
                this.launchArguments(game),
                fetchOk('assets.json').then(r=>r.json()),
                // Hosts such as itch.io serve gzip files with Content-Encoding: gzip, so the
                // browser may already have decompressed the pack. Only gunzip if the magic bytes remain.
                this.download(named('assets.gz'), files.packBytes, share => bar.value = share).then(b=>b.arrayBuffer()).then(bytes => {
                    const head = new Uint8Array(bytes,0,Math.min(2,bytes.byteLength));
                    if (head[0] !== 0x1f || head[1] !== 0x8b) return bytes;
                    return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
                }),
                this.graphics.initialize(fetchOk,fail)
            ]);
            if (this.shared) await Store.guard(this.prefix);
            this.showStats();
            bar.hidden = true;
            text.textContent = 'Preparing ' + game + '…';
            window.Module = {
                arguments: args,
                locateFile: path => named(path),
                onAbort: fail,
                onExit: code => {
                    if (this.graphics.failed) return;
                    status.hidden=false;
                    text.textContent=game + ' closed (' + code + '). Reload the page to play again.';
                },
                preRun: [module => {
                    const fs = module.FS;
                    let offset = 0;
                    const install = (path,bytes) => {
                        fs.mkdirTree(path.substring(0,path.lastIndexOf('/')) || '/');
                        fs.writeFile(path,bytes,{canOwn:true});
                    };
                    for (const [path,size] of index) {
                        install('/'+path, new Uint8Array(pack,offset,size));
                        offset += size;
                    }
                    if (offset !== pack.byteLength) throw Error('Asset package length mismatch');
                    for (const key of Store.keys(this.prefix)) install(key.slice(this.prefix.length),Uint8Array.fromBase64(Store.get(key)));
                    // From here on, files the game writes or removes outlive the page:
                    // Duck's `file` closes through FS.close and file.Remove unlinks
                    // through FS.unlink, so persisting here covers every write.
                    const close = fs.close, unlink = fs.unlink;
                    fs.close = stream => {
                        // Not the console, which closes with the game.
                        const path = stream.isWrite && fs.isFile(stream.node.mode) ? stream.path : null;
                        const result = close(stream);
                        if (path) this.save(path, fs.readFile(path));
                        return result;
                    };
                    fs.unlink = path => {
                        const result = unlink(path);
                        this.save(path.startsWith('/') ? path : '/' + path, null);
                        return result;
                    };
                }]
            };
            const loader = document.createElement('script');
            loader.src = named(game + '.js');
            loader.onerror = () => fail('The game could not be loaded. Please reload the page.');
            document.body.append(loader);
        } catch (error) { fail(error); }
    }
};

// ?uncapped paces frames by the GPU instead of the display refresh, so the
// stats overlay measures what the renderer can do. Each frame waits for the
// GPU work submitted two frames before it, as an uncapped native renderer
// keeps two frames in flight. Frames past the refresh rate are not all shown.
// A message, unlike setTimeout(0), is not clamped to 4 ms, and still lets
// input and audio events run between frames.
{
    const forceUncapped = new URLSearchParams(location.search).has('uncapped');
    const systemFrame = window.requestAnimationFrame.bind(window);
    // The system gives no frames in a hidden tab, or in an embedded page scrolled
    // out of view, which doesn't even know it is. After a while without one a
    // worker's timer gives them, slowly, enough to keep up with a server.
    let lastFrame = 0;
    const hiddenFrames = new Set();
    const ticker = new Worker(new URL(document.currentScript.dataset.ticker, document.baseURI));
    ticker.onmessage = () => {
        if (!document.hidden && performance.now() - lastFrame < 250) return;
        const due = Array.from(hiddenFrames);
        hiddenFrames.clear();
        for (const run of due) run(performance.now());
    };
    const displayFrame = callback => {
        // Whichever comes first, once: the tab may be hidden while it waits.
        const run = time => {
            hiddenFrames.delete(run);
            if (done) return;
            done = true;
            callback(time);
        };
        let done = false;
        hiddenFrames.add(run);
        return systemFrame(time => { lastFrame = performance.now(); run(time); });
    };
    let deadline = 0;
    const submitted = [];
    const waiting = [];
    const channel = new MessageChannel();
    channel.port1.onmessage = () => waiting.shift()?.(performance.now());
    window.requestAnimationFrame = callback => {
        const limit = forceUncapped ? -1 : (Quaxel.frameRateLimit ?? 0);
        if (limit === 0) {
            deadline = 0;
            return displayFrame(callback);
        }
        if (limit > 0) {
            const interval = 1000 / limit;
            const tick = time => {
                if (time + 0.25 < deadline) { displayFrame(tick); return; }
                deadline = (deadline && time - deadline < interval ? deadline : time) + interval;
                callback(time);
            };
            return displayFrame(tick);
        }
        deadline = 0;
        const queue = Quaxel.graphics.device?.queue;
        if (queue) submitted.push(queue.onSubmittedWorkDone());
        const previous = submitted.length > 2 ? submitted.shift() : Promise.resolve();
        previous.then(() => {
            waiting.push(callback);
            channel.port2.postMessage(0);
        });
        return 0;
    };
}

Quaxel.launch(document.currentScript.dataset.game, document.currentScript.dataset.files);
