import PhotoSwipeLightbox from '../vendor/photoswipe/photoswipe-lightbox.esm.js'
import PhotoSwipe from '../vendor/photoswipe/photoswipe.esm.js'


// PhotoSwipe берёт размеры из layout viewport
// (document.documentElement.clientWidth и window.innerHeight). Но телефон
// может показывать страницу в масштабе: режим
// «Версия для ПК» или приближение двумя пальцами. Тогда видимая область — это
// visual viewport, а не layout viewport: слайды разъезжаются, листание не
// работает. Поэтому просмотрщик подгоняется под visual viewport.
function visualRect() {
    const vv = window.visualViewport
    if (!vv)
        return null
    return {'left': vv.offsetLeft, 'top': vv.offsetTop,
            'width': vv.width, 'height': vv.height}
}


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
    // координаты указателя (pageX/pageY) отсчитываются от layout viewport
    pswp.setScrollOffset(window.pageXOffset + rect.left,
                         window.pageYOffset + rect.top)
}


// gallery — элемент с ссылками a.photo_link, onRegister(lightbox, pswp) —
// необязательный обработчик uiRegister (кнопки и т.п.)
export function lightboxOpen(gallery, onRegister=null) {
    if (!gallery)
        return null
    const lightbox = new PhotoSwipeLightbox({
        gallery: gallery,
        children: 'a.photo_link',
        pswpModule: PhotoSwipe,
        // Палец по фону (там, где нет фотографии) закрывает просмотрщик.
        // По умолчанию на мобильном тап по фону только переключал
        // панели управления. Тап по самой фотографии по-прежнему
        // показывает/скрывает панели.
        tapAction: function (point, originalEvent) {
            const pswp = this
            const target = originalEvent ? originalEvent.target : null
            const isImage = target && target.classList &&
                            target.classList.contains('pswp__img')
            if (isImage) {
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

    // Описание и имя фотографии берутся из data-атрибутов ссылки
    lightbox.addFilter('domItemData', (itemData, element, linkEl) => {
        if (linkEl && linkEl.dataset) {
            itemData.caption = linkEl.dataset.pswpCaption || ''
            itemData.pswpTags = linkEl.dataset.pswpTags || ''
            itemData.photoName = linkEl.dataset.photoName || ''
        }
        return itemData
    })

    lightbox.on('uiRegister', () => {
        const pswp = lightbox.pswp
        if (!pswp)
            return
        pswp.on('viewportSize', () => applyViewport(pswp))
        const onViewportChange = () => {
            if (!pswp.isOpen)
                return
            // размеры пересчитываются в updateSize, после него — позиция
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
        pswp.on('close', () => {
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


// Подпись под фотографией (описание из album.json)
export function registerCaption(lightbox, pswp) {
    pswp.ui.registerElement({
        name: 'caption',
        order: 9,
        isButton: false,
        appendTo: 'root',
        html: '',
        onInit: (el, pswp) => {
            el.className = el.className + ' pswp__caption album_photo_caption'
            const update = () => {
                const data = pswp.currSlide ? pswp.currSlide.data : null
                const caption = data && data.caption ? data.caption : ''
                const tags = data && data.pswpTags ? data.pswpTags : ''
                let html = ''
                if (caption)
                    html += escapeHtml(caption).split('\n').join('<br>')
                if (tags) {
                    if (html)
                        html += '<br>'
                    html += '<span class="pswp__tags">' +
                            escapeHtml(tags) + '</span>'
                }
                el.innerHTML = html
                el.style.display = (caption || tags) ? 'block' : 'none'
            }
            pswp.on('change', update)
            update()
        }
    })
}


const ICON_STYLE = 'width: 24px; height: 24px; display: block;'

const DOWNLOAD_ICON =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"' +
    ' fill="none" stroke="currentColor" stroke-width="2"' +
    ' stroke-linecap="round" stroke-linejoin="round" style="' +
    ICON_STYLE + '">' +
    '<path d="M12 3v12"/><path d="M7 11l5 5 5-5"/>' +
    '<path d="M4 20h16"/></svg>'

const SHARE_ICON =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"' +
    ' fill="none" stroke="currentColor" stroke-width="2"' +
    ' stroke-linecap="round" stroke-linejoin="round" style="' +
    ICON_STYLE + '">' +
    '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/>' +
    '<circle cx="18" cy="19" r="3"/>' +
    '<path d="M8.6 13.5l6.8 4"/><path d="M15.4 6.5l-6.8 4"/></svg>'


// Кнопка «Скачать» (иконка) в панели просмотрщика
export function registerDownloadButton(lightbox, pswp) {
    pswp.ui.registerElement({
        name: 'download-button',
        order: 8,
        isButton: true,
        tagName: 'a',
        html: DOWNLOAD_ICON,
        onInit: (el, pswp) => {
            el.style.color = '#fff'
            el.style.padding = '8px'
            el.title = 'Скачать'
            el.setAttribute('aria-label', 'Скачать')
            pswp.on('change', () => {
                el.href = pswp.currSlide.data.src
                el.target = '_blank'
            })
        }
    })
}


// Кнопка «Поделиться»: передаёт саму фотографию (файл), а не ссылку.
// На Android, если сайт открыт по HTTPS, открывается системное меню
// «Поделиться» (Telegram, мессенджеры и т.п.) с вложенным изображением;
// иначе изображение копируется в буфер обмена (если браузер умеет),
// иначе просто скачивается файл.
export function registerShareButton(lightbox, pswp) {
    pswp.ui.registerElement({
        name: 'share-button',
        order: 7,
        isButton: true,
        tagName: 'a',
        html: SHARE_ICON,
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


// Вся интерактивная часть просмотрщика: подпись, «Поделиться», «Скачать»
export function registerViewerUi(lightbox, pswp) {
    registerCaption(lightbox, pswp)
    registerShareButton(lightbox, pswp)
    registerDownloadButton(lightbox, pswp)
}


function escapeHtml(text) {
    if (text === null || text === undefined)
        return ''
    return String(text)
        .split('&').join('&amp;')
        .split('<').join('&lt;')
        .split('>').join('&gt;')
        .split('"').join('&quot;')
        .split("'").join('&#39;')
}


function notify(text) {
    let box = document.getElementById('photo_notify')
    if (!box) {
        box = document.createElement('div')
        box.id = 'photo_notify'
        box.style.cssText = 'position: fixed; left: 50%; bottom: 24px;' +
            ' transform: translateX(-50%); z-index: 100000;' +
            ' background: rgba(0,0,0,0.85); color: #fff; padding: 10px 16px;' +
            ' border-radius: 10px; font-size: 14px; max-width: 90%;' +
            ' text-align: center; pointer-events: none;'
        document.body.appendChild(box)
    }
    box.innerHTML = escapeHtml(text)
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


function downloadBlob(blob, name) {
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
    const url = data.src
    const name = data.photoName || 'photo.jpg'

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

    // 1. Системное меню «Поделиться» (Android: Telegram, мессенджеры...)
    if (navigator.canShare && navigator.canShare({files: [file]})) {
        try {
            await navigator.share({files: [file], title: name})
            return
        } catch (err) {
            if (err && err.name === 'AbortError')
                return
        }
    }

    // 2. Буфер обмена: копируем саму картинку (нужен HTTPS/localhost)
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
            // идём к запасному варианту
        }
    }

    // 3. Запасной вариант: скачать файл (на Android — в «Загрузки»,
    // оттуда можно поделиться через любое приложение)
    downloadBlob(blob, name)
    notify('Файл сохранён в «Загрузки» — поделиться можно из галереи')
}
