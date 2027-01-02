import { closeInfoPanel, infoPanelOpen, syncInfoPanel,
         toggleInfoPanel, visualRect } from './InfoPanel.js'
import { captionMetaText } from './Caption.js'
import { layerClose, layerPush } from './NavLayers.js'
import { tagsHtml } from './Tags.js'
import { ThumbQueue } from './ThumbQueue.js'
import { ViewerLoads } from './ViewerLoads.js'

// 21.5: PhotoSwipe (189 KB + 55 KB lightbox) is loaded on demand: the
// pages without photos (login, status, users) never download it, and a
// phone pays for it only when the viewer is actually opened
let photoSwipeModules = null

async function loadPhotoSwipe() {
    if (!photoSwipeModules) {
        const [lightboxMod, pswpMod] = await Promise.all([
            import('../vendor/photoswipe/photoswipe-lightbox.esm.js'),
            import('../vendor/photoswipe/photoswipe.esm.js')])
        photoSwipeModules = {PhotoSwipeLightbox: lightboxMod.default,
                             PhotoSwipe: pswpMod.default}
    }
    return photoSwipeModules
}


// PhotoSwipe takes its sizes from the layout viewport
// (document.documentElement.clientWidth and window.innerHeight). A
// phone may zoom the page: the "Desktop site" mode or a pinch
// zoom. Then the visible area is the visual viewport, not the
// layout viewport: slides fall apart and swiping does not work.
// That is why the viewer is fitted to the visual viewport
// (visualRect comes from InfoPanel.js).


function applyViewport(pswp) {
    const rect = visualRect()
    if (!rect)
        return
    const el = pswp.element
    if (el) {
        el.style.left = rect.left + 'px'
        el.style.top = rect.top + 'px'
        el.style.width = rect.width + 'px'
        el.style.height = rect.height + 'px'
    }
    // pointer coordinates (pageX/pageY) count from the layout viewport
    pswp.setScrollOffset(window.pageXOffset + rect.left,
                         window.pageYOffset + rect.top)
}


// 21.2: the viewer shows the preview (1280 px); at this zoom (relative to
// the "fit" scale) the original photo is loaded automatically
const ORIGINAL_ZOOM = 2.5


// The url of the original file of a slide (it is the file the browser
// saves and shares)
function originalSrc(data) {
    if (!data)
        return ''
    return data.photoOriginal || data.src || ''
}


// 21.7: the requests of the viewer are marked: the server makes the
// image of the photo on the screen before the tiles' thumbnails
// (GET /api/media/<hash>?size=preview&priority=1)
export function priorityUrl(url) {
    const text = String(url || '')
    if (!text || /[?&]priority=/.test(text))
        return text
    return text + (text.indexOf('?') >= 0 ? '&' : '?') + 'priority=1'
}


// 21.2: the states of the "Original" button (HD): grey - the preview is
// shown, blue - the original is loading, green - the original is shown
export function syncOriginalButton(pswp, slide) {
    if (!pswp)
        return
    if (pswp.originalButton) {
        const shown = !!(slide && slide.pswpOriginalShown)
        const loading = !!(slide && slide.pswpOriginalLoading)
        pswp.originalButton.classList.toggle('viewer_hd_loading', loading)
        pswp.originalButton.classList.toggle('viewer_hd_on', shown)
    }
    // 21.2: the resolution line of the caption follows the loading
    if (pswp.captionUpdate)
        pswp.captionUpdate()
}


// 21.2: "1280x853" - the size of an image in pixels
function sizeText(width, height) {
    const w = Number(width || 0)
    const h = Number(height || 0)
    return (w && h) ? (w + '\u00d7' + h) : ''
}


// 21.2: the expected size of the preview image: the original scaled down
// to previewSize with the same proportions (the server keeps them)
export function previewSizeText(data, previewSize) {
    const w = Number((data && data.width) || 0)
    const h = Number((data && data.height) || 0)
    if (!w || !h)
        return ''
    const limit = Number(previewSize || 0) || 1280
    const scale = Math.min(1, limit / Math.max(w, h))
    if (scale >= 1)
        return sizeText(w, h)
    return sizeText(Math.round(w * scale), Math.round(h * scale))
}


// 21.2: the resolution line of the viewer: the size of the image that
// is on the screen now and, separately, the size of the image that is
// loading at this moment (preview or original)
export function resolutionText(pswp, slide, previewSize) {
    if (!slide || !slide.data)
        return ''
    const data = slide.data
    const img = slideImage(pswp, slide)
    const originalUrl = originalSrc(data)
    const src = img ? (img.getAttribute('src') || '') : ''
    const isOriginalSrc = !!(originalUrl && src && src == originalUrl)
    const natural = (img && img.complete && img.naturalWidth) ?
        sizeText(img.naturalWidth, img.naturalHeight) : ''
    // While the next image is on its way the line keeps telling what is
    // on the screen now: the size of the last image that was loaded
    // into this slide
    if (natural) {
        slide.pswpShownSize = natural
        slide.pswpShownKind = isOriginalSrc ? 'оригинал' : 'превью'
    }
    let shownSize = natural || slide.pswpShownSize || ''
    let shownKind = slide.pswpShownKind ||
        (isOriginalSrc ? 'оригинал' : 'превью')
    // 11.6: until the preview arrives the slide shows the stretched tile:
    // the line tells its size (320 px, the thumbSize of the storage)
    const tile = slide.image && slide.image.placeholder ?
        slide.image.placeholder.element : null
    const tileSize = (tile && tile.tagName == 'IMG' && tile.complete &&
                      tile.naturalWidth) ?
        sizeText(tile.naturalWidth, tile.naturalHeight) : ''
    if (!shownSize && tileSize) {
        shownSize = tileSize
        shownKind = 'миниатюра'
    }
    const originalSize = sizeText(data.width, data.height)
    const previewText = previewSizeText(data, previewSize) || 'превью'
    let loadingKind = ''
    let loadingSize = ''
    if (slide.pswpOriginalLoading) {
        loadingKind = 'оригинал'
        loadingSize = originalSize
    } else if (img && !img.complete) {
        loadingKind = isOriginalSrc ? 'оригинал' : 'превью'
        loadingSize = isOriginalSrc ? originalSize : previewText
    } else if (!shownSize) {
        loadingKind = 'превью'
        loadingSize = previewText
    }
    const parts = []
    if (shownSize) {
        parts.push('показано ' + shownSize + ' (' + shownKind + ')')
    }
    // the loading part is left out when that very image is shown already
    if (loadingKind && (!shownSize || loadingKind != shownKind)) {
        parts.push('загружается ' + (loadingSize ?
                   (loadingSize + ' ') : '') + '(' + loadingKind + ')')
    }
    return parts.join(' \u00b7 ')
}


// 21.2: the <img> of the slide the viewer is showing now: the content
// image itself, never the stretched thumbnail PhotoSwipe puts in front
// of the first slide as a placeholder (it stays in the DOM a second
// after the image arrives, and its size is the 320 px thumbnail, not
// the photo on the screen)
function slideImage(pswp, slide) {
    if (!slide)
        return null
    const content = slide.content
    if (content && content.element && content.element.tagName == 'IMG')
        return content.element
    const holder = slide.holderElement
    if (!holder)
        return null
    const imgs = holder.querySelectorAll('img.pswp__img')
    for (let i = 0; i < imgs.length; i++) {
        if (!imgs[i].classList.contains('pswp__img--placeholder'))
            return imgs[i]
    }
    return null
}


