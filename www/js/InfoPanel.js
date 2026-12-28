import { layerClose, layerPush } from './NavLayers.js'
// The "Info" panel of the photo and video viewers (11.5): the exif
// of a photo or the metadata of a video. On a desktop it is a column on
// the right, on a phone - a sheet from below (styles in ui.css:
// .info_panel). Markup - w_info_panel.html and w_info_row.html.

const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
                'июля', 'августа', 'сентября', 'октября', 'ноября',
                'декабря']

const ORIENTATION = {1: 'альбомная', 2: 'альбомная с отражением',
                     3: 'альбомная, повёрнута на 180°',
                     4: 'портретная с отражением', 5: 'повёрнута на 90°',
                     6: 'портретная', 7: 'повёрнута на 270°',
                     8: 'портретная, повёрнута на 270°'}

const CODECS = {'h264': 'H.264', 'hevc': 'H.265', 'mpeg4': 'MPEG-4',
                'vp8': 'VP8', 'vp9': 'VP9', 'av1': 'AV1', 'mjpeg': 'MJPEG',
                'msmpeg4v3': 'MPEG-4 v3', 'aac': 'AAC', 'mp3': 'MP3',
                'ac3': 'AC-3', 'eac3': 'E-AC-3', 'opus': 'Opus',
                'vorbis': 'Vorbis', 'pcm': 'PCM', 'alac': 'ALAC',
                'flac': 'FLAC'}

const state = {'hash': '', 'kind': 'photo', 'token': 0, 'groups': []}


// The visible part of the page: on Android Chrome with "Desktop site"
// the layout viewport is much wider than the screen and the page is
// zoomed, so fixed elements must be fitted to the visual viewport
export function visualRect() {
    const vv = window.visualViewport
    if (!vv)
        return null
    return {'left': vv.offsetLeft, 'top': vv.offsetTop,
            'width': vv.width, 'height': vv.height}
}


// "2017-10-23T20:16:54" -> "23 октября 2017, 20:16:54"
export function fmtLongDate(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(
        String(iso || ''))
    if (!m)
        return ''
    const month = MONTHS[Number(m[2]) - 1] || m[2]
    let text = Number(m[3]) + ' ' + month + ' ' + m[1] + ', ' +
               m[4] + ':' + m[5]
    if (m[6])
        text += ':' + m[6]
    return text
}


// "2017-10-23T20:16:54" -> "23.10.2017"
export function fmtShortDate(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''))
    if (!m)
        return ''
    return m[3] + '.' + m[2] + '.' + m[1]
}


// The short line under a photo or a video (10.5):
// "23.10.2017 · OLYMPUS XZ-1" or "20.12.2015 · iPhone 8"
export function captionMetaText(dateIso, make, model) {
    const parts = []
    const date = fmtShortDate(dateIso)
    if (date)
        parts.push(date)
    const camera = String(model || make || '').trim()
    if (camera)
        parts.push(camera)
    return parts.join(' · ')
}


function pad2(n) {
    return n < 10 ? '0' + n : '' + n
}


function fmtDuration(seconds) {
    const total = Math.round(Number(seconds) || 0)
    if (total <= 0)
        return ''
    const h = Math.floor(total / 3600)
    const m = Math.floor((total % 3600) / 60)
    const s = total % 60
    if (h > 0)
        return h + ':' + pad2(m) + ':' + pad2(s)
    return m + ':' + pad2(s)
}


function fmtBitrate(kbps) {
    const value = Number(kbps)
    if (!value)
        return ''
    if (value >= 1000)
        return (value / 1000).toFixed(1) + ' Мбит/с'
    return Math.round(value) + ' кбит/с'
}


function fmtCodec(codec) {
    const key = String(codec || '').toLowerCase()
    return CODECS[key] || String(codec || '')
}


function fmtChannels(count) {
    const value = Number(count)
    if (value == 1)
        return 'моно'
    if (value == 2)
        return 'стерео'
    if (value > 2)
        return value + ' канала'
    return ''
}


