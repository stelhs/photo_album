import { Ui } from './Ui.js'

// Глобальная загрузка фото и видео (6.5): кнопка «+Медиа» в шапке
// работает из любого раздела, панель прогресса показывается поверх
// страницы и не имеет кнопки «скрыть» — только «Отмена» (загрузка
// прерывается) или «Закрыть» после её окончания. После успешной
// загрузки открывается папка в режиме редактирования (6.5.4).
export class Uploader {
    constructor(ui) {
        this.ui = ui
        this.input = null
        this.panel = null
        this.target = {'path': '', 'createDateFolder': true}
        this.uploading = false
        this.cancelled = false
        this.current = null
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
            div.className = 'upload_panel'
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
            this.panel.style.display = 'block'
            return
        }
        this.target = {'path': target['path'] || '',
                       'createDateFolder': !!target['createDateFolder']}
        this.input.value = ''
        this.input.click()
    }

    panelShow(title, cancel) {
        const el = this.ensureDom()
        const tpl = this.ui.tplOpen('w_upload_panel.html')
        tpl.assign(null, {
            'title': escapeHtml(title || 'Загрузка'),
            'percent': 0,
            'status': '',
            'error': '',
            'error_class': 'error_msg'})
        if (cancel)
            tpl.assign('cancel_btn')
        else
            tpl.assign('close_btn')
        el.innerHTML = tpl.result()
        el.style.display = 'block'
    }

    panelProgress(percent) {
        const el = $$('upload_progress_inner')
        if (!el)
            return
        const value = Math.max(0, Math.min(100, percent || 0))
        el.style.width = value.toFixed(1) + '%'
    }

    panelStatus(text) {
        const el = $$('upload_status')
        if (el)
            el.innerHTML = text || ''
    }

    panelError(text) {
        const el = $$('upload_error')
        if (!el)
            return
        el.innerHTML = text ? escapeHtml(text) : ''
        el.className = text ? 'error_msg visible' : 'error_msg'
    }

    panelHide() {
        this.panelError('')
        if (this.panel) {
            this.panel.style.display = 'none'
            this.panel.innerHTML = ''
        }
    }

    closePanel() {
        if (!this.uploading)
            this.panelHide()
    }

    // Прерывание загрузки: текущий запрос обрывается, файлы,
    // которые не успели начаться, не отправляются
    cancel() {
        if (!this.uploading) {
            this.panelHide()
            return
        }
        this.cancelled = true
        const control = this.current
        if (control && control.abort) {
            try { control.abort() } catch (err) {}
        }
    }

    // 6.5.4: после загрузки - папка в режиме редактирования
    async openUploaded(path) {
        const link = mklink('folder', {'path': path, 'edit': '1'})
        if (window.location.hash == link)
            await this.ui.render()
        else
            window.location.hash = link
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
        this.panelShow('Загрузка медиафайлов', true)
        this.panelProgress(0)

        let targetPath = null
        let uploaded = 0
        const uploadedRows = []
        const rejected = []
        try {
            for (let i = 0; i < files.length; i++) {
                if (this.cancelled)
                    break
                const file = files[i]
                this.panelStatus(sprintf('Загрузка %d из %d: %s (%s)',
                                         i + 1, files.length,
                                         escapeHtml(file.name),
                                         formatSize(file.size)))
                // 6.6: предварительная проверка файла до отправки тела
                let check = null
                try {
                    check = await this.ui.requestPost('/api/upload/check', {
                        'name': file.name, 'size': file.size,
                        'parentPath': this.target['path'],
                        'folder': this.target['path']})
                } catch (err) {
                    if (err instanceof Ui.AuthError)
                        throw err
                    rejected.push(sprintf('%s (%s) - %s', file.name,
                                          formatSize(file.size),
                                          err.message || err))
                    continue
                }
                if (check && check['ok'] === false) {
                    rejected.push(sprintf('%s (%s) - %s', file.name,
                                          formatSize(file.size),
                                          check['message'] ||
                                          'файл отклонён'))
                    continue
                }
                if (check && check['kind'] == 'video' && check['quota']) {
                    const left = check['quotaLeftText'] ||
                        check['quotaText'] || ''
                    this.panelStatus(sprintf(
                        'Загрузка %d из %d: %s (%s)<br>'
                        + 'доступно для видео: %s',
                        i + 1, files.length, escapeHtml(file.name),
                        formatSize(file.size), escapeHtml(left)))
                }
                let url
                if (targetPath === null && this.target['createDateFolder']) {
                    url = '/api/folder/photo?createDateFolder=1' +
                          '&parentPath=' +
                          encodeURIComponent(this.target['path']) +
                          '&name=' + encodeURIComponent(file.name)
                } else {
                    const path = (targetPath !== null) ? targetPath :
                                 this.target['path']
                    url = '/api/folder/photo?path=' +
                          encodeURIComponent(path) +
                          '&name=' + encodeURIComponent(file.name)
                }
                const control = {}
                this.current = control
                try {
                    const resp = await this.ui.uploadPhoto(
                        url, file, (fraction) => {
                            this.panelProgress(
                                ((i + fraction) / files.length) * 100)
                        }, control)
                    if (targetPath === null)
                        targetPath = resp['path']
                    uploaded++
                    uploadedRows.push({'name': file.name,
                                       'size': file.size})
                } catch (err) {
                    if (err instanceof Ui.AuthError)
                        throw err
                    if (this.cancelled)
                        break
                    rejected.push(sprintf('%s (%s) - %s', file.name,
                                          formatSize(file.size),
                                          err.message || err))
                }
                this.current = null
            }
        } finally {
            this.uploading = false
            this.current = null
        }
        if (this.cancelled) {
            this.panelHide()
            return
        }

        const summary = []
        summary.push(sprintf('Загружено %d из %d файлов:', uploaded,
                             files.length))
        for (let row of uploadedRows)
            summary.push(sprintf('— %s (%s)', row.name,
                                 formatSize(row.size)))
        if (rejected.length)
            summary.push('Отклонены: ' + rejected.join('; '))
        const summaryText = summary.join('\n')
        this.panelShow('Загрузка завершена', false)
        this.panelProgress(100)
        this.panelStatus(escapeHtml(summaryText).replace(/\n/g, '<br>'))
        if (rejected.length && uploaded == 0)
            this.panelError(summaryText)
        if (uploaded > 0 && targetPath !== null)
            await this.openUploaded(targetPath)
    }
}