// 21.2: the listeners of the loading of the original of a slide are
// taken off (the file is loaded or the slide has gone back to the
// preview)
function finishOriginal(slide, img) {
    if (!slide)
        return
    const handlers = slide.pswpOriginalHandlers
    if (handlers && img) {
        img.removeEventListener('load', handlers.load)
        img.removeEventListener('error', handlers.error)
    }
    slide.pswpOriginalHandlers = null
}


// 21.2: loads the original photo into the image that is on the screen:
// the browser shows the preview until the original arrives, so the zoom
// and the position stay, and the resolution line says what is loading
// at this moment
export function showOriginal(pswp, slide=null) {
    slide = slide || (pswp ? pswp.currSlide : null)
    if (!slide || !slide.data)
        return
    const data = slide.data
    const url = originalSrc(data)
    const img = slideImage(pswp, slide)
    if (!url || !img || url == data.src)
        return
    if (slide.pswpOriginalLoading || slide.pswpOriginalShown)
        return
    slide.pswpOriginalLoading = true
    // 21.7: the original goes before every other picture of the viewer:
    // the neighbours stop loading while it is on its way
    if (pswp.loads)
        pswp.loads.originalStarted()
    // the circle of the button turns blue at the very click and the
    // resolution line says which size is loading now
    syncOriginalButton(pswp, slide)
    img.fetchPriority = 'high'
    const handlers = {
        load: () => {
            finishOriginal(slide, img)
            slide.pswpOriginalLoading = false
            if (pswp.loads)
                pswp.loads.originalFinished()
            if (img.getAttribute('src') != url) {
                syncOriginalButton(pswp, pswp.currSlide)
                return
            }
            // the original is on the screen: the circle turns green
            slide.pswpOriginalShown = true
            syncOriginalButton(pswp, pswp.currSlide)
        },
        error: () => {
            finishOriginal(slide, img)
            slide.pswpOriginalLoading = false
            slide.pswpOriginalShown = false
            if (pswp.loads)
                pswp.loads.originalFinished()
            img.src = data.src
            syncOriginalButton(pswp, pswp.currSlide)
            notify('Не удалось загрузить оригинал фотографии')
        }
    }
    slide.pswpOriginalHandlers = handlers
    img.addEventListener('load', handlers.load)
    img.addEventListener('error', handlers.error)
    img.src = url
}


// 21.2: back to the preview (the "Original" button works as a toggle)
export function showPreview(pswp, slide=null) {
    slide = slide || (pswp ? pswp.currSlide : null)
    if (!slide || !slide.data || !slide.pswpOriginalShown)
        return
    const img = slideImage(pswp, slide)
    finishOriginal(slide, img)
    slide.pswpOriginalShown = false
    slide.pswpOriginalLoading = false
    if (pswp.loads)
        pswp.loads.originalFinished()
    if (img)
        img.src = slide.data.src
    syncOriginalButton(pswp, slide)
}


// 11.22: whether the event happened on the photo itself (and not on the
// background or on a button)
export function isViewerImage(originalEvent) {
    const target = originalEvent ? originalEvent.target : null
    return !!(target && target.classList &&
              target.classList.contains('pswp__img'))
}


// 11.22: a tap or a click on the photo shows and hides the panel of the
// viewer (the close cross, the buttons and the caption). The same class
// is used while the viewer is full screen: a tap brings the panel back
// and the cross closes the photo together with the full screen
export function toggleViewerBars(pswp) {
    if (!pswp)
        return
    // 11.5: a click on the photo closes the info panel first, then the
    // bars toggle as before
    if (infoPanelOpen()) {
        closeInfoPanel()
        return
    }
    // 11.15: the list of the auto slideshow closes together with the
    // bars of the photo
    if (pswp.autoplayMenuOpen)
        autoplayMenuShow(pswp, false)
    if (pswp.element)
        pswp.element.classList.toggle('pswp--ui-visible')
}


// gallery - the element with a.photo_link links, onRegister(lightbox, pswp) -
// an optional uiRegister handler (buttons and so on)
// provider - ui or the Share page: the template supplier (tplOpen)
// items - 11.24: the slides given by the code itself (the "view all"
// mode: the photos of all subfolders) instead of the links of a gallery
export async function lightboxOpen(gallery, onRegister=null, items=null) {
    if (!gallery && !items)
        return null
    const modules = await loadPhotoSwipe()
    const options = {
        pswpModule: modules.PhotoSwipe,
        // 21.7: the neighbours are loaded by ViewerLoads, one at a time
        // and only after the photo on the screen
        preload: [0, 0],
        // 11.3.2: the magnifier with the plus is gone from the bar (the
        // owner does not use it): zooming by pinch and the wheel stays
        zoom: false,
        // A tap on the background (where there is no photo) closes the viewer.
        // By default a mobile tap on the background only toggled the
        // control bars. A tap on the photo itself still shows and hides
        // the bars.
        tapAction: function (point, originalEvent) {
            const pswp = this
            if (isViewerImage(originalEvent))
                toggleViewerBars(pswp)
            else
                pswp.close()
        },
        // 11.22: a click of the mouse on the photo does the same as a
        // tap of the finger: it shows and hides the panel of the viewer
        // (the full screen is left by the cross and the panel comes
        // back by the same click). PhotoSwipe would close a small photo
        // by such a click
        imageClickAction: function (point, originalEvent) {
            toggleViewerBars(this)
        },
        getViewportSizeFn: () => {
            const rect = visualRect()
            if (rect)
                return {'x': Math.round(rect.width),
                        'y': Math.round(rect.height)}
            return {'x': document.documentElement.clientWidth,
                    'y': window.innerHeight}
        }
    }
    if (items) {
        // 11.24: the slides do not come from the page: no gallery, no
        // links in the DOM - the array of the items is the source
        options.dataSource = items
    } else {
        options.gallery = gallery
        options.children = 'a.photo_link'
    }
    const lightbox = new modules.PhotoSwipeLightbox(options)


// 24.9: the viewer is a layer of the browser history: Back closes
    // the viewer and stays on the page (a closed viewer takes its
    // history state away in its turn)
    lightbox.on('afterInit', () => {
        const pswp = lightbox.pswp
        layerPush('viewer', () => {
            try { pswp.close() } catch (err) {}
        })
        pswp.on('destroy', () => layerClose('viewer'))
    })

    // 11.6: every slide shows its stretched tile until its preview
    // arrives (PhotoSwipe gives the thumbnail placeholder to the first
    // slide only): no grey screen while the 1280 is on its way
    lightbox.addFilter('placeholderSrc', (placeholderSrc, content) => {
        const msrc = content && content.data ? content.data.msrc : ''
        return msrc || placeholderSrc
    })

    // The description and the photo name come from the link data
    lightbox.addFilter('domItemData', (itemData, element, linkEl) => {
        // When the photo sizes are missing (data-pswp-width/height empty),
        // take the thumbnail proportions: otherwise PhotoSwipe stretches
        // the photo into a 1200x1200 square
        if (!itemData.width || !itemData.height) {
            const img = linkEl ? linkEl.querySelector('img') : null
            if (img && img.naturalWidth && img.naturalHeight) {
                itemData.width = img.naturalWidth
                itemData.height = img.naturalHeight
            }
        }
        if (linkEl && linkEl.dataset) {
            itemData.caption = linkEl.dataset.pswpCaption || ''
            itemData.pswpTags = linkEl.dataset.pswpTags || ''
            itemData.photoName = linkEl.dataset.photoName || ''
            itemData.photoOrig = linkEl.dataset.photoOrig || ''
            itemData.pswpMeta = linkEl.dataset.pswpMeta || ''
            itemData.pswpDate = linkEl.dataset.pswpDate || ''
            itemData.pswpCamera = linkEl.dataset.pswpCamera || ''
            // 21.2: the slide shows the 1280 px preview; the original
            // photo is loaded only on demand (the "Original" button or a
            // strong zoom) and is the file "Download"/"Share" send
            itemData.photoOriginal = linkEl.dataset.photoOriginal ||
                itemData.src
            itemData.photoBytes = Number(linkEl.dataset.photoBytes || 0)
            // 11.3.2: the pencil (the photo card) and the bin (delete)
            // are shown only to those the server allows it
            itemData.photoCanEdit = linkEl.dataset.photoCanEdit == '1'
            itemData.photoCanDelete = linkEl.dataset.photoCanDelete == '1'
            // 11.13: the direct address of the file (its blob name)
            itemData['blobUrl'] = linkEl.dataset.photoBlob || ''
            // 11.6: the tile of this slide is the placeholder of the
            // viewer when it was not loaded by the queue yet: the photo
            // that the user swipes to loads its tile at once
            const thumbImg = linkEl.querySelector('img[data-thumb]')
            if (!itemData.msrc && thumbImg && thumbImg.dataset.thumb)
                itemData.msrc = thumbImg.dataset.thumb
        }
        // 21.7: the preview of the viewer is the most important request
        // of the site: the server makes its image before the thumbnails
        itemData.src = priorityUrl(itemData.src)
        return itemData
    })

    lightbox.on('uiRegister', () => {
        const pswp = lightbox.pswp
        if (!pswp)
            return
        // 11.2: the caption reads the counters of the folder from the
        // gallery element (data-photos-total, data-child-count)
        pswp.galleryElement = gallery
        // 21.7: the photo on the screen goes first: the tiles behind the
        // viewer let their connections go, the neighbours wait for it
        ThumbQueue.pause()
        pswp.on('destroy', () => ThumbQueue.resume())
        pswp.loads = new ViewerLoads(pswp)
        pswp.loads.init()
        pswp.on('viewportSize', () => applyViewport(pswp))
        const onViewportChange = () => {
            if (!pswp.isOpen)
                return
            // sizes are recalculated in updateSize, the position follows it
            pswp.updateSize(true)
            applyViewport(pswp)
        }
        const vv = window.visualViewport
        const onWindowScroll = () => {
            if (pswp.isOpen)
                applyViewport(pswp)
        }
        if (vv) {
            vv.addEventListener('resize', onViewportChange)
            vv.addEventListener('scroll', onViewportChange)
        }
        window.addEventListener('scroll', onWindowScroll)
        // 21.2: a strong zoom (pinch / double tap beyond 2.5x) loads the
        // original photo of the slide in the background and swaps it in
        // without moving the zoom or the position
        pswp.on('zoomPanUpdate', () => {
            const slide = pswp.currSlide
            if (!slide || !slide.zoomLevels)
                return
            const fit = slide.zoomLevels.fit || 0
            const level = slide.currZoomLevel || 0
            if (fit > 0 && level / fit >= ORIGINAL_ZOOM)
                showOriginal(pswp, slide)
        })
        pswp.on('close', () => {
            closeInfoPanel()
            // 21.7: the viewer is closed: the tiles keep loading
            ThumbQueue.resume()
            if (vv) {
                vv.removeEventListener('resize', onViewportChange)
                vv.removeEventListener('scroll', onViewportChange)
            }
            window.removeEventListener('scroll', onWindowScroll)
        })
        if (onRegister)
            onRegister(lightbox, pswp)
    })
    lightbox.init()
    return lightbox
}


