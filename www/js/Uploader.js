import { Ui } from './Ui.js'
import { FolderPicker, folderPathLabel,
         folderPathLabelFor } from './FolderPicker.js'

// Time left as "0:05" or "1:20"; an empty string - no estimate
function uploadClock(seconds) {
    if (!isFinite(seconds) || seconds < 0)
        return ''
    const total = Math.round(seconds)
    const min = Math.floor(total / 60)
    const sec = total % 60
    if (min >= 60) {
        const hours = Math.floor(min / 60)
        return sprintf('%d:%02d:%02d', hours, min % 60, sec)
    }
    return sprintf('%d:%02d', min, sec)
}


// Global photo and video upload (6.5): the "+Media" button in the
// top bar works from any section. The upload goes in a modal window
// over the whole site (shaded, the site cannot be used meanwhile):
// a file list with sizes, percents and a cancel cross for each file,
// a common progress bar, speed and time left, free video space.
// A cancelled or failed file gets a green "play" circle in place of
// the cross: a click sends that file again (13.4.1). A file that was
// lost by a broken connection is sent again by itself.
// The window never closes itself: there is a "Close" button at the
// bottom, and only after it the folder opens (6.5.4).
export class Uploader {
    // 13.4.1: how many times one file is sent (short outages of a
    // mobile connection are waited out: about 20 seconds in all)
    static TRIES = 5

    // 13.4.1: the pause before the next try grows (ms): 2, 4, 6, 8
    static RETRY_DELAY = 2000

    // 7.4: the pause of the typing in the field of the album name before
    // the folder is renamed (ms)
    static NAME_DELAY = 600

    constructor(ui) {
        this.ui = ui
        this.input = null
        this.panel = null
        this.uploading = false
        this.running = false
        this.cancelled = false
        this.current = null
        this.rows = []
        this.pending = []
        this.startedAt = 0
        this.quotaText = ''
        this.targetPath = null
        this.uploadedCount = 0
        // 7.4: the folder of the upload: the name typed by the user and
        // the parent path (the path where the new folder is put)
        this.albumName = ''
        this.folderPath = ''
        this.folderPathText = '/'
        this.fieldsChain = Promise.resolve()
        this.picker = null
        // 13.4.4: the upload stands still while the folder picker above
        // the window is loading (the picker gets the channel first)
        this.pauseCount = 0
    }

    // Pauses between the tries of one file
    static sleep(ms) {
        return new Promise((resolve) => setTimeout(resolve, ms))
    }

    ensureDom() {
        if (!this.input) {
            const input = document.createElement('input')
            input.type = 'file'
            input.id = 'upload_input'
            input.accept = 'image/*,video/*'
            input.multiple = true
            input.style.display = 'none'
            input.addEventListener('change', () => this.onFilesSelected())
            document.body.appendChild(input)
            this.input = input
        }
        if (!this.panel) {
            const div = document.createElement('div')
            div.id = 'upload_panel'
            div.className = 'upload_overlay'
            div.style.display = 'none'
            document.body.appendChild(div)
            this.panel = div
        }
        return this.panel
    }

    // target: {path, pathText, displayPath} of the page the upload
    // started from (Ui.uploadTarget)
    open(target={}) {
        this.ensureDom()
        if (this.uploading) {
            this.panel.style.display = 'flex'
            return
        }
        // 7.4: the folder of the upload starts in the folder the upload
        // was started from; its own name is typed in the window (13.4.3)
        this.folderPath = target['path'] || ''
        this.folderPathText = folderPathLabel(target['displayPath'],
                                              this.folderPath)
        this.pathTextSeq = (this.pathTextSeq || 0) + 1
        this.albumName = ''
        this.input.value = ''
        this.input.click()
        this.refreshFolderPathText()
    }

    // ----- window -----

    rowHtml(row, index) {
        row.actionKind = this.rowActionKind(row)
        return this.ui.tplRender('w_upload_row.html', null, {
            'index': index,
            'name': escapeHtml(row.name),
            'size': escapeHtml(formatSize(row.size)),
            'state': escapeHtml(row.stateText),
            'action': this.rowActionHtml(row, index),
            'row_class': 'upload_row_' + row.state})
    }