function cameraText(info) {
    const make = String(info['cameraMake'] || '').trim()
    const model = String(info['cameraModel'] || '').trim()
    if (make && model) {
        if (model.indexOf(make) == 0)
            return model
        return make + ' ' + model
    }
    return model || make
}


function mapUrl(gps) {
    const lat = Number(gps && gps['lat'])
    const lon = Number(gps && gps['lon'])
    if (!lat && !lon)
        return ''
    return 'https://yandex.ru/maps/?pt=' + lon + ',' + lat + '&z=16&l=map'
}


function gpsText(gps) {
    const lat = Number(gps && gps['lat'])
    const lon = Number(gps && gps['lon'])
    if (!lat && !lon)
        return ''
    let text = lat + ', ' + lon
    if (gps['alt'])
        text += ' · ' + gps['alt'] + ' м'
    return text
}


function fileText(info) {
    const parts = [info['origName'] || info['name'] || '']
    const size = formatSize(info['size'] || 0)
    if (size)
        parts.push(size)
    if (info['width'] && info['height'])
        parts.push(info['width'] + '×' + info['height'])
    return parts.filter((item) => item).join(', ')
}


function photoGroups(info) {
    const exif = info['exif'] || {}
    const groups = []
    const shot = []
    if (exif['dateTaken'])
        shot.push({'label': 'Дата съёмки',
                   'value': fmtLongDate(exif['dateTaken'])})
    const camera = cameraText(exif)
    if (camera)
        shot.push({'label': 'Камера', 'value': camera})
    if (exif['lens'])
        shot.push({'label': 'Объектив', 'value': exif['lens']})
    groups.push({'title': 'Снимок', 'rows': shot})
    const params = []
    if (exif['exposure'])
        params.push({'label': 'Выдержка',
                     'value': exif['exposure'] + ' с'})
    if (exif['fnumber'])
        params.push({'label': 'Диафрагма',
                     'value': 'f/' + Number(exif['fnumber'])})
    if (exif['iso'])
        params.push({'label': 'ISO', 'value': String(exif['iso'])})
    if (exif['focalLength']) {
        let value = Number(exif['focalLength']) + ' мм'
        if (exif['focalLength35'])
            value += ' (' + exif['focalLength35'] +
                     ' мм в 35-мм эквиваленте)'
        params.push({'label': 'Фокусное', 'value': value})
    }
    if (exif['exposureBias'])
        params.push({'label': 'Экспокоррекция',
                     'value': (exif['exposureBias'] > 0 ? '+' : '') +
                              Number(exif['exposureBias']) + ' EV'})
    if (exif['flash'] !== undefined && exif['flash'] !== null)
        params.push({'label': 'Вспышка',
                     'value': (Number(exif['flash']) & 1) ?
                              'сработала' : 'не сработала'})
    if (exif['whiteBalance'] === 0)
        params.push({'label': 'Баланс белого', 'value': 'авто'})
    else if (exif['whiteBalance'] === 1)
        params.push({'label': 'Баланс белого', 'value': 'вручную'})
    if (exif['orientation'] && ORIENTATION[exif['orientation']])
        params.push({'label': 'Ориентация',
                     'value': ORIENTATION[exif['orientation']]})
    groups.push({'title': 'Параметры съёмки', 'rows': params})
    groups.push({'title': 'Прочее', 'rows': photoOther(info, exif)})
    return groups
}


// The "Прочее" rows of a photo
function photoOther(info, exif) {
    const rows = []
    if (exif['software'])
        rows.push({'label': 'ПО', 'value': String(exif['software'])})
    if (exif['artist'])
        rows.push({'label': 'Автор', 'value': String(exif['artist'])})
    if (exif['copyright'])
        rows.push({'label': 'Авторское право',
                   'value': String(exif['copyright'])})
    const gps = gpsText(exif['gps'])
    if (gps) {
        rows.push({'label': 'Координаты', 'value': gps,
                   'href': mapUrl(exif['gps'])})
    }
    return rows.concat(fileOtherRows(info))
}