function splitExt(name) {
    const idx = name.lastIndexOf('.')
    if (idx > 0 && idx < name.length - 1)
        return [name.slice(0, idx), name.slice(idx)]
    return [name, '']
}


function slideName(data) {
    const linkName = String(data.photoName || '').trim()
    if (linkName)
        return linkName
    const orig = String(data.photoOrig || '').trim()
    if (orig)
        return splitExt(orig)[0]
    return 'photo'
}


// Caption "Name - description" (14.3): name is the photo title,
// description comes from metadata; tags are not included.
function slideCaption(data) {
    const name = slideName(data)
    const desc = String(data.caption || '').trim()
    if (desc)
        return name + ' — ' + desc
    return name
}


function safeFileName(text) {
    let out = String(text || '').replace(/[\\/:*?"<>|\r\n\t]+/g, ' ')
    out = out.replace(/\s+/g, ' ').trim()
    return out
}


// A readable file name: "Name - description" with the original
// extension, cut to 120 characters.
function slideFileName(data) {
    const name = slideName(data)
    const desc = String(data.caption || '').trim()
    const parts = splitExt(name)
    let base = parts[0]
    if (desc)
        base += ' — ' + desc
    base = safeFileName(base)
    if (base.length > 120)
        base = base.slice(0, 120).trim()
    if (!base)
        base = 'photo'
    return base + parts[1]
}


// 15.5: the tags of a slide as a list ("#a #b" -> ["a", "b"])
function slideTags(data) {
    const text = data && data.pswpTags ? String(data.pswpTags) : ''
    return text.split(/\s+/).filter(t => t).map(t => t.replace(/^#+/, ''))
}


// The caption under the photo (description from album.json)
export function registerCaption(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'caption',
        order: 9,
        isButton: false,
        appendTo: 'root',
        html: '',
        onInit: (el, pswp) => {
            el.className = el.className + ' pswp__caption album_photo_caption'
            const update = () => {
                const slide = pswp.currSlide || null
                const data = slide ? slide.data : null
                const caption = data ? slideCaption(data) : ''
                const tags = data && data.pswpTags ? data.pswpTags : ''
                const metaLine = data ?
                    captionMetaText(data.pswpDate, '', data.pswpCamera) : ''
                const cfg = (provider && provider.config) ?
                    provider.config : {}
                const resolution = resolutionText(pswp, slide,
                                                  cfg['previewSize'])
                const tpl = provider.tplOpen('photo_viewer.html')
                tpl.assign(null)
                if (caption || tags || metaLine || resolution) {
                    tpl.assign('caption')
                    if (caption) {
                        tpl.assign('caption_text', {
                            'caption': escapeHtml(caption)})
                    }
                    if (metaLine) {
                        tpl.assign('caption_meta', {
                            'caption_meta': escapeHtml(metaLine)})
                    }
                    if (tags) {
                        // 15.5: a click on a tag opens the search by it
                        tpl.assign('caption_tags', {
                            'tags_html': tagsHtml(slideTags(data))})
                    }
                    if (resolution) {
                        // 21.2: the loaded size and the loading size
                        tpl.assign('caption_resolution', {
                            'resolution': escapeHtml(resolution)})
                    }
                }
                el.innerHTML = tpl.result()
                el.style.display =
                    (caption || tags || metaLine || resolution) ?
                    'block' : 'none'
            }
            // 21.2: the resolution line follows the loading of the photo:
            // load events do not bubble, the capture phase on the viewer
            // element catches them, and the caption is redrawn
            pswp.captionUpdate = update
            const root = pswp.element || document
            const onLoad = (e) => {
                const target = e.target
                if (!target || target.tagName != 'IMG')
                    return
                if (pswp.element && target.closest &&
                        !pswp.element.contains(target))
                    return
                update()
            }
            root.addEventListener('load', onLoad, true)
            root.addEventListener('error', onLoad, true)
            pswp.on('close', () => {
                root.removeEventListener('load', onLoad, true)
                root.removeEventListener('error', onLoad, true)
                if (pswp.captionUpdate === update)
                    pswp.captionUpdate = null
            })
            // 15.5: the tags of the caption are links to the search by
            // that tag: the viewer is closed and the search page opens
            el.addEventListener('click', (e) => {
                const link = e.target && e.target.closest ?
                    e.target.closest('a.tag') : null
                if (!link)
                    return
                e.preventDefault()
                e.stopPropagation()
                const href = link.getAttribute('href') || ''
                // 24.9: the navigation closes the viewer itself (the
                // layers of the old page go with the page): closing it
                // here would take a history state away and undo the
                // navigation
                if (href)
                    window.location.hash = href
            })
            pswp.on('change', update)
            update()
        }
    })
}


// The "Download" button (icon) in the viewer bar
export function registerDownloadButton(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'download-button',
        order: 9,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'download_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Скачать'
            el.setAttribute('aria-label', 'Скачать')
            pswp.on('change', () => {
                const data = pswp.currSlide.data
                // 21.2: "Download" always saves the original photo
                el.href = originalSrc(data)
                el.download = slideFileName(data)
            })
        }
    })
}