    // 13.4.1: the button on the right of a row: a cross cancels the file,
    // a green circle with "play" sends a cancelled or a failed file again
    rowActionKind(row) {
        if (row.state == 'cancelled' || row.state == 'error')
            return 'play'
        if (row.state == 'done')
            return ''
        return 'cancel'
    }

    rowActionHtml(row, index) {
        const kind = this.rowActionKind(row)
        if (kind == 'play') {
            return '<a class="upload_row_play" ' +
                   'title="Возобновить загрузку" ' +
                   'onclick="ui.uploader.resumeFile(' + index + ')">' +
                   '&#9654;</a>'
        }
        if (kind != 'cancel')
            return ''
        return '<a class="upload_row_del" title="Отменить этот файл" ' +
               'onclick="ui.uploader.cancelFile(' + index + ')">' +
               '&#10005;</a>'
    }

    rowsHtml() {
        const parts = []
        for (let i = 0; i < this.rows.length; i++)
            parts.push(this.rowHtml(this.rows[i], i))
        return parts.join('')
    }

    panelShow(title, options={}) {
        const el = this.ensureDom()
        const tpl = this.ui.tplOpen('w_upload_panel.html')
        tpl.assign(null, {
            'title': escapeHtml(title || 'Загрузка'),
            'total_text': escapeHtml(options['total_text'] || ''),
            'percent': 0,
            'rows_html': options['rows_html'] || '',
            'footer': escapeHtml(options['footer'] || ''),
            'error': escapeHtml(options['error'] || ''),
            'album_name': escapeHtml(this.albumName || ''),
            'folder_path': escapeHtml(this.folderPathText || '/'),
            'error_class': options['error'] ?
                'error_msg visible' : 'error_msg'})
        if (options['cancel'])
            tpl.assign('cancel_btn')
        else
            tpl.assign('close_btn')
        el.innerHTML = tpl.result()
        el.style.display = 'flex'
    }

    // ----- 7.4: the folder of the upload: the name and the path -----

    // The title of the folder under the field of the name of the album is
    // the last thing on the screen: the path label is put in place while
    // the user is choosing the files
    async refreshFolderPathText() {
        const seq = this.pathTextSeq
        const path = this.folderPath
        const text = await folderPathLabelFor(this.ui, path)
        if (seq != this.pathTextSeq || path != this.folderPath)
            return
        this.folderPathText = text
        this.panelText('upload_album_path_text', text)
    }

    // The name typed while the files are going: it becomes the name of
    // the folder (the folder of the first file is renamed when the
    // typing pauses for a moment)
    onAlbumNameInput(value) {
        this.albumName = String(value || '')
        if (this.nameTimer)
            clearTimeout(this.nameTimer)
        this.nameTimer = setTimeout(() => {
            this.nameTimer = null
            this.queueFieldChange(() => this.applyAlbumName())
        }, Uploader.NAME_DELAY)
    }

    // The path field opens the folder picker above this window
    async pickFolder() {
        if (this.picking)
            return
        if (!this.picker)
            this.picker = new FolderPicker(this.ui)
        this.picking = true
        let target = null
        // 13.4.4: the picker must draw at once even on a slow mobile
        // link: the upload stops for a moment and gets the channel back
        // after the folder list is on the screen
        this.pauseForPicker()
        try {
            target = await this.picker.open({
                'title': 'Куда положить папку',
                'selectedPath': this.folderPath,
                'rootSelectable': true,
                'overModal': true})
        } finally {
            this.picking = false
            this.resumeAfterPicker()
        }
        if (!target)
            return
        this.folderPath = target['path'] || ''
        this.pathTextSeq += 1
        this.folderPathText = folderPathLabel(target['displayPath'],
                                              this.folderPath)
        this.panelText('upload_album_path_text', this.folderPathText)
        this.queueFieldChange(() => this.applyFolderPath())
    }

