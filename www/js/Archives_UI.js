import { Ui } from './Ui.js'

// Archive build progress in the folder toolbar (14.2.3, 19.17) and on
// the public page (20.5). The same block is used by ModAlbumTree,
// ModFolder and Share.
// Markup - w_archive_progress.html.
//
// assignArchiveButtons() sets the archive blocks in the toolbar
// (14.2.4): "Pack" while there is no archive, a ready archive frame
// (name, size, "X") once it is built. Nothing is downloaded
// automatically.

export class ArchiveBox {
    // options: {provider, mode: 'user'|'share', shareToken}
    constructor(el, options={}) {
        this.el = el
        this.provider = options['provider'] || window.ui
        this.mode = options['mode'] || 'user'
        this.shareToken = options['shareToken'] || ''
        this.onFinish = options['onFinish'] || null
        this.timer = null
        this.id = null
        this.name = ''
        this.kind = ''
    }

    stop() {
        if (this.timer) {
            clearInterval(this.timer)
            this.timer = null
        }
    }

    hide() {
        this.stop()
        if (this.el) {
            this.el.innerHTML = ''
            this.el.style.display = 'none'
        }
    }

    show(name, percent, status, error, options={}) {
        if (!this.el)
            return
        const tpl = this.provider.tplOpen('w_archive_progress.html')
        tpl.assign(null, {
            'name': escapeHtml(name || ''),
            'percent': Math.max(0, Math.min(100, Math.round(percent || 0))),
            'status': escapeHtml(status || ''),
            'error': escapeHtml(error || ''),
            'error_class': error ? 'error_msg visible' : 'error_msg',
            'ready_url': escapeHtml(options['ready_url'] || '')})
        if (options['cancel'])
            tpl.assign('cancel_btn')
        if (options['ready_url'])
            tpl.assign('ready_btn')
        this.el.innerHTML = tpl.result()
        this.el.style.display = 'block'
        const cancelBtn = this.el.querySelector('#archive_cancel_btn')
        if (cancelBtn)
            cancelBtn.addEventListener('click', () => this.cancel())
        const deleteBtn = this.el.querySelector('#archive_delete_btn')
        if (deleteBtn)
            deleteBtn.addEventListener('click', () => this.remove())
    }

    // Attach to an archive that is being built (for example after a re-render)
    attach(id, name='', kind='') {
        if (!this.el || !id)
            return
        this.id = id
        this.name = name || ''
        this.kind = kind || ''
        this.show(this.name, 0, 'сборка...', '', {'cancel': true})
        this.poll()
    }

    // kind: 'photos'|'videos', path - folder, subfolders - checkbox
    async start(kind, path, subfolders=true) {
        this.stop()
        const label = (kind == 'videos' ? 'видео' : 'фото')
        this.kind = kind
        this.id = null
        this.show('Сборка архива (' + label + ')', 0, 'подготовка...', '')
        let resp
        try {
            if (this.mode == 'share') {
                resp = await this.provider.postJson(
                    '/api/share/' + encodeURIComponent(this.shareToken) +
                    '/archive', {'kind': kind, 'path': path || '',
                                 'subfolders': !!subfolders})
            } else {
                resp = await this.provider.requestPost('/api/archive', {
                    'kind': kind, 'path': path || '',
                    'subfolders': !!subfolders})
            }
        } catch (err) {
            if (err instanceof Ui.AuthError ||
                    (err && err.errCode == 'authErr'))
                throw err
            this.show('Архив', 0, '', err.message || String(err))
            return
        }
        const archive = resp['archive'] || {}
        this.id = resp['id'] || archive['id'] || null
        this.name = resp['name'] || archive['name'] || ''
        if (!this.id) {
            this.show(this.name, 0, '', 'не удалось создать архив')
            return
        }
        if (resp['state'] == 'ready') {
            this.ready(archive)
            return
        }
        this.show(this.name, archive['percent'] || 0, 'сборка...', '',
                  {'cancel': true})
        this.poll()
    }

    poll() {
        this.stop()
        this.timer = setInterval(() => this.tick(), 1000)
        this.tick()
    }

    async tick() {
        if (!this.id)
            return
        try {
            let state = null
            if (this.mode == 'share') {
                const resp = await this.provider.getJson(
                    '/api/share/' + encodeURIComponent(this.shareToken) +
                    '/archive/' + encodeURIComponent(this.id))
                state = resp['archive'] || {}
            } else {
                const resp = await this.provider.requestGet('/api/archives')
                for (let row of (resp['archives'] || [])) {
                    if (row['id'] == this.id) {
                        state = row
                        break
                    }
                }
            }
            if (!state) {
                this.hide()
                return
            }
            const st = state['state'] || ''
            const percent = state['percent'] || 0
            if (st == 'ready') {
                this.ready(state)
                return
            }
            if (st == 'error') {
                this.stop()
                this.show(state['name'] || this.name, percent, '',
                          state['message'] || state['error'] ||
                          'ошибка сборки архива')
                return
            }
            if (st == 'cancelled') {
                this.hide()
                return
            }
            this.show(state['name'] || this.name, percent, 'сборка...', '',
                      {'cancel': true})
        } catch (err) {
            if (err && err.errCode == 'authErr')
                throw err
        }
    }