// The "Прочее" rows of a video
function videoOther(info, video) {
    const rows = []
    const fields = [['title', 'Название'], ['comment', 'Комментарий'],
                    ['artist', 'Автор'], ['encoder', 'Кодировщик'],
                    ['software', 'ПО']]
    for (let i = 0; i < fields.length; i++) {
        const value = video[fields[i][0]]
        if (value)
            rows.push({'label': fields[i][1], 'value': String(value)})
    }
    return rows.concat(fileOtherRows(info))
}


// The file itself, its folders and the time it was added
function fileOtherRows(info) {
    const rows = []
    const file = fileText(info)
    if (file)
        rows.push({'label': 'Файл', 'value': file})
    const folders = info['folders'] || []
    if (folders.length)
        rows.push({'label': 'Папка', 'value': folders.join(', ')})
    if (info['added'])
        rows.push({'label': 'Добавлено', 'value': fmtDate(info['added'])})
    return rows
}


function videoGroups(info) {
    const video = info['video'] || {}
    const groups = []
    const file = []
    if (info['origName'] || info['name'])
        file.push({'label': 'Имя',
                   'value': String(info['origName'] || info['name'])})
    if (info['size'])
        file.push({'label': 'Размер', 'value': formatSize(info['size'])})
    if (video['container'])
        file.push({'label': 'Формат',
                   'value': String(video['container']).toUpperCase()})
    if (video['duration'])
        file.push({'label': 'Длительность',
                   'value': fmtDuration(video['duration']) + ' (' +
                            Number(video['duration']) + ' с)'})
    if (video['width'] && video['height'])
        file.push({'label': 'Разрешение',
                   'value': video['width'] + '×' + video['height']})
    if (video['fps'])
        file.push({'label': 'Частота кадров',
                   'value': Number(video['fps']) + ' к/с'})
    if (video['bitrate'])
        file.push({'label': 'Битрейт',
                   'value': fmtBitrate(video['bitrate'])})
    if (video['codec']) {
        const details = []
        if (video['profile'])
            details.push(video['profile'])
        if (video['pixFmt'])
            details.push(video['pixFmt'])
        let value = fmtCodec(video['codec'])
        if (details.length)
            value += ' (' + details.join(', ') + ')'
        if (video['rotation'] !== undefined && video['rotation'] !== null)
            value += ', поворот ' + Number(video['rotation']) + '°'
        file.push({'label': 'Видео', 'value': value})
    }
    const audio = video['audio'] || {}
    if (video['hasAudio'] === false)
        file.push({'label': 'Звук', 'value': 'без звуковой дорожки'})
    else if (video['hasAudio']) {
        const parts = []
        if (audio['codec'])
            parts.push(fmtCodec(audio['codec']))
        const channels = fmtChannels(audio['channels'])
        if (channels)
            parts.push(channels)
        if (audio['sampleRate'])
            parts.push((Number(audio['sampleRate']) / 1000) + ' кГц')
        if (audio['bitrate'])
            parts.push(fmtBitrate(audio['bitrate']))
        file.push({'label': 'Звук', 'value': parts.join(', ')})
    }
    groups.push({'title': 'Файл', 'rows': file})
    const shot = []
    if (video['dateRecorded'])
        shot.push({'label': 'Дата съёмки',
                   'value': fmtLongDate(video['dateRecorded'])})
    const camera = cameraText(video)
    if (camera)
        shot.push({'label': 'Камера', 'value': camera})
    if (video['software'])
        shot.push({'label': 'ПО', 'value': String(video['software'])})
    const gps = gpsText(video['gps'])
    if (gps) {
        shot.push({'label': 'Координаты', 'value': gps,
                   'href': mapUrl(video['gps'])})
    }
    groups.push({'title': 'Съёмка', 'rows': shot})
    groups.push({'title': 'Прочее', 'rows': videoOther(info, video)})
    return groups
}