    // 13.4.4: the upload is put on hold while the folder picker loads
    // its list: the file that is on its way is stopped and goes into the
    // queue again (the bytes already sent are lost, one file only), the
    // next files wait for resumeAfterPicker
    pauseForPicker() {
        this.pauseCount += 1
        const control = this.current
        if (!control || !control.abort)
            return
        const row = this.rows[control.index]
        if (row)
            row.paused = true
        try { control.abort() } catch (err) {}
    }

    resumeAfterPicker() {
        this.pauseCount = Math.max(0, this.pauseCount - 1)
        if (!this.pauseCount)
            this.runQueue()
    }

    // The changes of the two fields go one after another and never
    // while a file is on its way (uploadAttempt waits for this chain)
    queueFieldChange(fn) {
        this.fieldsChain = this.fieldsChain.then(fn).catch((err) => {
            if (err && err.errCode == 'authErr')
                return
            this.panelError(err && err.message ? err.message : String(err))
        })
    }

    // 13.4.3: the folder of the upload gets the name and the place that
    // the two fields say right now; waits for both requests and returns
    // the final path of the folder
    async applyFields() {
        if (this.nameTimer) {
            clearTimeout(this.nameTimer)
            this.nameTimer = null
        }
        this.queueFieldChange(() => this.applyAlbumName())
        this.queueFieldChange(() => this.applyFolderPath())
        try {
            await this.fieldsChain
        } catch (err) {}
        return this.targetPath
    }

    // 13.4.3: a file has just made the folder: the name and the path
    // typed earlier could not be applied (the folder did not exist yet)
    // - they are applied now, so the folder is right before "Далее"
    applyFieldsLater() {
        if (String(this.albumName || '').trim())
            this.queueFieldChange(() => this.applyAlbumName())
        this.queueFieldChange(() => this.applyFolderPath())
    }

    // The folder of the first uploaded file is renamed to the typed name
    async applyAlbumName() {
        const path = this.targetPath
        const name = String(this.albumName || '').trim()
        if (!path || !name)
            return
        this.panelError('')
        const resp = await this.ui.requestPost('/api/folder/update', {
            'path': path, 'name': name})
        if (resp && resp['path'])
            this.targetPath = resp['path']
    }

    // The folder of the first uploaded file is moved into the path
    async applyFolderPath() {
        const path = this.targetPath
        if (!path)
            return
        if ((path.split('/').slice(0, -1).join('/')) == this.folderPath)
            return
        this.panelError('')
        const resp = await this.ui.requestPost('/api/folder/update', {
            'path': path, 'parentPath': this.folderPath})
        if (resp && resp['path'])
            this.targetPath = resp['path']
    }

    panelText(id, text) {
        const el = $$(id)
        if (el)
            el.innerHTML = escapeHtml(text || '')
    }

    panelPercent(percent) {
        const el = $$('upload_progress_inner')
        if (el) {
            const value = Math.max(0, Math.min(100, percent || 0))
            el.style.width = value.toFixed(1) + '%'
        }
    }

    panelError(text) {
        const el = $$('upload_error')
        if (!el)
            return
        el.innerHTML = text ? escapeHtml(text) : ''
        el.className = text ? 'error_msg visible' : 'error_msg'
    }

    panelHide() {
        if (this.panel) {
            this.panel.style.display = 'none'
            this.panel.innerHTML = ''
        }
    }

    // State of a single list row
    rowRefresh(index) {
        const row = this.rows[index]
        if (!row)
            return
        const el = this.panel ?
            this.panel.querySelector(
                '.upload_row[data-index="' + index + '"]') : null
        if (!el)
            return
        el.className = 'upload_row upload_row_' + row.state
        const stateEl = el.querySelector('.upload_row_state')
        if (stateEl)
            stateEl.innerHTML = escapeHtml(row.stateText)
        const actionEl = el.querySelector('.upload_row_action')
        if (actionEl) {
            // the button is rebuilt only when it changes: a click on a
            // cross or on a play circle is never lost to a redraw of
            // the percents of the file
            const kind = this.rowActionKind(row)
            if (row.actionKind != kind) {
                row.actionKind = kind
                actionEl.innerHTML = this.rowActionHtml(row, index)
            }
        }
    }

