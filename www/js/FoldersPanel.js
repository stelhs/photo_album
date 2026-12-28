import { visualRect } from './InfoPanel.js'

// 11.10: the panel "Где ещё лежит это фото" of the photo viewer: every
// folder that holds the same photo. The path of a folder is a chain of
// links (breadcrumbs), a click on any level opens that folder in a new
// tab; the panel is a column on the right of the visible area (a sheet
// from below on a phone), like the "Сведения" panel.
// Markup - w_folders_panel.html, the links are the blocks of
// w_breadcrumbs.html.

const state = {
    hash: '',
    token: 0,
    onViewport: null
}


export function foldersPanelOpen() {
    return !!$$('folders_panel')
}


export function foldersPanelHash() {
    return foldersPanelOpen() ? state.hash : ''
}


function onKeyDown(e) {
    if (e.key != 'Escape')
        return
    e.preventDefault()
    e.stopPropagation()
    closeFoldersPanel()
}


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
    if (!state.onViewport) {
        state.onViewport = () => {
            const panel = $$('folders_panel')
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


export function closeFoldersPanel() {
    const el = $$('folders_panel')
    if (el && el.parentNode)
        el.parentNode.removeChild(el)
    document.removeEventListener('keydown', onKeyDown, true)
    unwatchPanel()
    state.hash = ''
    state.token += 1
}


// The tree of the path of one folder: every level is a link that opens
// that folder in a new tab
function crumbsHtml(provider, row) {
    const crumbs = row['breadcrumbs'] || []
    if (!crumbs.length) {
        const path = row['path'] || ''
        return provider.tplRender('w_breadcrumbs.html', 'crumb_link_blank',
                                  {'link': escapeHtml(
                                       mklink('folder', {'path': path})),
                                   'title': escapeHtml(row['name'] || path)})
    }
    let html = ''
    for (let crumb of crumbs) {
        const name = String((crumb && crumb['name']) || '').trim()
        if (!name)
            continue
        const link = mklink('folder', {'path': crumb['path'] || ''})
        if (html)
            html += provider.tplRender('w_breadcrumbs.html', 'crumb_sep')
        html += provider.tplRender('w_breadcrumbs.html',
                                   'crumb_link_blank',
                                   {'link': escapeHtml(link),
                                    'title': escapeHtml(name)})
    }
    return html
}


function panelHtml(provider, title, rows, emptyText) {
    const tpl = provider.tplOpen('w_folders_panel.html')
    tpl.assign(null)
    tpl.assign('panel', {
        'title': escapeHtml(title),
        'count_text': escapeHtml(rows.length ?
            sprintf('Фотография есть в папках: %d', rows.length) : '')})
    if (!rows.length) {
        tpl.assign('empty', {'empty_text': escapeHtml(emptyText)})
        return tpl.result()
    }
    for (let row of rows)
        tpl.assign('row', {'breadcrumbs_html': crumbsHtml(provider, row)})
    return tpl.result()
}


function showPanel(provider, el, title, rows, emptyText) {
    const holder = document.createElement('div')
    holder.innerHTML = panelHtml(provider, title, rows, emptyText)
    const fresh = holder.firstElementChild
    if (el && el.parentNode)
        el.parentNode.removeChild(el)
    if (!fresh)
        return
    document.body.appendChild(fresh)
    const close = fresh.querySelector('#folders_panel_close')
    if (close)
        close.addEventListener('click', (e) => {
            e.preventDefault()
            e.stopPropagation()
            closeFoldersPanel()
        })
    fresh.addEventListener('click', (e) => e.stopPropagation())
    watchPanel(fresh)
}


export async function openFoldersPanel(provider, hash) {
    if (!hash)
        return
    state.token += 1
    const token = state.token
    state.hash = hash
    showPanel(provider, $$('folders_panel'), 'Где ещё лежит это фото',
              [], 'Загрузка...')
    document.addEventListener('keydown', onKeyDown, true)
    let rows = null
    try {
        const resp = await fetch('/api/photo/' + encodeURIComponent(hash) +
                                 '/folders',
                                 {credentials: 'same-origin'})
        if (!resp.ok)
            throw new Error('HTTP ' + resp.status)
        const data = await resp.json()
        rows = data['folders'] || []
    } catch (err) {
        if (token == state.token)
            showPanel(provider, $$('folders_panel'),
                      'Где ещё лежит это фото', [],
                      'Не удалось получить список папок')
        return
    }
    if (token != state.token)
        return
    showPanel(provider, $$('folders_panel'), 'Где ещё лежит это фото',
              rows, 'Ни в одной папке не упоминается (сирота)')
}


// The button of the viewer: the same photo closes the panel, another
// photo opens it again
export function toggleFoldersPanel(provider, hash) {
    if (!hash)
        return
    if (foldersPanelOpen() && state.hash == hash) {
        closeFoldersPanel()
        return
    }
    openFoldersPanel(provider, hash)
}


// The viewer went to another slide: the open panel follows it
export function syncFoldersPanel(provider, hash) {
    if (!foldersPanelOpen())
        return
    if (!hash) {
        closeFoldersPanel()
        return
    }
    if (state.hash == hash)
        return
    openFoldersPanel(provider, hash)
}
