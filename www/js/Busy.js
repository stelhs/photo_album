// 24.10: the spinner of a slow network.
//
// On a slow mobile link a click on a link gave no sign of life for
// five or ten seconds: the page stayed as it was and the user pressed
// the link again and again. Busy counts the requests that are on their
// way and shows a small spinner above the page when they take longer
// than BUSY_DELAY (a fast answer never flashes the spinner).
//
// provider - the object with tplOpen (Ui or the Share page): the markup
// of the spinner lives in www/tpl/w_busy.html

const BUSY_DELAY = 250

const state = {'pending': 0, 'timer': null, 'el': null, 'provider': null}


// A request (or a page) has started. delay - how long to wait before
// the spinner appears: 0 shows it at once (a page change)
export function busyStart(provider=null, delay=BUSY_DELAY) {
    if (provider)
        state.provider = provider
    state.pending += 1
    if (state.el)
        return
    if (delay <= 0) {
        busyShow()
        return
    }
    if (state.timer)
        return
    state.timer = setTimeout(() => {
        state.timer = null
        if (state.pending > 0)
            busyShow()
    }, delay)
}


// The answer came: the spinner goes away when nothing else is waiting
export function busyEnd() {
    state.pending = Math.max(0, state.pending - 1)
    if (state.pending > 0)
        return
    if (state.timer) {
        clearTimeout(state.timer)
        state.timer = null
    }
    busyHide()
}


// Whether the spinner is on the screen now
export function busyShown() {
    return !!state.el
}


function busyShow() {
    if (state.el || !state.provider || !document.body)
        return
    let html = ''
    try {
        const tpl = state.provider.tplOpen('w_busy.html')
        tpl.assign()
        html = tpl.result()
    } catch (err) {
        return
    }
    const box = document.createElement('div')
    box.innerHTML = html
    const el = box.firstElementChild
    if (!el)
        return
    document.body.appendChild(el)
    // the spinner lives in the middle of the visible part of the screen:
    // on a phone with "Desktop site" the layout viewport is much wider
    const view = window.visualViewport
    if (view) {
        el.style.top = (view.offsetTop + view.height / 2) + 'px'
        el.style.left = (view.offsetLeft + view.width / 2) + 'px'
    }
    state.el = el
    document.body.classList.add('busy')
}


function busyHide() {
    if (state.el && state.el.parentNode)
        state.el.parentNode.removeChild(state.el)
    state.el = null
    if (document.body)
        document.body.classList.remove('busy')
}