    rowSet(index, state, stateText) {
        const row = this.rows[index]
        if (!row)
            return
        row.state = state
        row.stateText = stateText
        this.rowRefresh(index)
    }

    // ----- progress and summary -----

    totalBytes() {
        let total = 0
        for (let row of this.rows)
            total += row.size
        return total
    }

    loadedBytes() {
        let loaded = 0
        for (let row of this.rows) {
            if (row.state == 'done')
                loaded += row.size
            else if (row.state == 'upload')
                loaded += Math.min(row.loaded || 0, row.size)
        }
        return loaded
    }

    // 17.12: the bytes of the last file are away before the server
    // stores it, so the common bar of the upload stays below 100% while
    // at least one file is still in the queue or on the way
    stillUploading() {
        for (let row of this.rows) {
            if (row.state == 'wait' || row.state == 'upload')
                return true
        }
        return false
    }

    progressRefresh() {
        const total = this.totalBytes()
        const loaded = this.loadedBytes()
        let percent = total > 0 ? (loaded / total) * 100 : 0
        if (this.stillUploading() && percent >= 100)
            percent = 99
        this.panelPercent(percent)
        const elapsed = (Date.now() - this.startedAt) / 1000
        const speed = elapsed > 0.2 ? loaded / elapsed : 0
        let text = sprintf('Загружено %s из %s (%d%%)',
                           formatSize(loaded), formatSize(total),
                           Math.round(percent))
        if (speed > 0) {
            text += sprintf(' · %s/с', formatSize(speed))
            const left = (total - loaded) / speed
            const eta = uploadClock(left)
            if (eta && total > loaded)
                text += sprintf(' · осталось ~%s', eta)
        }
        this.panelText('upload_total', text)
    }

    footerText(done=false) {
        const parts = []
        if (this.quotaText)
            parts.push(this.quotaText)
        const stat = this.footerStats()
        if (done) {
            parts.push(sprintf('Загружено %d из %d файлов (%s)',
                               stat.uploaded, this.rows.length,
                               formatSize(stat.bytes)))
            if (stat.failed)
                parts.push(sprintf('ошибок: %d', stat.failed))
            if (stat.cancelled)
                parts.push(sprintf('отменено: %d', stat.cancelled))
        }
        return parts.join(' · ')
    }

    footerStats() {
        const stat = {'uploaded': 0, 'failed': 0, 'cancelled': 0,
                      'bytes': 0}
        for (let row of this.rows) {
            if (row.state == 'done') {
                stat.uploaded++
                stat.bytes += row.size
            } else if (row.state == 'error') {
                stat.failed++
            } else if (row.state == 'cancelled') {
                stat.cancelled++
            }
        }
        return stat
    }

    footerRefresh(done=false) {
        this.panelText('upload_footer', this.footerText(done))
        return this.footerStats()
    }

    // ----- cancel and resume -----

    // Cancel all: the current file is aborted, the rest are not sent
    cancel() {
        if (!this.uploading) {
            this.closePanel()
            return
        }
        this.cancelled = true
        this.pending = []
        for (let i = 0; i < this.rows.length; i++) {
            const row = this.rows[i]
            if (row.state == 'wait')
                this.rowSet(i, 'cancelled', 'отменён')
        }
        const control = this.current
        if (control && control.abort) {
            try { control.abort() } catch (err) {}
        }
    }

    // Cancel one file: the others keep uploading
    cancelFile(index) {
        const row = this.rows[index]
        if (!row)
            return
        row.cancelled = true
        const at = this.pending.indexOf(index)
        if (at >= 0)
            this.pending.splice(at, 1)
        if (row.state == 'wait')
            this.rowSet(index, 'cancelled', 'отменён')
        if (row.state == 'upload' && this.current &&
                this.current.index == index) {
            const control = this.current
            if (control.abort) {
                try { control.abort() } catch (err) {}
            }
        }
    }

