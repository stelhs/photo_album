// 24.9: the layers of the SPA and the browser history.
//
// The pages of the site are addresses with a hash (#folder?path=...,
// #search?q=...): moving between the pages already shows up in the
// history of the browser, so Back and Forward work. The layers opened
// ON a page (the viewer of a photo, the video viewer, the card of a
// photo, the panels "Сведения" and "Где ещё лежит это фото", the big
// photo of the edit mode, the folder picker) do not change the address:
// without this object the Back button of the browser or of a phone
// would leave the site at once instead of closing the layer.
//
// Every layer pushes a history state of its own: layerPush(key, close)
// when it is shown. Back pops the state and closes the layer with
// close(true) (true = closed by the history, so the layer must not call
// layerClose again); closing the layer by its own button (the cross,
// Escape, a click on the background) calls layerClose(key): the state
// is popped with history.back().

const layers = []
// how many pops we asked for by history.back() ourselves
let pendingBack = 0


// The layer is shown: remember how to close it and add a history state
// (the same address, so the page under the layer does not change)
export function layerPush(key, close) {
    layers.push({'key': String(key), 'close': close})
    try {
        history.pushState({'paLayer': String(key)}, '', window.location.href)
    } catch (err) {
        // a browser without pushState: the layer works, the Back button
        // simply does not know about it
    }
}


// The layer is closed by its own means: take its history state away
// (history.back() pops it; the popstate handler below skips that one)
export function layerClose(key) {
    let index = -1
    for (let i = layers.length - 1; i >= 0; i--) {
        if (layers[i]['key'] == String(key)) {
            index = i
            break
        }
    }
    if (index < 0)
        return
    const top = index == layers.length - 1
    layers.splice(index, 1)
    if (!top)
        return
    pendingBack += 1
    try {
        history.back()
    } catch (err) {
        pendingBack = Math.max(0, pendingBack - 1)
    }
}


// The key of the layer that is on top (null when there is none)
export function layerTop() {
    if (!layers.length)
        return null
    return layers[layers.length - 1]['key']
}


// The page is replaced by another one: the layers of the old page are
// closed without touching the history (the address is already being
// changed by the navigation itself)
function layersCloseAll() {
    if (!layers.length)
        return
    const list = layers.splice(0, layers.length)
    for (let i = list.length - 1; i >= 0; i--) {
        try {
            list[i]['close'](true)
        } catch (err) {
            console.error('layer close: ' + err)
        }
    }
}


window.addEventListener('hashchange', layersCloseAll)

window.addEventListener('popstate', () => {
    if (pendingBack > 0) {
        pendingBack -= 1
        return
    }
    const top = layers.pop()
    if (top && top['close']) {
        try {
            top['close'](true)
        } catch (err) {
            console.error('layer close: ' + err)
        }
    }
})
