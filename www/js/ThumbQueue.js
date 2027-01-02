/**
 * 21.3: the queue of the tiles' thumbnails (a slow phone connection).
 *
 * A folder page may have hundreds of tiles. When the browser asks for
 * all the thumbnails at once, it keeps nearly every connection of the
 * origin busy (HTTP/1.1: six per host) and a click on a link has to
 * wait for its request behind the pictures: the page looks frozen
 * until the tiles are loaded. So the thumbnails are loaded by this
 * queue: only the images that are on the screen, two at a time (the
 * rest of the connections stay free for the navigation and the API
 * requests), and everything is dropped at once when the page is left.
 *
 * Images carry the real address in the data-thumb attribute: the
 * templates put no src, so the browser does not start them by itself.
 *
 * 21.7: while the photo on the screen and its neighbours are loading
 * the queue is paused (pause/resume): the connection goes to them, not
 * to the tiles behind the viewer. When the tiles are done the viewer
 * hears about it (onIdle) and goes on to the previews of the rest of
 * the slides.
 */
export class ThumbQueue {
    // 21.3: how many thumbnails are loading at the same time
    static LIMIT = 2
    // 11.25: an image that never answers (a dropped connection, a tile
    // taken off the page while it was loading) lets the next one go after
    // this time: one lost picture must not hold the whole queue
    static TIMEOUT = 20000
    static queue = []
    static active = 0
    static gen = 0
    static observer = null
    // 21.7: True while the viewer of the photos is open
    static paused = false
    // 21.7: called when the queue has loaded everything it was given
    static idleCb = null

    // The observer of the visible images (created once)
    static watch() {
        if (ThumbQueue.observer)
            return ThumbQueue.observer
        if (typeof IntersectionObserver === 'undefined')
            return null
        ThumbQueue.observer = new IntersectionObserver((entries) => {
            for (let entry of entries) {
                if (!entry.isIntersecting)
                    continue
                ThumbQueue.observer.unobserve(entry.target)
                ThumbQueue.push(entry.target)
            }
        }, {'rootMargin': '250px'})
        return ThumbQueue.observer
    }

    // Starts watching the thumbnails of a rendered page or of a
    // portion of rows added later
    static attach(root) {
        const scope = root || document
        if (!scope || !scope.querySelectorAll)
            return
        const observer = ThumbQueue.watch()
        const images = scope.querySelectorAll('img[data-thumb]')
        for (let img of images) {
            if (img.dataset.thumbSeen)
                continue
            img.dataset.thumbSeen = '1'
            if (observer)
                observer.observe(img)
            else
                ThumbQueue.push(img)
        }
    }

    // Puts one image into the queue
    static push(img) {
        if (!img || img.dataset.thumbQueued || img.dataset.thumbDone)
            return
        if (img.isConnected === false)
            return
        if (ThumbQueue.paused) {
            // 21.7: not now: the observer looks at it again on resume()
            img.dataset.thumbSeen = ''
            return
        }
        img.dataset.thumbQueued = '1'
        ThumbQueue.queue.push(img)
        ThumbQueue.next()
    }

    // 21.7: the queue has nothing to load now
    static idle() {
        return !ThumbQueue.queue.length && !ThumbQueue.active
    }

    // 21.7: the listener of "the tiles are done" (the viewer waits for
    // the tiles before the previews of the other slides)
    static onIdle(cb) {
        ThumbQueue.idleCb = cb || null
    }

    static checkIdle() {
        if (ThumbQueue.idleCb && ThumbQueue.idle())
            ThumbQueue.idleCb()
    }

    // Starts the next images while the limit allows
    static next() {
        while (!ThumbQueue.paused &&
                ThumbQueue.active < ThumbQueue.LIMIT &&
                ThumbQueue.queue.length) {
            const img = ThumbQueue.queue.shift()
            // 11.25: a tile taken off the page is not loaded any more
            if (img.isConnected === false)
                continue
            const url = img.dataset.thumb || ''
            if (!url) {
                img.dataset.thumbDone = '1'
                continue
            }
            const gen = ThumbQueue.gen
            ThumbQueue.active++
            let finished = false
            const done = () => {
                if (finished)
                    return
                finished = true
                // 21.3: a queue dropped by cancel() is not counted
                if (gen != ThumbQueue.gen)
                    return
                img.dataset.thumbDone = '1'
                ThumbQueue.active--
                ThumbQueue.next()
            }
            img.addEventListener('load', done, {'once': true})
            img.addEventListener('error', done, {'once': true})
            // 11.25: the browser may never tell about an image that is
            // gone (a tile removed from the page): the queue goes on
            setTimeout(done, ThumbQueue.TIMEOUT)
            // 21.7: a tile is the background: it never goes before the
            // photo the user is looking at
            img.fetchPriority = 'low'
            img.src = url
        }
        if (!ThumbQueue.queue.length && !ThumbQueue.active)
            ThumbQueue.checkIdle()
    }

    // 21.3: the page is left: the queue is dropped and the images that
    // are loading now let their connections go, so the navigation
    // request goes out at once
    static cancel() {
        ThumbQueue.gen++
        // 21.7: a page that is being changed loads its own tiles: the
        // pause of a viewer that was opened over the old page is over
        ThumbQueue.paused = false
        ThumbQueue.queue = []
        ThumbQueue.active = 0
        const images = document.querySelectorAll('img[data-thumb]')
        for (let img of images) {
            if (img.dataset.thumbDone)
                continue
            img.dataset.thumbQueued = ''
            img.removeAttribute('src')
        }
    }

    // 21.7: the viewer of the photos is opened: the tiles behind it let
    // their connections go and nothing is loaded until resume()
    static pause() {
        ThumbQueue.cancel()
        ThumbQueue.paused = true
    }

    // 21.7: the viewer is closed: the tiles that are not loaded yet are
    // watched again
    static resume() {
        if (!ThumbQueue.paused)
            return
        ThumbQueue.paused = false
        const images = document.querySelectorAll('img[data-thumb]')
        for (let img of images) {
            if (!img.dataset.thumbDone)
                img.dataset.thumbSeen = ''
        }
        ThumbQueue.attach(document)
    }
}
