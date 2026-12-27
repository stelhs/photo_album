/**
 * 21.7: the order of the image loads of the viewer (a phone connection).
 *
 * The photo on the screen goes first: while its preview or its original
 * (HD) is on its way, no other picture of the viewer is requested, and
 * the requests that are already in flight are dropped - their
 * connections go to the photo the user is looking at. The neighbours of
 * the slide are loaded after it, one at a time.
 *
 * PhotoSwipe loads the current slide and three neighbours at once on
 * opening (ContentLoader.updateLazy, options.preload), which is what
 * this object takes over: the lazyLoad event is cancelled (PhotoSwipe
 * starts no neighbours) and the neighbours are started here, when the
 * photo on the screen is already loaded.
 */
export class ViewerLoads {
    constructor(pswp) {
        this.pswp = pswp
        // 21.7: True while the original (HD) of the photo is loading
        this.original = false
        // the neighbour content that is loading now (one at a time)
        this.active = null
        // the contents of the neighbours that wait for their turn
        this.waiting = []
        this.closed = false
    }

    init() {
        const pswp = this.pswp
        // the neighbours are started by this object, not by PhotoSwipe
        pswp.on('lazyLoad', (e) => e.preventDefault())
        pswp.on('contentLoadImage', (e) => this.onLoadImage(e))
        pswp.on('loadComplete', (e) => this.onLoaded(e))
        pswp.on('loadError', (e) => this.onLoaded(e))
        pswp.on('change', () => this.onChange())
        pswp.on('close', () => this.stop())
        pswp.on('destroy', () => this.stop())
    }

    // PhotoSwipe is about to request the image of a slide: the photo on
    // the screen always goes, a neighbour only when nothing important is
    // in the network
    onLoadImage(e) {
        const content = e.content
        if (!content || !content.element)
            return
        if (this.isCurrent(content)) {
            // 21.7: the photo the user is looking at is the most
            // important request of the site
            content.element.fetchPriority = 'high'
            return
        }
        if (this.active === content)
            return
        if (this.original || this.active || this.currBusy()) {
            e.preventDefault()
            this.wait(content)
            return
        }
        this.startBackground(content)
    }

    // A neighbour is allowed to go: one at a time, low priority
    startBackground(content) {
        if (content.element)
            content.element.fetchPriority = 'low'
        this.active = content
    }

    // The image of a slide has arrived (or failed): the next neighbour
    // may go, unless the photo on the screen is still loading
    onLoaded(e) {
        const content = e ? e.content : null
        if (this.active === content)
            this.active = null
        this.schedule()
    }

    // The user has swiped to another slide: its image goes first
    onChange() {
        this.cancelBackground()
        this.startCurrent()
        this.schedule()
    }

    // 21.7: the original (HD) of the photo starts loading: everything
    // else in the viewer is dropped for its sake
    originalStarted() {
        this.original = true
        this.cancelBackground()
    }

    // 21.7: the original is loaded (or failed): the neighbours go on
    originalFinished() {
        this.original = false
        this.schedule()
    }

    // The viewer is closed: nothing of it may be loaded any more
    stop() {
        this.closed = true
        this.original = false
        this.active = null
        this.waiting = []
    }

    isCurrent(content) {
        return !!(content && content.index === this.pswp.currIndex)
    }

    // The image of the photo on the screen is not loaded yet
    currBusy() {
        const slide = this.pswp.currSlide
        if (!slide)
            return true
        const content = slide.content
        if (!content || !content.element)
            return true
        return !!content.isLoading()
    }

    // A content is still a live image of the viewer
    alive(content) {
        return !!(content && content.element && content.hasSlide)
    }

    wait(content) {
        if (!this.alive(content))
            return
        if (this.waiting.indexOf(content) < 0)
            this.waiting.push(content)
    }

    // The neighbour that is closest to the photo on the screen
    nextWaiting() {
        const curr = this.pswp.currIndex
        let best = null
        let bestDist = 0
        for (let content of this.waiting) {
            if (!this.alive(content) || this.isCurrent(content))
                continue
            const dist = Math.abs(content.index - curr)
            if (!best || dist < bestDist) {
                best = content
                bestDist = dist
            }
        }
        return best
    }

    // 21.7: loads the nearest neighbour when the photo on the screen is
    // already loaded and no other neighbour is in the network
    schedule() {
        if (this.closed || this.original || this.active)
            return
        if (this.currBusy())
            return
        const content = this.nextWaiting()
        if (!content)
            return
        this.waiting.splice(this.waiting.indexOf(content), 1)
        this.startBackground(content)
        content.loadImage(false)
    }

    // The slide that was a neighbour (or was paused) becomes the photo
    // on the screen: its image goes out at once
    startCurrent() {
        const slide = this.pswp.currSlide
        if (!slide || !slide.content)
            return
        const content = slide.content
        const element = content.element
        if (!element || element.tagName != 'IMG')
            return
        if (element.getAttribute('src'))
            return
        if (!content.isLoading())
            return
        element.fetchPriority = 'high'
        this.active = content
        content.loadImage(false)
    }

    // 21.7: drops the neighbour requests that are in flight or wait:
    // their connections go to the photo on the screen
    cancelBackground() {
        const items = this.waiting.slice()
        if (this.active)
            items.push(this.active)
        this.active = null
        this.waiting = []
        for (let content of items) {
            if (this.isCurrent(content))
                continue
            this.dropRequest(content)
        }
    }

    // Cancels the request of one content and keeps it for later
    dropRequest(content) {
        if (!this.alive(content))
            return
        const element = content.element
        if (element && element.tagName == 'IMG') {
            element.onload = null
            element.onerror = null
            if (element.getAttribute('src'))
                element.removeAttribute('src')
        }
        this.wait(content)
    }
}