function rowsHtml(provider, rows) {
    let html = ''
    for (let i = 0; i < rows.length; i++) {
        const row = rows[i]
        if (!row['value'])
            continue
        const tpl = provider.tplOpen('w_info_row.html')
        tpl.assign(null)
        if (row['href']) {
            tpl.assign('row_link', {'label': escapeHtml(row['label']),
                                    'value': escapeHtml(row['value']),
                                    'href': escapeHtml(row['href'])})
        } else {
            tpl.assign('row', {'label': escapeHtml(row['label']),
                               'value': escapeHtml(row['value'])})
        }
        html += tpl.result()
    }
    return html
}


function panelHtml(provider, title, groups, emptyText) {
    const tpl = provider.tplOpen('w_info_panel.html')
    tpl.assign(null)
    tpl.assign('panel', {'title': escapeHtml(title)})
    let count = 0
    for (let i = 0; i < groups.length; i++) {
        const group = groups[i]
        const rows = rowsHtml(provider, group['rows'] || [])
        if (!rows)
            continue
        count += 1
        tpl.assign('group', {'group': escapeHtml(group['title']),
                             'rows': rows})
    }
    if (!count) {
        tpl.assign('empty', {'empty_text': escapeHtml(emptyText)})
        return {'html': tpl.result(), 'count': 0}
    }
    tpl.assign('copy', {'copy_label': 'Скопировать всё'})
    return {'html': tpl.result(), 'count': count}
}


function plainText(groups) {
    const lines = []
    for (let i = 0; i < groups.length; i++) {
        const group = groups[i]
        lines.push(group['title'])
        const rows = group['rows'] || []
        for (let j = 0; j < rows.length; j++) {
            if (!rows[j]['value'])
                continue
            lines.push(rows[j]['label'] + ': ' + rows[j]['value'])
        }
    }
    return lines.join('\n')
}


async function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
        try {
            await navigator.clipboard.writeText(text)
            return true
        } catch (err) {
            // the next variant
        }
    }
    const area = document.createElement('textarea')
    area.value = text
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    let done = false
    try {
        done = document.execCommand('copy')
    } catch (err) {
        done = false
    }
    document.body.removeChild(area)
    return done
}


function onKeyDown(e) {
    if (e.key != 'Escape')
        return
    e.preventDefault()
    e.stopPropagation()
    closeInfoPanel()
}


// The panel: a column on the right of the visible area, a sheet from
// below when the visible area is narrow (a phone, 11.5)
function fitPanel(el) {
    const rect = visualRect() ||
        {'left': 0, 'top': 0, 'width': window.innerWidth,
         'height': window.innerHeight}
    const sheet = rect.width <= 600
    if (el.classList)
        el.classList.toggle('info_panel_sheet', sheet)
    if (sheet) {
        const height = Math.round(rect.height * 0.7)
        el.style.left = rect.left + 'px'
        el.style.top = (rect.top + rect.height - height) + 'px'
        el.style.width = rect.width + 'px'
        el.style.height = height + 'px'
    } else {
        const width = Math.min(360, rect.width)
        el.style.left = (rect.left + rect.width - width) + 'px'
        el.style.top = rect.top + 'px'
        el.style.width = width + 'px'
        el.style.height = rect.height + 'px'
    }
}


function watchPanel(el) {
    if (state.onViewport === undefined)
        state.onViewport = null
    if (!state.onViewport) {
        state.onViewport = () => {
            const panel = $$('info_panel')
            if (panel)
                fitPanel(panel)
        }
        const vv = window.visualViewport
        if (vv) {
            vv.addEventListener('resize', state.onViewport)
            vv.addEventListener('scroll', state.onViewport)
        }
        window.addEventListener('resize', state.onViewport)
        window.addEventListener('scroll', state.onViewport)
    }
    fitPanel(el)
}


function unwatchPanel() {
    if (!state.onViewport)
        return
    const vv = window.visualViewport
    if (vv) {
        vv.removeEventListener('resize', state.onViewport)
        vv.removeEventListener('scroll', state.onViewport)
    }
    window.removeEventListener('resize', state.onViewport)
    window.removeEventListener('scroll', state.onViewport)
    state.onViewport = null
}