// 21.2: the "Original" button (HD) in the viewer bar: toggles between the
// preview and the original photo of the slide; the title tells the size
// of the original (a panorama may be tens of megabytes)
export function registerOriginalButton(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'original-button',
        order: 10,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'original_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Показать оригинал'
            el.setAttribute('aria-label', 'Оригинал')
            pswp.originalButton = el
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const slide = pswp.currSlide
                if (!slide)
                    return
                if (slide.pswpOriginalShown)
                    showPreview(pswp, slide)
                else
                    showOriginal(pswp, slide)
            })
            const refresh = () => {
                const data = pswp.currSlide ? pswp.currSlide.data : null
                const url = originalSrc(data)
                const differs = !!(data && url && url != data.src)
                el.style.display = differs ? '' : 'none'
                if (el) {
                    syncOriginalButton(pswp, pswp.currSlide)
                    const bytes = data ? Number(data.photoBytes || 0) : 0
                    el.title = bytes ?
                        'Оригинал (' + formatSize(bytes) + ')' :
                        'Показать оригинал'
                }
            }
            pswp.on('change', refresh)
            refresh()
        }
    })
}


// 11.15: the auto slideshow of the photo viewer (the owner's requirement):
// the round button in the top bar opens the list of intervals (2, 5, 10
// seconds, none); while an interval is chosen the viewer goes to the next
// photo itself. The choice belongs to one viewer: it is off ("нет") when
// the viewer opens again.

// 11.15: the delay of the auto slideshow in milliseconds, 0 - off
export function autoplayDelay(seconds) {
    const value = Number(seconds || 0)
    if (!(value > 0))
        return 0
    return value * 1000
}


// 11.15: takes the timer of the auto slideshow off (the viewer is closed,
// the tab is hidden, another interval is chosen)
export function autoplayStop(pswp) {
    if (!pswp)
        return
    if (pswp.autoplayTimer) {
        clearTimeout(pswp.autoplayTimer)
        pswp.autoplayTimer = null
    }
}


// 11.15: starts the timer of the auto slideshow over: the next photo is
// shown when the chosen interval has passed since that photo appeared on
// the screen. A hidden tab or an open list of intervals hold the timer.
export function autoplayRestart(pswp) {
    if (!pswp)
        return
    autoplayStop(pswp)
    const delay = autoplayDelay(pswp.autoplaySeconds)
    if (!delay || !pswp.isOpen || pswp.autoplayMenuOpen || document.hidden)
        return
    pswp.autoplayTimer = setTimeout(() => {
        pswp.autoplayTimer = null
        if (!pswp.isOpen || pswp.autoplayMenuOpen || document.hidden)
            return
        if (!autoplayDelay(pswp.autoplaySeconds))
            return
        // to the right: the next photo (PhotoSwipe loops at the last one)
        pswp.next()
        // a new slide restarts the timer by itself (the change event);
        // a folder with one photo gives no change, so it goes on here
        if (!pswp.autoplayTimer)
            autoplayRestart(pswp)
    }, delay)
}


// 11.15: the chosen interval is highlighted in the list, and the circle of
// the button turns green while the photos flip themselves
export function syncAutoplayButton(pswp) {
    if (!pswp)
        return
    const seconds = Number(pswp.autoplaySeconds || 0)
    if (pswp.autoplayButton)
        pswp.autoplayButton.classList.toggle('viewer_autoplay_on',
                                             autoplayDelay(seconds) > 0)
    if (!pswp.autoplayChoices)
        return
    for (let i = 0; i < pswp.autoplayChoices.length; i++) {
        const item = pswp.autoplayChoices[i]
        const value = Number(item.getAttribute('data-seconds') || 0)
        item.classList.toggle('viewer_autoplay_item_on', value == seconds)
    }
}


// 11.15: opens or closes the list of intervals; the timer is held while
// the list is open
export function autoplayMenuShow(pswp, show) {
    if (!pswp || !pswp.autoplayMenu)
        return
    pswp.autoplayMenuOpen = !!show
    pswp.autoplayMenu.style.display = show ? 'flex' : 'none'
    syncAutoplayButton(pswp)
    autoplayRestart(pswp)
}


// 11.15: the chosen interval (0 - "нет": the photos do not flip
// themselves): the list closes and the timer starts over
export function autoplaySet(pswp, seconds) {
    if (!pswp)
        return
    const value = Number(seconds || 0)
    pswp.autoplaySeconds = autoplayDelay(value) ? value : 0
    autoplayMenuShow(pswp, false)
}


// 11.15: the round button "Автолистание фото" in the top bar of the photo
// viewer: pressing it opens (or closes) the list of intervals. The list
// lives in the viewer root, not in the button: a .pswp__button clips its
// content (overflow: hidden)
export function registerAutoplayButton(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'autoplay-button',
        order: 15,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'autoplay_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Автолистание фото'
            el.setAttribute('aria-label', 'Автолистание фото')
            // the auto slideshow is off when the viewer opens
            pswp.autoplayButton = el
            pswp.autoplaySeconds = 0
            pswp.autoplayMenuOpen = false
            pswp.autoplayTimer = null
            const holder = document.createElement('div')
            holder.innerHTML = provider.tplRender('photo_viewer.html',
                                                  'autoplay_menu')
            const menu = holder.firstElementChild
            if (menu) {
                // the list fades away together with the bars of the viewer
                menu.classList.add('pswp__hide-on-close')
                menu.style.display = 'none'
                pswp.autoplayMenu = menu
                pswp.autoplayChoices =
                    menu.querySelectorAll('.viewer_autoplay_item')
                const root = pswp.element || document.body
                root.appendChild(menu)
                menu.addEventListener('click', (e) => {
                    e.preventDefault()
                    e.stopPropagation()
                    const item = e.target && e.target.closest ?
                        e.target.closest('.viewer_autoplay_item') : null
                    if (!item)
                        return
                    autoplaySet(pswp,
                                Number(item.getAttribute('data-seconds')))
                })
            }
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                autoplayMenuShow(pswp, !pswp.autoplayMenuOpen)
            })
            // a new photo (the timer, a swipe, an arrow) closes the list and
            // starts the interval of that photo over
            pswp.on('change', () => autoplayMenuShow(pswp, false))
            pswp.on('close', () => {
                autoplayMenuShow(pswp, false)
                autoplayStop(pswp)
            })
            // 21.4: a hidden tab does not flip the photos
            const onVisibility = () => autoplayRestart(pswp)
            document.addEventListener('visibilitychange', onVisibility)
            pswp.on('destroy', () => {
                autoplayStop(pswp)
                document.removeEventListener('visibilitychange',
                                             onVisibility)
                if (menu && menu.parentNode)
                    menu.parentNode.removeChild(menu)
            })
            syncAutoplayButton(pswp)
        }
    })
}


