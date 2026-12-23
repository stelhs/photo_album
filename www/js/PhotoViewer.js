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
// provider — ui или страница Share: поставщик шаблонов (tplOpen)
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
        // Если размеров снимка нет (data-pswp-width/height пустые),
        // берём пропорции миниатюры: иначе PhotoSwipe растянет
        // фотографию на квадрат 1200x1200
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


// Подпись «Имя — описание» (14.3): имя — название фото, описание — из
// метаданных; теги в подпись не входят.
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


// Осмысленное имя файла: «Имя — описание» с исходным расширением,
// обрезанное до 120 символов.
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


// Подпись под фотографией (описание из album.json)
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
                const data = pswp.currSlide ? pswp.currSlide.data : null
                const caption = data ? slideCaption(data) : ''
                const tags = data && data.pswpTags ? data.pswpTags : ''
                const tpl = provider.tplOpen('photo_viewer.html')
                tpl.assign(null)
                if (caption || tags) {
                    tpl.assign('caption')
                    if (caption) {
                        tpl.assign('caption_text', {
                            'caption': escapeHtml(caption)})
                    }
                    if (tags) {
                        tpl.assign('caption_tags', {
                            'tags': escapeHtml(tags)})
                    }
                }
                el.innerHTML = tpl.result()
                el.style.display = (caption || tags) ? 'block' : 'none'
            }
            pswp.on('change', update)
            update()
        }
    })
}


// Кнопка «Скачать» (иконка) в панели просмотрщика
export function registerDownloadButton(lightbox, pswp, provider) {
    pswp.ui.registerElement({
        name: 'download-button',
        order: 8,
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
                el.href = data.src
                el.download = slideFileName(data)
            })
        }
    })
}


// Кнопка «Поделиться»: передаёт саму фотографию (файл), а не ссылку.
// На Android, если сайт открыт по HTTPS, открывается системное меню
// «Поделиться» (Telegram, мессенджеры и т.п.) с вложенным изображением;
// иначе изображение копируется в буфер обмена (если браузер умеет),
// иначе просто скачивается файл.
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


// Вся интерактивная часть просмотрщика: подпись, «Поделиться», «Скачать»
export function registerViewerUi(lightbox, pswp, provider) {
    registerCaption(lightbox, pswp, provider)
    registerShareButton(lightbox, pswp, provider)
    registerDownloadButton(lightbox, pswp, provider)
}


// Всплывающее уведомление просмотрщика (стили в ui.css: .photo_notify)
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
    const url = data.src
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

    // 1. Системное меню «Поделиться» (Android: Telegram, мессенджеры...)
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
