import { captionMetaText, closeInfoPanel, infoPanelOpen,
         syncInfoPanel, toggleInfoPanel, visualRect } from './InfoPanel.js'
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


// 11.2: the counters of the folder the photo comes from (the numbers
// are put on the gallery element by the page: data-photos-total and
// data-child-count)
export function galleryCountersText(pswp) {
    const gallery = pswp ? pswp.galleryElement : null
    const data = gallery ? (gallery.dataset || {}) : {}
    const photos = Number(data.photosTotal || 0)
    if (!photos)
        return ''
    const parts = [sprintf('%d фото', photos)]
    const children = Number(data.childCount || 0)
    if (children) {
        parts.push(sprintf('%d %s', children,
                           pluralRu(children, 'подпапка', 'подпапки',
                                    'подпапок')))
    }
    return parts.join(' \u00b7 ')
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
    const shownSize = natural || slide.pswpShownSize || ''
    const shownKind = slide.pswpShownKind ||
        (isOriginalSrc ? 'оригинал' : 'превью')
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


// gallery - the element with a.photo_link links, onRegister(lightbox, pswp) -
// an optional uiRegister handler (buttons and so on)
// provider - ui or the Share page: the template supplier (tplOpen)
export async function lightboxOpen(gallery, onRegister=null) {
    if (!gallery)
        return null
    const modules = await loadPhotoSwipe()
    const lightbox = new modules.PhotoSwipeLightbox({
        gallery: gallery,
        children: 'a.photo_link',
        pswpModule: modules.PhotoSwipe,
        // 21.7: the neighbours are loaded by ViewerLoads, one at a time
        // and only after the photo on the screen
        preload: [0, 0],
        // A tap on the background (where there is no photo) closes the viewer.
        // By default a mobile tap on the background only toggled the
        // control bars. A tap on the photo itself still shows and hides
        // the bars.
        tapAction: function (point, originalEvent) {
            const pswp = this
            const target = originalEvent ? originalEvent.target : null
            const isImage = target && target.classList &&
                            target.classList.contains('pswp__img')
            if (isImage) {
                // 11.5: a click on the photo closes the info
                // panel first, then the bars toggle as before
                if (infoPanelOpen()) {
                    closeInfoPanel()
                    return
                }
                if (pswp.element)
                    pswp.element.classList.toggle('pswp--ui-visible')
                return
            }
            pswp.close()
        },
        getViewportSizeFn: () => {
            const rect = visualRect()
            if (rect)
                return {'x': Math.round(rect.width),
                        'y': Math.round(rect.height)}
            return {'x': document.documentElement.clientWidth,
                    'y': window.innerHeight}
        }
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
                const folderLine = galleryCountersText(pswp)
                const tpl = provider.tplOpen('photo_viewer.html')
                tpl.assign(null)
                if (caption || tags || metaLine || resolution ||
                        folderLine) {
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
                    if (folderLine) {
                        // 11.2: how many photos and subfolders the
                        // folder of the photo has
                        tpl.assign('caption_folder', {
                            'folder': escapeHtml(folderLine)})
                    }
                }
                el.innerHTML = tpl.result()
                el.style.display =
                    (caption || tags || metaLine || resolution ||
                     folderLine) ? 'block' : 'none'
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
                try { pswp.close() } catch (err) {}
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


// The whole interactive part of the viewer: caption, Info, Share,
// Download
export function registerViewerUi(lightbox, pswp, provider) {
    registerCaption(lightbox, pswp, provider)
    registerInfoButton(lightbox, pswp, provider)
    registerShareButton(lightbox, pswp, provider)
    registerDownloadButton(lightbox, pswp, provider)
    registerOriginalButton(lightbox, pswp, provider)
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
