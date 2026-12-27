import { Ui } from './Ui.js'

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

    constructor(ui) {
        this.ui = ui
        this.input = null
        this.panel = null
        this.target = {'path': '', 'createDateAlbum': true}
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

    // target: {path, createDateAlbum}
    open(target={}) {
        this.ensureDom()
        if (this.uploading) {
            this.panel.style.display = 'flex'
            return
        }
        this.target = {'path': target['path'] || '',
                       'createDateAlbum': !!target['createDateAlbum']}
        this.input.value = ''
        this.input.click()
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
            'error_class': options['error'] ?
                'error_msg visible' : 'error_msg'})
        if (options['cancel'])
            tpl.assign('cancel_btn')
        else
            tpl.assign('close_btn')
        el.innerHTML = tpl.result()
        el.style.display = 'flex'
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

    // The window may be closed only after the upload is over
    async closePanel() {
        if (this.uploading)
            return
        this.panelHide()
        if (this.targetPath !== null && this.targetPath !== undefined &&
                this.uploadedCount > 0)
            await this.openUploaded(this.targetPath)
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
        try {
            return await this.ui.requestPost('/api/upload/check', {
                'name': file.name, 'size': file.size,
                'parentPath': this.target['path'],
                'folder': this.target['path']})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            return {'ok': false, 'message': err.message || String(err)}
        }
    }

    fileUrl(file) {
        if (this.targetPath === null && this.target['createDateAlbum']) {
            // 7.4: the flag of the date album (the server reads the
            // same name; the old createDateFolder is still accepted)
            return '/api/folder/photo?createDateAlbum=1&parentPath=' +
                   encodeURIComponent(this.target['path']) +
                   '&name=' + encodeURIComponent(file.name)
        }
        const path = (this.targetPath !== null) ? this.targetPath :
                     this.target['path']
        return '/api/folder/photo?path=' + encodeURIComponent(path) +
               '&name=' + encodeURIComponent(file.name)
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

    // One try to send the file: 'done', 'stop' (cancelled, refused) or
    // 'retry' (the connection broke: the file goes again)
    async uploadAttempt(index) {
        const row = this.rows[index]
        const file = row.file
        this.rowSet(index, 'upload', '0%')
        const control = {'index': index}
        this.current = control
        try {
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
            if (this.targetPath === null)
                this.targetPath = resp['path']
            row.loaded = row.size
            this.rowSet(index, 'done', 'готово')
            return 'done'
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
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
