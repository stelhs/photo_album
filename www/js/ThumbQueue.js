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
 */
export class ThumbQueue {
    // 21.3: how many thumbnails are loading at the same time
    static LIMIT = 2
    static queue = []
    static active = 0
    static gen = 0
    static observer = null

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
        img.dataset.thumbQueued = '1'
        ThumbQueue.queue.push(img)
        ThumbQueue.next()
    }

    // Starts the next images while the limit allows
    static next() {
        while (ThumbQueue.active < ThumbQueue.LIMIT &&
                ThumbQueue.queue.length) {
            const img = ThumbQueue.queue.shift()
            const url = img.dataset.thumb || ''
            if (!url) {
                img.dataset.thumbDone = '1'
                continue
            }
            const gen = ThumbQueue.gen
            ThumbQueue.active++
            const done = () => {
                // 21.3: a queue dropped by cancel() is not counted
                if (gen != ThumbQueue.gen)
                    return
                img.dataset.thumbDone = '1'
                ThumbQueue.active--
                ThumbQueue.next()
            }
            img.addEventListener('load', done, {'once': true})
            img.addEventListener('error', done, {'once': true})
            img.src = url
        }
    }

    // 21.3: the page is left: the queue is dropped and the images that
    // are loading now let their connections go, so the navigation
    // request goes out at once
    static cancel() {
        ThumbQueue.gen++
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
}
