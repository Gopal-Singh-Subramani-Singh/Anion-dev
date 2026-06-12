const { ipcRenderer } = require('electron');

let isDragging = false;
let didDrag = false;
let offset = { x: 0, y: 0 };

window.addEventListener('pointerdown', (e) => {
    if (e.button === 0) { // Left click
        isDragging = true;
        didDrag = false;
        offset.x = e.clientX;
        offset.y = e.clientY;
    }
}, true);

window.addEventListener('pointermove', (e) => {
    if (isDragging) {
        didDrag = true;
        e.stopPropagation();
        e.preventDefault();
        ipcRenderer.send('drag-orb', { x: e.screenX - offset.x, y: e.screenY - offset.y });
    }
}, true);

window.addEventListener('pointerup', (e) => {
    if (e.button === 0 && isDragging) {
        isDragging = false;
        if (!didDrag) {
            e.stopPropagation();
            // It was a click! Show the menu.
            ipcRenderer.send('show-orb-menu');
        } else {
            e.stopPropagation();
        }
    }
}, true);

// Support standard right-click context menu too
window.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    e.stopPropagation();
    ipcRenderer.send('show-orb-menu');
}, true);