// 11.16: the keyboard of the photo viewer (the owner's requirement):
// "+"/"-" change the zoom, "*" fits the photo into the screen and "/"
// shows it pixel to pixel (1:1), the arrow keys move the photo when it
// is bigger than the screen (when it fits, the arrows switch the photos
// as before), F makes the viewer full screen and Escape leaves the full
// screen first (as the video viewer does, 12.8)
const KEY_ZOOM_STEP = 1.25
const KEY_PAN_STEP = 80
const KEY_PAN_STEP_FAST = 240


// 11.16: zooms the photo on the screen in (factor > 1) or out
export function zoomSlideBy(pswp, factor) {
    const slide = pswp ? pswp.currSlide : null
    if (!slide || !slide.isZoomable || !slide.isZoomable())
        return
    const levels = slide.zoomLevels || {}
    const min = levels.fit || levels.initial || 1
    const max = levels.max || min
    const current = slide.currZoomLevel || min
    let next = current * factor
    if (next > max)
        next = max
    if (next < min)
        next = min
    if (Math.abs(next - current) < 0.001)
        return
    slide.zoomTo(next, null, 200)
}


// 11.16: "*": the photo is fitted into the screen again (the smallest
// zoom level of the slide). A photo that fits the screen is panned by
// nobody, so the arrows switch the photos again
export function fitSlide(pswp) {
    const slide = pswp ? pswp.currSlide : null
    if (!slide || !slide.isZoomable || !slide.isZoomable())
        return
    const levels = slide.zoomLevels || {}
    const fit = levels.fit || levels.initial || 1
    const current = slide.currZoomLevel || fit
    if (Math.abs(fit - current) < 0.001)
        return
    slide.zoomTo(fit, null, 200)
}


// 11.16: "/": the photo pixel to pixel (1:1) - the zoom level 1 of
// PhotoSwipe shows one pixel of the picture as one pixel of the screen
// (a strong zoom, so the viewer loads the original file by itself)
export function actualSizeSlide(pswp) {
    const slide = pswp ? pswp.currSlide : null
    if (!slide || !slide.isZoomable || !slide.isZoomable())
        return
    const levels = slide.zoomLevels || {}
    const max = levels.max || 1
    const next = Math.min(1, max)
    const current = slide.currZoomLevel || levels.fit || next
    if (Math.abs(next - current) < 0.001)
        return
    slide.zoomTo(next, null, 200)
}


// 11.16: moves the zoomed photo by one step of the arrow keys; False
// when the photo fits the screen (the arrows switch the photos)
export function panSlideBy(pswp, dx, dy) {
    const slide = pswp ? pswp.currSlide : null
    if (!slide || !slide.zoomLevels ||
            !(slide.currZoomLevel > slide.zoomLevels.fit))
        return false
    slide.pan.x += dx
    slide.pan.y += dy
    slide.panTo(slide.pan.x, slide.pan.y)
    return true
}


// 12.8/11.16: the full screen of the viewer (the photo with its caption
// and buttons): F on the keyboard, the round button of the bottom right
// corner (11.22), Escape leaves it first
export function toggleViewerFullscreen(pswp, force) {
    const el = pswp ? pswp.element : null
    if (!el || !document.fullscreenEnabled)
        return
    const want = (force === undefined) ?
        !document.fullscreenElement : !!force
    try {
        if (want) {
            const req = el.requestFullscreen || el.webkitRequestFullscreen
            if (req)
                req.call(el)
        } else if (document.exitFullscreen) {
            document.exitFullscreen()
        } else if (document.webkitExitFullscreen) {
            document.webkitExitFullscreen()
        }
    } catch (err) {}
}


// 11.22: whether the browser can make an element full screen at all
// (iPhone Safari can not: the button is not shown there)
export function fullscreenSupported() {
    if (!document.fullscreenEnabled)
        return false
    const probe = document.createElement('div')
    return !!(probe.requestFullscreen || probe.webkitRequestFullscreen)
}


// 11.22: the state of the full screen is mirrored on the button of the
// viewer: the corners look inwards while the viewer is full screen
export function syncFullscreenButton(pswp) {
    const el = pswp ? pswp.fullscreenButton : null
    if (!el)
        return
    const on = !!document.fullscreenElement
    el.classList.toggle('viewer_fs_on', on)
    const title = on ? 'Выйти из полноэкранного режима' : 'Во весь экран'
    el.title = title
    el.setAttribute('aria-label', title)
}


// 11.22: the round "full screen" button of the photo viewer (the owner's
// requirement): the phone has no F key, so the full screen of the photo
// is a button in the bottom right corner - where the video player keeps
// its own. In the full screen a tap on the photo shows and hides the
// panel above (the close cross and the rest), a second tap hides it
// again; closing the viewer leaves the full screen too
export function registerFullscreenButton(lightbox, pswp, provider) {
    if (!fullscreenSupported())
        return
    pswp.ui.registerElement({
        name: 'fullscreen-button',
        order: 17,
        isButton: true,
        tagName: 'a',
        // the button lives in the root of the viewer (not in the top
        // bar), in the corner of the screen
        appendTo: 'root',
        html: provider.tplRender('photo_viewer.html', 'fullscreen_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            // 11.25: a square of its own (the size is in the CSS), not a
            // round button: nothing to pad
            el.style.padding = '0px'
            el.classList.add('viewer_fs_btn')
            el.setAttribute('role', 'button')
            pswp.fullscreenButton = el
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                toggleViewerFullscreen(pswp)
            })
            // the browser leaves the full screen by itself (the Back
            // gesture, Escape outside the viewer): the button follows
            const onFullscreen = () => syncFullscreenButton(pswp)
            document.addEventListener('fullscreenchange', onFullscreen)
            document.addEventListener('webkitfullscreenchange',
                                      onFullscreen)
            pswp.on('close', () => {
                // 11.22: the photo is closed - the full screen goes away
                // with it (the close cross in the corner does both)
                if (document.fullscreenElement)
                    toggleViewerFullscreen(pswp, false)
            })
            pswp.on('destroy', () => {
                document.removeEventListener('fullscreenchange',
                                             onFullscreen)
                document.removeEventListener('webkitfullscreenchange',
                                             onFullscreen)
            })
            syncFullscreenButton(pswp)
        }
    })
}


// 11.24: the random order of the "view all" mode. The button "Random"
// of the top bar turns it on (the round label turns green) and off
// again: on - the next photo is a random one of the whole set and
// "previous" brings back the photo that was on the screen before;
// off - the photos go in the usual order. The mode is offered only
// where the slides came from the code (options.viewAll)
export function randomIndex(pswp, from, num) {
    if (num <= 1)
        return from
    let pick = Math.floor(Math.random() * (num - 1))
    if (pick >= from)
        pick += 1
    return pick
}


