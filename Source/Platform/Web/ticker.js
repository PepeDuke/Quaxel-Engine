// Browsers stop animation frames in a hidden tab, and in an embedded page that is
// scrolled out of view, and slow the page's own timers. They leave a worker's
// alone, so browser.js runs this to notice when frames stopped coming.
setInterval(() => postMessage(0), 50);
