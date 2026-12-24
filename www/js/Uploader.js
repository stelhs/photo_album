import { Ui } from './Ui.js'

// File size with fraction units (for the upload list: "0.4 MB",
// "12.5 KB"); the common formatSize shows whole MB only
function uploadSizeText(bytes) {
    const num = Number(bytes) || 0
    if (num < 1024)
        return Math.round(num) + ' Б'
    if (num < 1024 * 1024)
        return (num / 1024).toFixed(1) + ' КБ'
    if (num < 1024 * 1024 * 1024)
        return (num / (1024 * 1024)).toFixed(1) + ' МБ'
    return (num / (1024 * 1024 * 1024)).toFixed(2) + ' ГБ'
}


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
// The window never closes itself: there is a "Close" button at the
// bottom, and only after it the folder opens (6.5.4).
export class Uploader {
    constructor(ui) {
        this.ui = ui
        this.input = null
        this.panel = null
        this.target = {'path': '', 'createDateFolder': true}
        this.uploading = false
        this.cancelled = false
        this.current = null
        this.rows = []
        this.startedAt = 0
        this.quotaText = ''
        this.targetPath = null
        this.uploadedCount = 0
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

    // target: {path, createDateFolder}
    open(target={}) {
        this.ensureDom()
        if (this.uploading) {
            this.panel.style.display = 'flex'
            return
        }
        this.target = {'path': target['path'] || '',
                       'createDateFolder': !!target['createDateFolder']}
        this.input.value = ''
        this.input.click()
    }

    // ----- window -----

    rowHtml(row, index) {
        return this.ui.tplRender('w_upload_row.html', null, {
            'index': index,
            'name': escapeHtml(row.name),
            'size': escapeHtml(uploadSizeText(row.size)),
            'state': escapeHtml(row.stateText),
            'row_class': 'upload_row_' + row.state})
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
                loaded += row.loaded
        }
        return loaded
    }

    progressRefresh() {
        const total = this.totalBytes()
        const loaded = this.loadedBytes()
        const percent = total > 0 ? (loaded / total) * 100 : 0
        this.panelPercent(percent)
        const elapsed = (Date.now() - this.startedAt) / 1000
        const speed = elapsed > 0.2 ? loaded / elapsed : 0
        let text = sprintf('Загружено %s из %s (%d%%)',
                           uploadSizeText(loaded), uploadSizeText(total),
                           Math.round(percent))
        if (speed > 0) {
            text += sprintf(' · %s/с', uploadSizeText(speed))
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
                               uploadSizeText(stat.bytes)))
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

    // ----- cancel -----

    // Cancel all: the current file is aborted, the rest are not sent
    cancel() {
        if (!this.uploading) {
            this.closePanel()
            return
        }
        this.cancelled = true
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
        if (this.targetPath === null && this.target['createDateFolder']) {
            return '/api/folder/photo?createDateFolder=1&parentPath=' +
                   encodeURIComponent(this.target['path']) +
                   '&name=' + encodeURIComponent(file.name)
        }
        const path = (this.targetPath !== null) ? this.targetPath :
                     this.target['path']
        return '/api/folder/photo?path=' + encodeURIComponent(path) +
               '&name=' + encodeURIComponent(file.name)
    }

    async uploadRow(index) {
        const row = this.rows[index]
        const file = row.file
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
        this.rowSet(index, 'upload', '0%')
        const control = {'index': index}
        this.current = control
        try {
            const resp = await this.ui.uploadPhoto(
                this.fileUrl(file), file, (fraction, loaded) => {
                    row.loaded = loaded || Math.round(row.size * fraction)
                    const percent = Math.round(fraction * 100)
                    this.rowSet(index, 'upload', sprintf(
                        '%d%% · %s', percent,
                        uploadSizeText(row.loaded)))
                    this.progressRefresh()
                }, control)
            if (this.targetPath === null)
                this.targetPath = resp['path']
            row.loaded = row.size
            this.rowSet(index, 'done', 'готово')
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            if (row.cancelled || (err && err.errCode == 'aborted'))
                this.rowSet(index, 'cancelled', 'отменён')
            else
                this.rowSet(index, 'error', 'ошибка: ' +
                            (err.message || String(err)))
        } finally {
            if (this.current === control)
                this.current = null
            this.progressRefresh()
        }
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
        this.uploading = true
        this.current = null
        this.targetPath = null
        this.uploadedCount = 0
        this.quotaText = ''
        this.startedAt = Date.now()
        this.rows = []
        for (let i = 0; i < files.length; i++) {
            this.rows.push({'file': files[i], 'name': files[i].name,
                            'size': files[i].size, 'loaded': 0,
                            'state': 'wait', 'stateText': 'в очереди',
                            'cancelled': false})
        }
        this.panelShow('Загрузка медиафайлов', {
            'rows_html': this.rowsHtml(),
            'cancel': true,
            'total_text': sprintf('Загружено 0 Б из %s (0%%)',
                                  uploadSizeText(this.totalBytes()))})
        this.footerRefresh()
        try {
            for (let i = 0; i < this.rows.length; i++) {
                if (this.cancelled) {
                    this.rowSet(i, 'cancelled', 'отменён')
                    continue
                }
                if (this.rows[i].cancelled)
                    continue
                await this.uploadRow(i)
                this.uploadedCount = this.footerRefresh()['uploaded']
            }
        } finally {
            this.uploading = false
            this.current = null
        }
        const summary = this.footerStats()
        this.uploadedCount = summary['uploaded']
        this.panelShow('Загрузка завершена', {
            'rows_html': this.rowsHtml(),
            'total_text': sprintf('Загружено %s из %s',
                                  uploadSizeText(this.loadedBytes()),
                                  uploadSizeText(this.totalBytes())),
            'footer': this.footerText(true),
            'error': (summary['uploaded'] == 0 && summary['failed'] > 0) ?
                'Ни один файл не загружен' : ''})
        this.panelPercent(this.totalBytes() > 0 ?
                          100 * this.loadedBytes() / this.totalBytes() : 0)
    }
}