// 11.24: the navigation of the viewer goes through mainScroll
// .moveIndexBy: arrows, keys, swipes and next()/prev() all end there.
// The wrapper turns the step to the right into a jump to a random photo
// and the step to the left into the way back along the history of the
// photos that were on the screen while the random order was on
export function installRandomNavigation(pswp) {
    const scroll = pswp ? pswp.mainScroll : null
    if (!scroll || scroll._randomHooked)
        return
    scroll._randomHooked = true
    const original = scroll.moveIndexBy.bind(scroll)
    scroll.moveIndexBy = function (diff, animate, velocityX) {
        if (pswp.randomOn && diff && !pswp.randomJump) {
            const num = pswp.getNumItems()
            const from = pswp.potentialIndex
            if (num > 1) {
                let target = null
                if (diff > 0) {
                    target = randomIndex(pswp, from, num)
                    pswp.randomHistory.push(from)
                } else if (pswp.randomHistory.length) {
                    target = pswp.randomHistory.pop()
                }
                if (target !== null && target !== undefined) {
                    pswp.randomJump = true
                    try {
                        pswp.goTo(target)
                    } finally {
                        pswp.randomJump = false
                    }
                    return true
                }
            }
        }
        return original(diff, animate, velocityX)
    }
}


// 11.24: the state of the "Random" button of the "view all" mode:
// green and active when the random order is on
export function syncRandomButton(pswp) {
    const el = pswp ? pswp.randomButton : null
    if (!el)
        return
    const on = !!pswp.randomOn
    el.classList.toggle('viewer_random_on', on)
    // 11.24: the caption of the button is a tooltip of its own (below the
    // icon, on hover), so the browser's title is not used
    el.setAttribute('aria-label', 'Случайный порядок фотографий')
}


// 11.24/11.25: the button "Random" of the photo viewer: it is in every
// viewer now (the folder page, the "view all" page, the public share
// page): off by default, a press turns the random order on or off
export function registerRandomButton(lightbox, pswp, provider, options) {
    if (options && options.noRandom)
        return
    pswp.ui.registerElement({
        name: 'random-button',
        order: 10,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'random_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            // 11.24: the caption under the icon is drawn outside the
            // button box (the button clips its content by itself)
            el.style.overflow = 'visible'
            el.classList.add('viewer_random_btn')
            pswp.randomButton = el
            pswp.randomOn = false
            pswp.randomHistory = []
            pswp.randomJump = false
            installRandomNavigation(pswp)
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                pswp.randomOn = !pswp.randomOn
                // 11.24: the photo on the screen is the start of the
                // way back through the randomly chosen ones
                pswp.randomHistory = pswp.randomOn ?
                    [pswp.potentialIndex] : []
                syncRandomButton(pswp)
            })
            pswp.on('destroy', () => {
                pswp.randomOn = false
                pswp.randomHistory = []
            })
            syncRandomButton(pswp)
        }
    })
}


// 11.16: the keys of the photo viewer: +/-, the arrows and F; the keys
// are taken before the keyboard of PhotoSwipe, so a zoomed photo is
// moved by the arrows instead of switching the photos
export function registerKeyboardControls(lightbox, pswp, provider) {
    pswp.on('keydown', (ev) => {
        const e = ev.originalEvent || {}
        const key = e.key || ''
        if (!key)
            return
        if (key == 'Escape') {
            // 12.8: Escape leaves the full screen first and keeps the
            // viewer open; the next Escape closes it
            if (document.fullscreenElement) {
                ev.preventDefault()
                toggleViewerFullscreen(pswp, false)
            }
            return
        }
        if (key == 'f' || key == 'F' ||
                key == '\u0430' || key == '\u0410') {
            // 12.8: F switches the viewer to the full screen and back
            // (on the Russian layout the same key gives "\u0430")
            ev.preventDefault()
            toggleViewerFullscreen(pswp)
            return
        }
        if (key == '+' || key == '=') {
            ev.preventDefault()
            zoomSlideBy(pswp, KEY_ZOOM_STEP)
            return
        }
        if (key == '-' || key == '_') {
            ev.preventDefault()
            zoomSlideBy(pswp, 1 / KEY_ZOOM_STEP)
            return
        }
        // 11.16: "*" fits the photo into the screen, "/" shows it pixel
        // to pixel (1:1). The keys are also read by their place on the
        // keyboard (e.code): on the Russian layout the key "/" types "."
        if (key == '*' || e.code == 'NumpadMultiply' ||
                (e.code == 'Digit8' && e.shiftKey)) {
            ev.preventDefault()
            fitSlide(pswp)
            return
        }
        if (key == '/' || e.code == 'Slash' || e.code == 'NumpadDivide') {
            ev.preventDefault()
            actualSizeSlide(pswp)
            return
        }
        if (key != 'ArrowLeft' && key != 'ArrowRight' &&
                key != 'ArrowUp' && key != 'ArrowDown')
            return
        const step = e.shiftKey ? KEY_PAN_STEP_FAST : KEY_PAN_STEP
        let dx = 0
        let dy = 0
        if (key == 'ArrowLeft')
            dx = step
        else if (key == 'ArrowRight')
            dx = -step
        else if (key == 'ArrowUp')
            dy = step
        else
            dy = -step
        // a photo that fits the screen is left to PhotoSwipe: the arrow
        // switches the photos (arrowKeys)
        if (panSlideBy(pswp, dx, dy))
            ev.preventDefault()
    })
}


// 11.17: the round button "copy the photo into another folder": the page
// module opens the folder picker above the viewer (the option
// onCopyToFolder); after the choice the photo is added to that folder
// too, the picker closes and the viewer stays on the same photo
export function registerCopyButton(lightbox, pswp, provider, options) {
    if (!options || !options.onCopyToFolder ||
            (provider && provider.sharePage))
        return
    pswp.ui.registerElement({
        name: 'copy-button',
        order: 16,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'copy_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Скопировать фотографию в другую папку'
            el.setAttribute('aria-label', 'Скопировать в папку')
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const slide = pswp.currSlide
                if (slide && slide.data && options.onCopyToFolder)
                    options.onCopyToFolder(slideViewData(pswp, slide))
            })
            const refresh = () => {
                const slide = pswp.currSlide
                const data = slide ? slide.data : null
                el.style.display = (data && data.photoName) ? '' : 'none'
            }
            pswp.on('change', refresh)
            refresh()
        }
    })
}


// 11.17: while a dialog (the folder picker) is open above the viewer the
// keys and the focus do not reach the viewer under it: PhotoSwipe
// listens on the document and takes the focus back; returns the
// function that takes the guard off
export function holdViewerInput(onEscape=null) {
    const onKey = (ev) => {
        ev.stopPropagation()
        if (ev.key == 'Escape') {
            ev.preventDefault()
            if (onEscape)
                onEscape()
        }
    }
    const onFocus = (ev) => ev.stopPropagation()
    document.addEventListener('keydown', onKey, true)
    document.addEventListener('focusin', onFocus, true)
    return () => {
        document.removeEventListener('keydown', onKey, true)
        document.removeEventListener('focusin', onFocus, true)
    }
}


// The hash of the media file of a slide: the viewer knows it from the
// /api/media/<hash> source
export function mediaHash(data) {
    const src = String((data && data.src) || '')
    const m = /\/api\/media\/([0-9a-f]{64})/.exec(src)
    return m ? m[1] : ''
}


// The "Info" button (icon) in the viewer bar: the exif of the photo
// (11.3). Shown only when the photo has metadata.
export function registerInfoButton(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'info-button',
        order: 8,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'info_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Сведения о фотографии'
            el.setAttribute('aria-label', 'Сведения')
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const data = pswp.currSlide ? pswp.currSlide.data : null
                if (!data || !data.pswpMeta)
                    return
                toggleInfoPanel(provider, mediaHash(data), 'photo')
            })
            const refresh = () => {
                const data = pswp.currSlide ? pswp.currSlide.data : null
                const has = !!(data && data.pswpMeta)
                el.style.display = has ? '' : 'none'
                syncInfoPanel(provider, has ? mediaHash(data) : '',
                              'photo')
            }
            pswp.on('change', refresh)
            refresh()
        }
    })
}