    // The archive is ready: on the folder/album page the block closes
    // and the page is re-rendered (the toolbar shows the archive frame);
    // on the public page the buttons appear right in the block
    ready(state) {
        this.stop()
        if (this.mode == 'share') {
            const url = state['downloadUrl'] ||
                ('/api/share/' + encodeURIComponent(this.shareToken) +
                 '/archive/' + encodeURIComponent(this.id) + '/download')
            const size = state['size'] ? formatSize(state['size']) : ''
            this.show(state['name'] || this.name || 'Архив готов', 100,
                      'архив готов' + (size ? ' (' + size + ')' : ''), '',
                      {'ready_url': url})
            return
        }
        this.hide()
        this.finish()
    }

    // Tell the owner of the block (the page) that the archive is ready,
    // cancelled or deleted
    finish() {
        if (!this.onFinish)
            return
        try {
            return this.onFinish()
        } catch (err) {}
    }

    async requestDelete() {
        if (this.mode == 'share') {
            return this.provider.checkJson(
                '/api/share/' + encodeURIComponent(this.shareToken) +
                '/archive/' + encodeURIComponent(this.id),
                {'method': 'DELETE', 'credentials': 'same-origin',
                 'headers': {'X-Requested-With': 'XMLHttpRequest'}})
        }
        return this.provider.requestDelete(
            '/api/archive/' + encodeURIComponent(this.id))
    }

    // Cancel the build ("Cancel" button in the progress block)
    async cancel() {
        this.stop()
        if (this.id) {
            try {
                await this.requestDelete()
            } catch (err) {
                if (err instanceof Ui.AuthError ||
                        (err && err.errCode == 'authErr'))
                    throw err
            }
        }
        this.id = null
        this.hide()
        await this.finish()
    }

    // Delete a ready archive ("X" next to the archive frame)
    async remove() {
        await this.cancel()
    }
}


// Archive toolbar blocks: "Pack" (when the folder has such files and
// there is no archive yet) or a ready archive frame: file name, size
// and "X". rows - GET /api/archives answer, path - page folder,
// counts - {'photos': N, 'videos': M} of this folder (0 - no button).
// Returns {'photos': row|null, 'videos': row|null}.
export function assignArchiveButtons(tpl, rows, path=null, counts=null) {
    const ready = {}
    for (let row of (rows || [])) {
        if (row['state'] != 'ready')
            continue
        if (!row['canDownload'] && !row['canDelete'])
            continue
        if (path !== null && (row['path'] || '') != path)
            continue
        const kind = row['kind'] || 'photos'
        if (!ready[kind])
            ready[kind] = row
    }
    const photo = ready['photos'] || null
    const video = ready['videos'] || null
    const photoCount = counts ? (counts['photos'] || 0) : 0
    const videoCount = counts ? (counts['videos'] || 0) : 0
    // the frame around "Pack photos/videos" and the "with subfolders"
    // checkbox: assigned first, otherwise nested blocks are lost
    const showPhoto = !!photo || !counts || photoCount > 0
    const showVideo = !!video || !counts || videoCount > 0
    if (showPhoto || showVideo)
        tpl.assign('archive_frame')
    let packs = 0
    if (photo) {
        tpl.assign('archive_photo_ready', {
            'photo_archive_url': escapeHtml(
                '/api/archive/' + photo['id'] + '/download'),
            'photo_archive_name': escapeHtml(photo['name'] || 'архив.zip'),
            'photo_archive_size': escapeHtml(formatSize(photo['size'] || 0))})
    } else if (!counts || (counts['photos'] || 0) > 0) {
        tpl.assign('archive_photo_pack')
        packs++
    }
    if (video) {
        tpl.assign('archive_video_ready', {
            'video_archive_url': escapeHtml(
                '/api/archive/' + video['id'] + '/download'),
            'video_archive_name': escapeHtml(video['name'] || 'архив.zip'),
            'video_archive_size': escapeHtml(formatSize(video['size'] || 0))})
    } else if (!counts || (counts['videos'] || 0) > 0) {
        tpl.assign('archive_video_pack')
        packs++
    }
    if (packs)
        tpl.assign('download_subfolders')
    return {'photos': photo, 'videos': video}
}


// The archive of this folder being built now (if any) - to show the
// progress after the page is re-rendered
export function buildingArchive(rows, path=null) {
    for (let row of (rows || [])) {
        if (row['state'] != 'building')
            continue
        if (!row['canCancel'] && !row['canDelete'])
            continue
        if (path !== null && (row['path'] || '') != path)
            continue
        return row
    }
    return null
}