    // 13.4.1: the green "play" circle of a cancelled or of a failed
    // file: the file goes into the queue again and is sent once more
    resumeFile(index) {
        const row = this.rows[index]
        if (!row)
            return
        if (row.state != 'cancelled' && row.state != 'error')
            return
        row.cancelled = false
        row.loaded = 0
        this.cancelled = false
        this.rowSet(index, 'wait', 'в очереди')
        if (this.pending.indexOf(index) < 0)
            this.pending.push(index)
        // the window may be showing the summary already: back to the list
        // with the common progress line and the "Cancel" button
        if (this.panel && !this.running) {
            this.panelShow('Загрузка медиафайлов', {
                'rows_html': this.rowsHtml(),
                'cancel': true})
            this.progressRefresh()
        }
        this.footerRefresh()
        this.runQueue()
    }

    // 13.4.3: "Далее" of the finished upload (13.4.3): the name and the
    // path of the fields are applied to the folder first (the user may
    // have typed them after the last file), then the window is closed
    // and the folder opens in edit mode. Everything is saved at this
    // very moment: "Сохранить" there only adds tags and a description.
    async onNext() {
        if (this.uploading)
            return
        const path = await this.applyFields()
        this.panelHide()
        if (this.uploadedCount > 0) {
            if (path !== null && path !== undefined)
                await this.openUploaded(path)
            return
        }
        // 13.4.6: nothing was uploaded - the folder made for the upload
        // is not left empty
        await this.dropEmptyFolder()
    }

    // 13.4.6: the folder of an upload that brought nothing is removed
    async dropEmptyFolder() {
        const path = this.targetPath
        if (!path || this.uploadedCount > 0)
            return
        this.targetPath = null
        try {
            await this.ui.requestPost('/api/folder/delete', {'path': path})
        } catch (err) {
            // the folder stays: nothing to lose
        }
    }

    // The window may be closed only after the upload is over
    async closePanel() {
        if (this.uploading)
            return
        const path = await this.applyFields()
        this.panelHide()
        if (this.uploadedCount > 0) {
            if (path !== null && path !== undefined)
                await this.openUploaded(path)
            return
        }
        await this.dropEmptyFolder()
    }

    // 6.5.4: after the upload - the folder in edit mode
    async openUploaded(path) {
        const link = mklink('folder', {'path': path, 'edit': '1'})
        if (window.location.hash == link)
            await this.ui.render()
        else
            window.location.hash = link
    }

    async checkFile(index) {
        const row = this.rows[index]
        const file = row.file
        // 13.4.4: the hash of the file is computed in the browser: the
        // storage says whether it already has that very file, and then
        // the body is not sent at all
        if (row.hash === undefined)
            row.hash = await fileSha256(file)
        const params = {'name': file.name, 'size': file.size,
                        'parentPath': this.folderPath,
                        'folder': this.folderPath}
        if (row.hash)
            params['hash'] = row.hash
        try {
            return await this.ui.requestPost('/api/upload/check', params)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            return {'ok': false, 'message': err.message || String(err)}
        }
    }

    // 13.4.6: the folder of the upload is made ONCE, before the first
    // file goes: its name is the typed album name or, when it is empty,
    // the date and the time; the folder is put into the chosen path.
    // Every file (a file that goes again after the picker stopped it or
    // after a broken connection, and a link of a file the storage already
    // has) goes into that very folder - a second folder never appears
    async ensureFolder() {
        if (this.targetPath)
            return this.targetPath
        const albumName = String(this.albumName || '').trim()
        const params = {'parentPath': this.folderPath}
        if (albumName)
            params['name'] = albumName
        else
            params['dateTitle'] = true
        const resp = await this.ui.requestPost('/api/folder', params)
        this.targetPath = resp['path']
        // the name or the path may have changed while the folder was
        // being made
        this.applyFieldsLater()
        return this.targetPath
    }

    // The parameters of one file: it goes into the folder of the upload
    fileParams(file) {
        return {'path': this.targetPath, 'name': file.name}
    }

