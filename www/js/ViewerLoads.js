import { ThumbQueue } from './ThumbQueue.js'

/**
 * 21.7: the order of the image loads of the viewer (a phone connection).
 *
 * The priority is:
 *   1. the photo on the screen (its preview, or its original when the
 *      user asked for HD);
 *   2. the next slide (1280 px);
 *   3. the previous slide (1280 px);
 *   4. the tiles of the page behind the viewer (ThumbQueue);
 *   5. the previews of the rest of the slides, nearest first.
 *
 * While the first three are on their way nothing else is requested and
 * the requests that are already in flight are dropped - their
 * connections go to the photo the user is looking at. When the photo on
 * the screen and its neighbours are loaded, the tiles start again; when
 * the tiles are done, the previews of the other slides of the gallery
 * are loaded one at a time, so swiping further is instant.
 *
 * PhotoSwipe loads the current slide and three neighbours at once on
 * opening (ContentLoader.updateLazy, options.preload), which is what
 * this object takes over: the lazyLoad event is cancelled (PhotoSwipe
 * starts no neighbours) and the neighbours are started here.
 */
export class ViewerLoads {
    constructor(pswp) {
        this.pswp = pswp
        // the original (HD) of the photo on the screen is loading
        this.original = false
        // the content that is loading now (one image at a time)
        this.active = null
        // the contents of the neighbours that wait for their turn
        this.waiting = []
        // the slides whose preview was already loaded in the "rest" step
        this.restLoaded = new Set()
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
        // 21.7: the tiles are done - the rest of the previews go on
        ThumbQueue.onIdle(() => this.schedule())
    }

    // PhotoSwipe is about to request the image of a slide: the photo on
    // the screen always goes, the others only when nothing important is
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

    // The image of a slide has arrived (or failed): the next one goes
    onLoaded(e) {
        const content = e ? e.content : null
        if (this.active === content)
            this.active = null
        if (content && !this.isCurrent(content))
            this.restLoaded.add(content.index)
        this.schedule()
    }

    // The user has swiped to another slide: the photo on the screen and
    // its neighbours go first again, the tiles stop for a while
    onChange() {
        this.urgent()
        this.startCurrent()
        this.schedule()
    }

    // 21.7: the original (HD) of the photo starts loading: everything
    // else is dropped for its sake
    originalStarted() {
        this.original = true
        this.urgent()
    }

    // 21.7: the original is loaded (or failed): the order goes on
    originalFinished() {
        this.original = false
        this.schedule()
    }

    // The photo on the screen is the most important one again: the
    // neighbour requests are dropped and the tiles wait
    urgent() {
        ThumbQueue.pause()
        this.cancelBackground()
    }

    // The viewer is closed: nothing of it may be loaded any more
    stop() {
        this.closed = true
        this.original = false
        this.active = null
        this.waiting = []
        this.restLoaded = new Set()
        ThumbQueue.onIdle(null)
    }

    isCurrent(content) {
        return !!(content && content.index === this.pswp.currIndex)
    }

    // The content of a slide is loaded (or failed for good)
    contentDone(content) {
        if (!content)
            return true
        const element = content.element
        if (!element || element.tagName != 'IMG')
            return true
        return !content.isLoading() && !!element.getAttribute('src')
    }

    // The image of the photo on the screen is not there yet
    currBusy() {
        const slide = this.pswp.currSlide
        if (!slide)
            return true
        return !this.contentDone(slide.content)
    }

    // A content is still a live image of the viewer (the previews of the
    // "rest" step have no slide of their own)
    alive(content) {
        return !!(content && content.element)
    }

    wait(content) {
        if (!this.alive(content))
            return
        if (this.waiting.indexOf(content) < 0)
            this.waiting.push(content)
    }

    // 21.7: the next image of the order, when nothing is in the network
    schedule() {
        if (this.closed || this.original || this.active)
            return
        if (this.currBusy())
            return
        // 2, 3: the next slide, then the previous one (1280 px)
        if (this.startSlide(this.pswp.currIndex + 1))
            return
        if (this.startSlide(this.pswp.currIndex - 1))
            return
        // 4: the tiles of the page behind the viewer
        if (!ThumbQueue.idle()) {
            ThumbQueue.resume()
            return
        }
        ThumbQueue.resume()
        // 5: the previews of the rest of the slides, nearest first
        this.startRest()
    }

    // Starts the preview of one slide (1280 px) when it is not loaded yet
    startSlide(index) {
        const content = this.neighbourContent(index)
        if (!content || this.contentDone(content))
            return false
        const at = this.waiting.indexOf(content)
        if (at >= 0)
            this.waiting.splice(at, 1)
        this.startBackground(content)
        content.loadImage(false)
        return true
    }

    neighbourContent(index) {
        const pswp = this.pswp
        if (index < 0 || index >= pswp.getNumItems())
            return null
        const content = pswp.contentLoader.getContentByIndex(index)
        if (!content || !content.element)
            return null
        return content
    }

    // 21.7: the preview of the slide that is nearest to the photo on the
    // screen among those still without a preview
    startRest() {
        const index = this.nextRestIndex()
        if (index === null)
            return
        // a preview that was dropped for the photo on the screen is still
        // in the cache: it is loaded again, a new one is created by
        // PhotoSwipe (loadSlideByIndex)
        const content = this.neighbourContent(index)
        if (content) {
            const at = this.waiting.indexOf(content)
            if (at >= 0)
                this.waiting.splice(at, 1)
            this.startBackground(content)
            content.loadImage(false)
            return
        }
        this.pswp.contentLoader.loadSlideByIndex(index)
    }

    nextRestIndex() {
        const pswp = this.pswp
        const total = pswp.getNumItems()
        const curr = pswp.currIndex
        for (let dist = 2; dist < total; dist++) {
            for (let sign of [1, -1]) {
                const index = curr + sign * dist
                if (index < 0 || index >= total)
                    continue
                if (this.restLoaded.has(index))
                    continue
                if (this.contentDone(this.neighbourContent(index)))
                    continue
                return index
            }
        }
        return null
    }

    // The slide that was a neighbour becomes the photo on the screen: its
    // image goes out at once (it may have been waiting for its turn)
    startCurrent() {
        const slide = this.pswp.currSlide
        if (!slide || !slide.content)
            return
        const content = slide.content
        if (this.contentDone(content))
            return
        const element = content.element
        if (!element || element.tagName != 'IMG')
            return
        if (element.getAttribute('src') && content.isLoading())
            return
        this.waiting.splice(this.waiting.indexOf(content), 1)
        element.fetchPriority = 'high'
        this.active = content
        content.loadImage(false)
    }

    // 21.7: drops the requests that are in flight or wait: their
    // connections go to the photo on the screen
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