// The "Share" button sends the photo itself (the file), not a link.
// On Android, when the site is open over HTTPS, the system share
// menu opens (Telegram, messengers, etc.) with the image attached;
// otherwise the image is copied to the clipboard (if supported),
// otherwise the file is downloaded.
export function registerShareButton(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'share-button',
        order: 7,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'share_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Поделиться фотографией'
            el.setAttribute('aria-label', 'Поделиться')
            el.addEventListener('click', (e) => {
                e.preventDefault()
                shareCurrentPhoto(pswp)
            })
        }
    })
}


// 11.21: the pressed button of the viewer blinks: the copy is silent
// (the address goes to the clipboard, a popup is not a prompt), so the
// owner has to see that the press worked
export function blinkButton(el) {
    if (!el || !el.classList)
        return
    el.classList.remove('viewer_copy_blink')
    // the animation starts again when the class is put back: the
    // browser needs a frame without it
    void el.offsetWidth
    el.classList.add('viewer_copy_blink')
    clearTimeout(el._blinkTimer)
    el._blinkTimer = setTimeout(() => {
        el.classList.remove('viewer_copy_blink')
    }, 600)
}


// 11.12: copies the address into the clipboard; when the browser refuses
// the clipboard, the address is shown to be copied by hand (never a
// silent nothing). 11.21: the button blinks at once, and a popup in the
// viewer says that the address is in the clipboard
export function copyLinkOrShow(url, title, el=null) {
    blinkButton(el)
    copyToClipboard(url).then(() => {
        notify('Скопировано в буфер обмена')
    }).catch(() => {
        try {
            window.prompt(title, url)
        } catch (err) {
            notify('Не удалось скопировать ссылку')
        }
    })
}


// 11.12: the round button "copy the link of this photo": the address of
// the site page that opens this very folder with this very photo on the
// screen (the option photoLink of the page module gives the address; the
// share page has no such page)
export function registerLinkButton(lightbox, pswp, provider, options) {
    if (!options || !options.photoLink || (provider && provider.sharePage))
        return
    pswp.ui.registerElement({
        name: 'link-button',
        order: 13,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'link_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Скопировать ссылку на сайт: откроется эта папка ' +
                       'с этим фото'
            el.setAttribute('aria-label', 'Ссылка на фото на сайте')
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const data = pswp.currSlide ? pswp.currSlide.data : null
                const hash = mediaHash(data)
                if (!hash)
                    return
                const url = options.photoLink(hash,
                                              (data && data.folderPath) || '')
                if (url)
                    copyLinkOrShow(url, 'Ссылка на фото:', el)
            })
            const refresh = () => {
                const data = pswp.currSlide ? pswp.currSlide.data : null
                el.style.display = mediaHash(data) ? '' : 'none'
            }
            pswp.on('change', refresh)
            refresh()
        }
    })
}


// 11.13: the round button "copy the direct address of the file": the
// address is the name of the blob itself (/photos/<hash>.<ext>), it
// opens the file without a session and never expires
export function registerBlobLinkButton(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'blob-link-button',
        order: 14,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'blob_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Скопировать прямой адрес файла (/photos/...)'
            el.setAttribute('aria-label', 'Прямой адрес файла')
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const data = pswp.currSlide ? pswp.currSlide.data : null
                const url = blobAddress(data)
                if (url)
                    copyLinkOrShow(url, 'Адрес файла:', el)
            })
            const refresh = () => {
                const data = pswp.currSlide ? pswp.currSlide.data : null
                el.style.display = blobAddress(data) ? '' : 'none'
            }
            pswp.on('change', refresh)
            refresh()
        }
    })
}


// 11.13: the absolute address of the blob of the slide:
// <origin>/photos/<hash>.<ext> (the server gives it as blobUrl)
export function blobAddress(data) {
    const blobUrl = data && data['blobUrl'] ? String(data['blobUrl']) : ''
    if (!blobUrl)
        return ''
    // 11.13: the public name of the site when it is set in the config
    return siteOrigin() + blobUrl
}


// 11.3.2: the pencil of the viewer: opens the card of the photo that is
// on the screen (the option onEdit of the page module); "Отмена" of the
// card returns to the very same photo
export function registerEditButton(lightbox, pswp, provider, options) {
    pswp.ui.registerElement({
        name: 'edit-button',
        order: 11,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'edit_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Описание и теги фотографии'
            el.setAttribute('aria-label', 'Редактировать')
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const slide = pswp.currSlide
                if (slide && slide.data && options && options.onEdit)
                    options.onEdit(slideViewData(pswp, slide))
            })
            const refresh = () => {
                const slide = pswp.currSlide
                const data = slide ? slide.data : null
                const allowed = !!(data && data.photoCanEdit && options &&
                                   options.onEdit)
                el.style.display = allowed ? '' : 'none'
            }
            pswp.on('change', refresh)
            refresh()
        }
    })
}


// 11.3.2: the bin of the viewer: deletes the photo (its author and the
// administrator only, the server says so with canDelete), asks first and
// the viewer goes on to the next photo
export function registerDeleteButton(lightbox, pswp, provider, options) {
    pswp.ui.registerElement({
        name: 'delete-button',
        order: 12,
        isButton: true,
        tagName: 'a',
        html: provider.tplRender('photo_viewer.html', 'delete_icon'),
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Удалить фотографию'
            el.setAttribute('aria-label', 'Удалить')
            el.addEventListener('click', (e) => {
                e.preventDefault()
                e.stopPropagation()
                const slide = pswp.currSlide
                if (slide && slide.data && options && options.onDelete)
                    options.onDelete(slideViewData(pswp, slide))
            })
            // 11.3.2: the Del key deletes the photo on the screen exactly
            // like the bin does: the question is answered with Enter
            // (delete) or Escape (keep the photo)
            pswp.on('keydown', (ev) => {
                const key = ev.originalEvent ? ev.originalEvent.key : ''
                if (key != 'Delete')
                    return
                const slide = pswp.currSlide
                const data = slide ? slide.data : null
                if (!(data && data.photoCanDelete && options &&
                      options.onDelete))
                    return
                ev.preventDefault()
                options.onDelete(slideViewData(pswp, slide))
            })
            const refresh = () => {
                const slide = pswp.currSlide
                const data = slide ? slide.data : null
                const allowed = !!(data && data.photoCanDelete && options &&
                                   options.onDelete)
                el.style.display = allowed ? '' : 'none'
            }
            pswp.on('change', refresh)
            refresh()
        }
    })
}


// 11.3.2: what the page module knows about the slide of the viewer: the
// hash of the media, the name of the link, the preview address, the
// description and the tags
export function slideViewData(pswp, slide) {
    const data = slide && slide.data ? slide.data : {}
    return {
        'hash': mediaHash(data),
        'photoName': data.photoName || '',
        'preview': data.src || '',
        'caption': data.caption || '',
        'tags': slideTags(data),
        'canEdit': !!data.photoCanEdit,
        'canDelete': !!data.photoCanDelete,
        // 11.24: the folder the photo of the "view all" mode is from
        'folderPath': data.folderPath || ''}
}


// 11.9/11.25: the hash of a media address ("/api/media/<hash>?size=preview"
// and the public one of a share link "/api/share/<token>/photo/<hash>")
export function mediaHashOfUrl(url) {
    const m = /\/api\/(?:media|share\/[0-9a-f]+\/photo)\/([0-9a-f]{64})/
        .exec(String(url || ''))
    return m ? m[1] : ''
}