function bindPanel(provider, el) {
    watchPanel(el)
    const close = el.querySelector('#info_panel_close')
    if (close)
        close.addEventListener('click', (e) => {
            e.preventDefault()
            e.stopPropagation()
            closeInfoPanel()
        })
    el.addEventListener('click', (e) => e.stopPropagation())
    const copy = el.querySelector('#info_panel_copy')
    if (copy)
        copy.addEventListener('click', async (e) => {
            e.preventDefault()
            e.stopPropagation()
            const ok = await copyText(plainText(state.groups))
            copy.textContent = ok ? 'Скопировано' : 'Не удалось скопировать'
            setTimeout(() => { copy.textContent = 'Скопировать всё' }, 2000)
        })
}


export function infoPanelOpen() {
    return !!$$('info_panel')
}


export function infoPanelHash() {
    return infoPanelOpen() ? state.hash : ''
}


export function closeInfoPanel(fromHistory=false) {
    const wasOpen = !!$$('info_panel')
    const el = $$('info_panel')
    if (el && el.parentNode)
        el.parentNode.removeChild(el)
    document.removeEventListener('keydown', onKeyDown, true)
    unwatchPanel()
    state.hash = ''
    state.kind = ''
    state.token += 1
    // 24.9: Back closes the panel
    if (wasOpen && !fromHistory)
        layerClose('infoPanel')
}


// Open the panel for a media file: the exif of a photo or the metadata
// of a video. provider - the template supplier (ui or a page module).
export async function openInfoPanel(provider, hash, kind='photo') {
    if (!hash)
        return
    state.token += 1
    const token = state.token
    state.hash = hash
    state.kind = kind
    let el = $$('info_panel')
    if (!el) {
        const html = panelHtml(provider, 'Сведения', [], 'Загрузка...')
        const holder = document.createElement('div')
        holder.innerHTML = html['html']
        el = holder.firstElementChild
        if (!el)
            return
        document.body.appendChild(el)
        bindPanel(provider, el)
        document.addEventListener('keydown', onKeyDown, true)
        layerPush('infoPanel', () => closeInfoPanel(true))
    }
    let info = null
    try {
        const resp = await fetch('/api/media/' + encodeURIComponent(hash) +
                                 '/info', {credentials: 'same-origin'})
        if (!resp.ok)
            throw new Error('HTTP ' + resp.status)
        info = await resp.json()
    } catch (err) {
        if (token == state.token)
            setPanelHtml(provider, el, 'Сведения',
                         [], 'Не удалось получить сведения о файле')
        return
    }
    if (token != state.token)
        return
    const groups = (info['kind'] == 'video') ? videoGroups(info)
                                             : photoGroups(info)
    state.groups = groups
    const title = info['origName'] || info['name'] || 'Сведения'
    setPanelHtml(provider, el, title, groups,
                 'У этого файла нет подробных данных')
}


function setPanelHtml(provider, el, title, groups, emptyText) {
    const html = panelHtml(provider, title, groups, emptyText)
    if (el && el.parentNode)
        el.parentNode.removeChild(el)
    const holder = document.createElement('div')
    holder.innerHTML = html['html']
    const fresh = holder.firstElementChild
    if (!fresh)
        return
    document.body.appendChild(fresh)
    bindPanel(provider, fresh)
}


// The button handler of both viewers: the same file closes the panel,
// another file opens it again
export function toggleInfoPanel(provider, hash, kind='photo') {
    if (!hash)
        return
    if (infoPanelOpen() && state.hash == hash) {
        closeInfoPanel()
        return
    }
    openInfoPanel(provider, hash, kind)
}


// Refresh the open panel after the viewer moved to another file
export function syncInfoPanel(provider, hash, kind='photo') {
    if (!infoPanelOpen())
        return
    if (!hash) {
        closeInfoPanel()
        return
    }
    if (state.hash == hash)
        return
    openInfoPanel(provider, hash, kind)
}