    fileUrl(file) {
        const params = this.fileParams(file)
        const parts = []
        for (let key of Object.keys(params))
            parts.push(key + '=' + encodeURIComponent(params[key]))
        return '/api/folder/photo?' + parts.join('&')
    }

    // 13.4.4: the same parameters for the link of a file the storage
    // already has (the body is not sent at all)
    linkParams(file, hash) {
        const params = this.fileParams(file)
        params['hash'] = hash
        return params
    }

    // 13.4.1: a network failure means the connection broke or the server
    // said nothing useful: the same file is sent again. A refusal of
    // the server (access denied, file too big) is not retried
    isNetworkError(err) {
        if (!(err instanceof Ui.NetworkError))
            return false
        const code = err.errCode || ''
        return code == '' || code == 'network' || code == 'protocol'
    }

    async uploadRow(index) {
        const row = this.rows[index]
        const check = await this.checkFile(index)
        if (row.cancelled) {
            this.rowSet(index, 'cancelled', 'отменён')
            return
        }
        if (check && check['ok'] === false) {
            this.rowSet(index, 'error', 'отклонён: ' +
                        (check['message'] || 'файл не принят'))
            return
        }
        // 13.4.4: the storage already has this very file: nothing is
        // sent, the folder gets a link to it
        if (check && check['duplicate'] && check['hash']) {
            await this.linkRow(index, check['hash'])
            return
        }
        if (check && check['kind'] == 'video' && check['quota']) {
            const left = check['quotaLeftText'] || check['quotaText'] || ''
            if (left)
                this.quotaText = 'доступно для видео: ' + left
            this.footerRefresh()
        }
        // 13.4.1: a broken connection does not lose the file: it is sent
        // again by itself, with a short pause before every next try
        for (let attempt = 1; attempt <= Uploader.TRIES; attempt++) {
            if (row.cancelled) {
                this.rowSet(index, 'cancelled', 'отменён')
                return
            }
            if (attempt > 1) {
                this.rowSet(index, 'upload', sprintf('повтор %d из %d',
                                                     attempt,
                                                     Uploader.TRIES))
                await Uploader.sleep(Uploader.RETRY_DELAY * (attempt - 1))
                if (row.cancelled) {
                    this.rowSet(index, 'cancelled', 'отменён')
                    return
                }
            }
            const result = await this.uploadAttempt(index)
            if (result != 'retry')
                return
        }
        this.rowSet(index, 'error', sprintf(
            'нет связи: файл не загружен (%d %s)', Uploader.TRIES,
            pluralRu(Uploader.TRIES, 'попытка', 'попытки', 'попыток')))
    }

    // 13.4.4: the file is already in the storage - only a link is made
    async linkRow(index, hash) {
        const row = this.rows[index]
        const file = row.file
        try {
            await this.fieldsChain
        } catch (err) {}
        this.rowSet(index, 'upload', 'уже в хранилище — делаю ссылку…')
        try {
            await this.ensureFolder()
            const resp = await this.ui.requestPost(
                '/api/folder/photo/link', this.linkParams(file, hash))
            row.loaded = row.size
            this.rowSet(index, 'done', 'уже есть — ссылка создана')
            this.progressRefresh()
            return 'done'
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            if (row.cancelled || (err && err.errCode == 'aborted')) {
                this.rowSet(index, 'cancelled', 'отменён')
                return 'stop'
            }
            this.rowSet(index, 'error', 'ошибка: ' +
                        (err.message || String(err)))
            this.progressRefresh()
            return 'stop'
        }
    }