// 11.23: the photo was turned in the card (the blob got a new name): the
// slide on the screen is redrawn from the turned file and its links
// lead to the new blob
export function applyViewerRotated(pswp, oldHash, resp) {
    if (!pswp || !resp || !resp['hash'])
        return
    const holders = pswp.mainScroll ? (pswp.mainScroll.itemHolders || []) : []
    let rebuilt = []
    for (let holder of holders) {
        const slide = holder ? holder.slide : null
        if (!slide || !slide.data)
            continue
        if (mediaHash(slide.data) != oldHash)
            continue
        const data = slide.data
        patchRotatedData(data, resp)
        const index = slide.index
        // 11.23: the slides of the "view all" mode come from the array
        // of the options, not from the page: its item is patched too
        const source = pswp.options ? pswp.options.dataSource : null
        if (source && source[index] && source[index] !== data)
            patchRotatedData(source[index], resp)
        // the original of the old blob is gone: the HD button shows the
        // preview again
        slide.pswpOriginalShown = false
        slide.pswpOriginalLoading = false
        rebuilt.push(index)
    }
    if (!rebuilt.length)
        return
    // 11.23: PhotoSwipe measures the picture once, when the slide is built
    // (zoom levels, pan area, the box of the image): with the new width
    // and height the old numbers stretch the turned photo, so every slide
    // of that photo is built again from its (patched) data
    for (let index of rebuilt) {
        if (pswp.refreshSlideContent) {
            pswp.refreshSlideContent(index)
        } else {
            const holders = pswp.mainScroll ?
                (pswp.mainScroll.itemHolders || []) : []
            for (let holder of holders) {
                const slide = holder ? holder.slide : null
                if (slide && slide.index === index && slide.data) {
                    const img = slideImage(pswp, slide)
                    if (img)
                        img.src = slide.data.src
                }
            }
        }
    }
    const current = pswp.currSlide
    if (current) {
        current.pswpOriginalShown = false
        current.pswpOriginalLoading = false
        syncOriginalButton(pswp, current)
    }
    if (pswp.updateSize)
        pswp.updateSize(true)
    if (pswp.captionUpdate)
        pswp.captionUpdate()
}


// 11.23: the addresses and the sizes of the turned photo in one item of
// the viewer (its own data and the item of the "view all" array)
export function patchRotatedData(data, resp) {
    if (!data || !resp)
        return
    if (resp['preview'])
        data.src = priorityUrl(resp['preview'])
    if (resp['url'])
        data.photoOriginal = resp['url']
    if (resp['blobUrl'])
        data['blobUrl'] = resp['blobUrl']
    if (resp['width'])
        data.width = resp['width']
    if (resp['height'])
        data.height = resp['height']
}


// 11.9: the card of a photo was saved: the caption of the viewer shows
// the new description and tags at once (the viewer stays where it was)
export function applyViewerMeta(pswp, hash, info) {
    if (!pswp)
        return
    const holders = pswp.mainScroll ? (pswp.mainScroll.itemHolders || []) : []
    for (let holder of holders) {
        const slide = holder ? holder.slide : null
        if (!slide || !slide.data)
            continue
        if (mediaHash(slide.data) != hash)
            continue
        slide.data.caption = info['caption'] || ''
        slide.data.pswpTags = (info['tags'] || []).map(
            t => '#' + t).join(' ')
    }
    if (pswp.captionUpdate)
        pswp.captionUpdate()
}


// The whole interactive part of the viewer: caption, Info, Share,
// Download, Original, the auto slideshow, copying into another folder
// and, when the page module allows it, the pencil (the photo card) and
// the bin (delete); the keyboard of the viewer (11.16)
export function registerViewerUi(lightbox, pswp, provider, options=null) {
    registerCaption(lightbox, pswp, provider)
    registerInfoButton(lightbox, pswp, provider)
    registerShareButton(lightbox, pswp, provider)
    registerDownloadButton(lightbox, pswp, provider)
    registerOriginalButton(lightbox, pswp, provider)
    registerAutoplayButton(lightbox, pswp, provider)
    registerCopyButton(lightbox, pswp, provider, options)
    registerFullscreenButton(lightbox, pswp, provider)
    registerRandomButton(lightbox, pswp, provider, options)
    registerEditButton(lightbox, pswp, provider, options)
    registerDeleteButton(lightbox, pswp, provider, options)
    registerLinkButton(lightbox, pswp, provider, options)
    registerBlobLinkButton(lightbox, pswp, provider)
    registerKeyboardControls(lightbox, pswp, provider)
}


// The viewer popup notification (styles in ui.css: .photo_notify)
export function notify(text) {
    let box = document.getElementById('photo_notify')
    if (!box) {
        box = document.createElement('div')
        box.id = 'photo_notify'
        box.className = 'photo_notify'
        document.body.appendChild(box)
    }
    box.textContent = text === null || text === undefined ?
        '' : String(text)
    box.style.display = 'block'
    clearTimeout(box._timer)
    box._timer = setTimeout(() => { box.style.display = 'none' }, 3000)
}


function blobToPng(blob) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(blob)
        const img = new Image()
        img.onload = () => {
            try {
                const canvas = document.createElement('canvas')
                canvas.width = img.naturalWidth
                canvas.height = img.naturalHeight
                canvas.getContext('2d').drawImage(img, 0, 0)
                URL.revokeObjectURL(url)
                canvas.toBlob((png) => {
                    if (png)
                        resolve(png)
                    else
                        reject(new Error('png error'))
                }, 'image/png')
            } catch (err) {
                URL.revokeObjectURL(url)
                reject(err)
            }
        }
        img.onerror = () => {
            URL.revokeObjectURL(url)
            reject(new Error('image load error'))
        }
        img.src = url
    })
}


export function downloadBlob(blob, name) {
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = name || 'photo.jpg'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 10000)
}


async function shareCurrentPhoto(pswp) {
    if (!pswp || !pswp.currSlide || !pswp.currSlide.data)
        return
    const data = pswp.currSlide.data
    // 21.2: the shared file is the original photo, not the preview
    const url = originalSrc(data)
    const name = slideFileName(data)
    const title = slideName(data)
    const text = slideCaption(data)

    let blob
    try {
        const resp = await fetch(url, {credentials: 'same-origin'})
        if (!resp.ok)
            throw new Error('HTTP ' + resp.status)
        blob = await resp.blob()
    } catch (err) {
        notify('Не удалось получить фотографию: ' + (err.message || err))
        return
    }
    const type = blob.type || data.type || 'image/jpeg'
    const file = new File([blob], name, {type: type})

    // 1. The system share menu (Android: Telegram, messengers...)
    if (navigator.canShare && navigator.canShare({files: [file]})) {
        try {
            await navigator.share({files: [file], title: title,
                                   text: text})
            return
        } catch (err) {
            if (err && err.name === 'AbortError')
                return
        }
    }

    // 2. Clipboard: copy the image itself (needs HTTPS/localhost)
    if (navigator.clipboard && navigator.clipboard.write &&
            window.ClipboardItem) {
        try {
            const png = await blobToPng(blob)
            await navigator.clipboard.write([
                new ClipboardItem({'image/png': png})
            ])
            notify('Фотография скопирована в буфер обмена')
            return
        } catch (err) {
            // fall back to the next variant
        }
    }

    // 3. Fallback: download the file (on Android into "Downloads",
    // from where it can be shared through any application)
    downloadBlob(blob, name)
    notify('Файл сохранён в «Загрузки» — поделиться можно из галереи')
}