    // One try to send the file: 'done', 'stop' (cancelled, refused) or
    // 'retry' (the connection broke: the file goes again)
    async uploadAttempt(index) {
        const row = this.rows[index]
        const file = row.file
        // 7.4: the name or the path of the folder may be changing right
        // now: the file waits for that to finish
        try {
            await this.fieldsChain
        } catch (err) {}
        this.rowSet(index, 'upload', '0%')
        const control = {'index': index}
        this.current = control
        try {
            // 13.4.6: the folder is made before the first file goes
            await this.ensureFolder()
            const resp = await this.ui.uploadPhoto(
                this.fileUrl(file), file, (fraction, loaded) => {
                    row.loaded = Math.min(row.size,
                                          loaded ||
                                          Math.round(row.size * fraction))
                    const percent = Math.min(99,
                                             Math.round(fraction * 100))
                    // 17.12: the bytes are away - the server is saving
                    // the file, its answer comes in a few seconds
                    const text = fraction >= 1 ?
                        'сервер сохраняет файл…' :
                        sprintf('%d%% · %s', percent,
                                formatSize(row.loaded))
                    this.rowSet(index, 'upload', text)
                    this.progressRefresh()
                }, control)
            row.loaded = row.size
            this.rowSet(index, 'done', 'готово')
            return 'done'
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            // 13.4.4: the file was stopped for the folder picker, not
            // cancelled: it goes back into the queue and is sent again
            // when the picker is closed
            if (row.paused && err && err.errCode == 'aborted') {
                row.paused = false
                row.loaded = 0
                this.rowSet(index, 'wait', 'в очереди')
                this.pending.unshift(index)
                return 'stop'
            }
            if (row.cancelled || (err && err.errCode == 'aborted')) {
                this.rowSet(index, 'cancelled', 'отменён')
                return 'stop'
            }
            if (this.isNetworkError(err))
                return 'retry'
            this.rowSet(index, 'error', 'ошибка: ' +
                        (err.message || String(err)))
            return 'stop'
        } finally {
            if (this.current === control)
                this.current = null
            this.progressRefresh()
        }
    }

    // 13.4.1: the queue of the rows: one file at a time; a resumed file
    // is put into the queue and the same loop sends it
    async runQueue() {
        if (this.running)
            return
        if (!this.pending.length)
            return
        this.running = true
        this.uploading = true
        try {
            while (this.pending.length) {
                // 13.4.4: the folder picker is loading its list now
                while (this.pauseCount > 0)
                    await sleep(100)
                const index = this.pending.shift()
                const row = this.rows[index]
                if (!row || row.cancelled || row.state == 'done')
                    continue
                await this.uploadRow(index)
                this.uploadedCount = this.footerRefresh()['uploaded']
            }
        } finally {
            this.running = false
            this.uploading = false
            this.current = null
        }
        this.finishUpload()
    }

    finishUpload() {
        const summary = this.footerStats()
        this.uploadedCount = summary['uploaded']
        this.panelShow('Загрузка завершена', {
            'rows_html': this.rowsHtml(),
            'total_text': sprintf('Загружено %s из %s',
                                  formatSize(this.loadedBytes()),
                                  formatSize(this.totalBytes())),
            'footer': this.footerText(true),
            'error': (summary['uploaded'] == 0 && summary['failed'] > 0) ?
                'Ни один файл не загружен' : ''})
        this.panelPercent(this.totalBytes() > 0 ?
                          100 * this.loadedBytes() / this.totalBytes() : 0)
    }

    async onFilesSelected() {
        if (!this.input || !this.input.files || !this.input.files.length)
            return
        if (this.uploading)
            return
        const files = []
        for (let i = 0; i < this.input.files.length; i++)
            files.push(this.input.files[i])
        this.input.value = ''

        this.cancelled = false
        this.running = false
        this.uploading = false
        this.current = null
        this.targetPath = null
        this.uploadedCount = 0
        this.quotaText = ''
        this.fieldsChain = Promise.resolve()
        this.pauseCount = 0
        this.startedAt = Date.now()
        this.rows = []
        this.pending = []
        for (let i = 0; i < files.length; i++) {
            this.rows.push({'file': files[i], 'name': files[i].name,
                            'size': files[i].size, 'loaded': 0,
                            'state': 'wait', 'stateText': 'в очереди',
                            'cancelled': false})
            this.pending.push(i)
        }
        this.panelShow('Загрузка медиафайлов', {
            'rows_html': this.rowsHtml(),
            'cancel': true,
            'total_text': sprintf('Загружено 0 Б из %s (0%%)',
                                  formatSize(this.totalBytes()))})
        this.footerRefresh()
        await this.runQueue()
    }
}
