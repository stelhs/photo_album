import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { fmtDuration, videoItemsFromRows, openVideoViewer }
    from './PhotoViewer_Video.js'


/**
 * The "Status" page (#status): the tasks buttons, the storage
 *  summary, the warnings, the heaviest videos, the archives and the
 *  shared folders. Blocks are redrawn only when their data changed.
 */
export class ModStatus extends ModuleBase {
    // 21.4: the poll period of the page: quiet and during a task
    static POLL_MS = 3000
    static POLL_BUSY_MS = 1000

    constructor(ui) {
        super(ui, 'status', 'Статус')
        this.timer = null
        this.refreshing = false
        this.state = null
    }

    async html(args) {
        this.stopPolling()
        const tpl = this.ui.tplOpen('mod_status.html')
        tpl.assign()
        let isAdmin = false
        try {
            const user = this.ui.userInfo ?
                this.ui.userInfo : await this.ui.obtainUserInfo()
            isAdmin = !!user['isAdmin']
        } catch (err) {
            isAdmin = false
        }
        // 17.9: the long tasks close the site, so the buttons are the
        // administrators' only
        if (isAdmin)
            tpl.assign('admin_btns')
        // 13.8: only the client version can synchronise (the server has
        // nothing to synchronise with)
        if (this.syncIsClient())
            tpl.assign('sync_btn')
        if (this.syncIsClient())
            tpl.assign('sync_section')
        // 29.12: the client keeps no videos - the button of the
        // "Storage" block removes all of them
        if (this.syncIsClient())
            tpl.assign('delete_videos')
        const result = tpl.result()
        setTimeout(() => {
            this.fillSyncServers()
            this.refresh()
            this.startPolling()
        }, 0)
        return result
    }

    // The sync role from the configuration (config.syncRole)
    syncIsClient() {
        const cfg = this.ui.config || {}
        return cfg['syncRole'] == 'client'
    }

    // 13.10: the servers this machine may synchronise with
    // (config.syncServers from /api/setup)
    syncServers() {
        const cfg = this.ui.config || {}
        return cfg['syncServers'] || []
    }

    // 13.10: fills the drop-down list of the servers of the toolbar
    fillSyncServers() {
        const el = $$('status_sync_server')
        if (!el)
            return
        const cfg = this.ui.config || {}
        const rows = this.syncServers()
        const def = cfg['syncDefault'] || ''
        el.innerHTML = ''
        for (let row of rows) {
            const opt = document.createElement('option')
            opt.value = row['name'] || ''
            opt.textContent = (row['name'] || '') +
                (row['configured'] ? '' : ' (не настроен)')
            opt.selected = !!(row['name'] && row['name'] == def)
            el.appendChild(opt)
        }
        if (rows.length < 2)
            el.style.display = rows.length ? '' : 'none'
    }

    // 21.4: the "Status" page polls /api/status every 3 s in quiet
    // times and every 1 s while a task is running; a hidden tab does
    // not poll at all and asks at once when it comes back
    startPolling() {
        this.stopPolling()
        this.timer = setInterval(() => {
            const [module, args] = this.ui.urlParse()
            if (!module || module.name() != 'status') {
                this.stopPolling()
                return
            }
            if (document.hidden)
                return
            this.refresh()
        }, ModStatus.POLL_MS)
        if (!ModStatus.visibleHooked) {
            ModStatus.visibleHooked = true
            document.addEventListener('visibilitychange', () => {
                if (!document.hidden && this.timer)
                    this.refresh()
            })
        }
    }

    stopPolling() {
        if (this.timer) {
            clearInterval(this.timer)
            this.timer = null
        }
        if (this.busyTimer) {
            clearTimeout(this.busyTimer)
            this.busyTimer = null
        }
    }

    // 21.4: while a task runs the page refreshes every second, in
    // quiet times the interval of startPolling() is enough
    scheduleBusy(state) {
        if (this.busyTimer) {
            clearTimeout(this.busyTimer)
            this.busyTimer = null
        }
        const task = state ? state['task'] : null
        const busy = !!state && (state['busy'] ||
                                 (task && task['state'] == 'running'))
        if (!busy)
            return
        this.busyTimer = setTimeout(() => {
            this.busyTimer = null
            if (!document.hidden && this.timer)
                this.refresh()
        }, ModStatus.POLL_BUSY_MS)
    }

    stateText(state) {
        switch (state) {
        case 'running': return 'выполняется'
        case 'done': return 'завершено'
        case 'cancelled': return 'остановлено'
        case 'error': return 'завершено с ошибкой'
        case 'waiting': return 'ожидание'
        default: return state || 'неизвестно'
        }
    }

    errorShow(msg) {
        const errDiv = $$('status_error')
        if (errDiv) {
            errDiv.innerHTML = msg ? escapeHtml(msg) : ''
            errDiv.className = msg ? 'error_msg visible' : 'error_msg'
        }
    }

    // 17.10: the page is polled every 1.5 s; a block is rebuilt only
    // when its data changed, otherwise the text selection and the open
    // menus inside it would be dropped every time. The HTML cannot be
    // compared as it is (the browser normalizes attributes), so the
    // element keeps the signature of the data it was drawn from
    blockChanged(el, sig) {
        if (!el)
            return false
        if (el.dataset.signature === sig)
            return false
        el.dataset.signature = sig
        return true
    }

    async refresh() {
        if (this.refreshing)
            return
        this.refreshing = true
        try {
            // 24.10: the poll of the page is not a click: no spinner
            const state = await this.ui.requestGet('/api/status', {}, true)
            this.state = state
            this.renderState(state)
            this.scheduleBusy(state)
        } catch (err) {
            if (err instanceof Ui.AuthError) {
                this.stopPolling()
                this.ui.redirect('login')
                return
            }
            this.errorShow(err.message || err)
        } finally {
            this.refreshing = false
        }
    }

    renderState(state) {
        if (!$$('status_summary'))
            return
        this.renderLastSync(state['lastSync'] || null)
        this.renderSummary(state['summary'] || {})
        this.renderVideoConvert(state['videoConvert'] || null)
        this.renderWarnings(state['summary'] || {})
        this.renderVideosTop(state['videosTop'] || [])
        this.renderArchives(state['archives'] || [])
        this.renderShares(state['shares'] || [])
        // busy is false for a background task (8.7): the buttons stay
        // enabled and a click stops the background task first
        const busy = !!state['busy']
        for (let id of ['status_actualize', 'status_sync',
                        'status_restore', 'status_integrity']) {
            const btn = $$(id)
            if (!btn)
                continue
            if (busy)
                btn.classList.add('btn_disabled')
            else
                btn.classList.remove('btn_disabled')
        }
        this.renderBackgroundTask(state['background'] || null)
    }

    renderBackgroundTask(task) {
        // 8.7: the background task does not disable the buttons, the
        // line only tells what is going on
        const el = $$('status_bg_task')
        if (!el)
            return
        if (!task) {
            if (el.textContent)
                el.textContent = ''
            return
        }
        const title = task['title'] || 'Фоновая задача'
        const total = task['total']
        const current = Number(task['current'] || 0)
        let text = 'Идёт «' + title + '»'
        if (total !== null && total !== undefined && total !== '') {
            text += ': ' + current + ' из ' + Number(total)
        }
        text += ' — кнопками можно запустить задачу, она остановит ' +
                'фоновую'
        if (el.textContent != text)
            el.textContent = text
    }

    renderLastSync(lastSync) {
        const el = $$('status_sync_block')
        if (!el)
            return
        if (!this.blockChanged(el, JSON.stringify(lastSync)))
            return
        const tpl = this.ui.tplOpen('w_status_sync.html')
        tpl.assign(null)
        if (!lastSync) {
            tpl.assign('sync_empty')
            el.innerHTML = tpl.result()
            return
        }
        const downloaded = sprintf('%d файлов (%s)',
            lastSync['downloadedFiles'] || 0,
            formatSize(lastSync['downloadedBytes'] || 0))
        const uploaded = sprintf('%d файлов (%s)',
            lastSync['uploadedFiles'] || 0,
            formatSize(lastSync['uploadedBytes'] || 0))
        if (lastSync['server'])
            tpl.assign('server',
                       {'server_name': escapeHtml(lastSync['server'])})
        tpl.assign('sync', {
            'state': escapeHtml(this.stateText(lastSync['state'])),
            'started': escapeHtml(fmtDate(lastSync['started'])),
            'downloaded': escapeHtml(downloaded),
            'uploaded': escapeHtml(uploaded),
            'deleted': lastSync['deleted'] || 0,
            'copied': lastSync['copied'] || 0,
            'conflicts': 0})
        if (lastSync['finished']) {
            tpl.assign('finished', {
                'finished': escapeHtml(fmtDate(lastSync['finished']))})
        }
        if (lastSync['message']) {
            tpl.assign('message',
                       {'message': escapeHtml(lastSync['message'])})
        }
        if (lastSync['error'])
            tpl.assign('error', {'error': escapeHtml(lastSync['error'])})
        el.innerHTML = tpl.result()
    }

    // Storage summary (13.1): photos, videos, quota, space, folders
    renderSummary(summary) {
        const el = $$('status_summary')
        if (!el)
            return
        if (!this.blockChanged(el, JSON.stringify(summary)))
            return
        const photos = summary['photos'] || {}
        const videos = summary['videos'] || {}
        const photoSize = summary['blobPhotoSize'] || photos['size'] || 0
        const videoSize = summary['blobVideoSize'] || videos['size'] || 0
        const limit = videos['limit'] || 0
        const percent = Math.min(Number(videos['percent'] || 0), 100)
        const html = this.ui.tplRender('w_status_summary.html', null, {
            'photos_count': photos['count'] || 0,
            'photos_size': escapeHtml(formatSize(photoSize)),
            'videos_count': videos['count'] || 0,
            'videos_size': escapeHtml(formatSize(videoSize)),
            'video_limit': limit ? escapeHtml(formatSize(limit)) :
                                   'не ограничена',
            'video_percent': percent,
            'video_percent_bar': percent,
            'blob_size': escapeHtml(
                formatSize(summary['blobSize'] ||
                           (photoSize + videoSize))),
            'blob_photo_size': escapeHtml(formatSize(photoSize)),
            'blob_video_size': escapeHtml(formatSize(videoSize)),
            'free_space': escapeHtml(
                formatSize(summary['freeSpace'] || 0)),
            'free_space_text': escapeHtml(summary['freeSpaceText'] || ''),
            'reserve': escapeHtml(formatSize(summary['reserve'] || 0)),
            'disk_total': escapeHtml(formatSize(summary['diskTotal'] || 0)),
            'folders_count': summary['foldersCount'] ||
                             summary['folderCount'] || 0,
            'albums_count': summary['albumCount'] || 0,
            'warnings_count': summary['warningsCount'] || 0})
        el.innerHTML = html
    }

    // Warnings: [{level, text, code, path}] (13.1, 17.10)
    renderWarnings(summary) {
        const el = $$('status_warnings')
        if (!el)
            return
        const warnings = summary['warnings'] || []
        this.warnings = warnings
        if (!this.blockChanged(el, JSON.stringify(warnings)))
            return
        const tpl = this.ui.tplOpen('w_status_warnings.html')
        tpl.assign(null)
        if (!warnings.length) {
            tpl.assign('warnings_empty')
        } else {
            tpl.assign('warnings')
            for (let i = 0; i < warnings.length; i++) {
                tpl.assign('warning', {
                    'html': this.warningRowHtml(warnings[i], i)})
            }
        }
        el.innerHTML = tpl.result()
    }

    warningRowHtml(warning, index) {
        const tpl = this.ui.tplOpen('w_status_warning_row.html')
        let level = 'warning'
        let text = ''
        let code = ''
        let path = ''
        if (typeof warning === 'string') {
            text = warning
        } else {
            level = warning['level'] || 'warning'
            text = warning['text'] || ''
            code = warning['code'] || ''
            path = warning['path'] || ''
        }
        tpl.assign(null, {
            'level_class': 'status_warning_' + escapeHtml(level),
            'code': escapeHtml(code),
            'text': escapeHtml(text)})
        if (path) {
            tpl.assign('warning_path', {
                'path_id': 'warning_path_' + index,
                'index': index,
                'path': escapeHtml(path)})
        }
        return tpl.result()
    }

    // 17.10.1: the red cross next to the path of a warning deletes that
    // file of the storage (the administrators only, the server checks)
    async onWarningDelete(evData) {
        const index = Number(evData['index'])
        const warning = (this.warnings || [])[index] || null
        if (!warning || !warning['path'])
            return
        const path = warning['path']
        let msg = sprintf('Удалить файл?\n\n%s', path)
        if (warning['text'])
            msg += '\n\n' + warning['text']
        if (!confirm(msg))
            return
        this.errorShow('')
        try {
            await this.ui.requestPost('/api/status/warning/delete',
                                       {'path': path})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        // the warning about the file is gone: the block is drawn again
        this.warnings = null
        await this.refresh()
    }

    // The 20 heaviest video files (13.2)
    renderVideosTop(videosTop) {
        const el = $$('status_videos_top')
        if (!el)
            return
        const isAdmin = !!(this.ui.userInfo && this.ui.userInfo['isAdmin'])
        if (!this.blockChanged(el, JSON.stringify([videosTop, isAdmin])))
            return
        const tpl = this.ui.tplOpen('w_status_videos_top.html')
        tpl.assign(null)
        if (!videosTop.length) {
            tpl.assign('videos_empty')
            el.innerHTML = tpl.result()
            return
        }
        this.videosTop = videosTop
        tpl.assign('videos')
        for (let row of videosTop)
            tpl.assign('video_row', {'html': this.videoRowHtml(row, isAdmin)})
        el.innerHTML = tpl.result()
    }

    videoRowHtml(row, isAdmin) {
        const tpl = this.ui.tplOpen('w_status_video_row.html')
        const duration = Number(row['duration'] || 0)
        tpl.assign(null, {
            'hash': escapeHtml(row['hash']),
            'name': escapeHtml(row['name']),
            'size_text': escapeHtml(formatSize(row['size'] || 0)),
            'duration_text': escapeHtml(duration ?
                fmtDuration(duration) : 'неизвестно'),
            'added_text': escapeHtml(fmtDate(row['added'])),
            'folders_html': this.videoFoldersHtml(row)})
        if (row['poster'])
            tpl.assign('poster_img', {'poster_url': escapeHtml(row['poster'])})
        else
            tpl.assign('poster_placeholder')
        if (isAdmin)
            tpl.assign('delete_btn')
        return tpl.result()
    }

    // Folders using the video (13.2.3): first three and "and N more",
    // or "no links (orphan)"
    videoFoldersHtml(row) {
        const folders = row['folders'] || []
        const count = row['folderCount'] || folders.length
        if (!count)
            return 'нет ссылок (сирота)'
        const parts = []
        for (let item of folders)
            parts.push(this.videoFolderPathHtml(item))
        let html = parts.join(', ')
        const more = Number(row['foldersMore'] || 0)
        if (more > 0)
            html += sprintf(' и ещё %d', more)
        return html
    }

    // 17.16: the path of the folder of a video is a chain of links:
    // a click on any level (\u00ab\u0418\u043d\u0434\u0430\u0441\u0442\u0440\u0438\u0430\u043b\u00bb,
    // \u00ab\u0428\u0430\u0431\u0430\u043d\u044b\u00bb, ...) opens that album
    videoFolderPathHtml(item) {
        if (typeof item === 'string') {
            const link = mklink('album_tree', {'path': item})
            return sprintf('<a href="%s">%s</a>',
                           escapeHtml(link), escapeHtml(item || '/'))
        }
        const crumbs = item['breadcrumbs'] || []
        if (!crumbs.length) {
            const path = item['path'] || ''
            const title = item['displayPath'] || item['name'] || path
            const link = path ? mklink('album_tree', {'path': path}) :
                                mklink('album_tree')
            return sprintf('<a href="%s">%s</a>',
                           escapeHtml(link), escapeHtml(title || '/'))
        }
        let html = ''
        for (let crumb of crumbs) {
            const name = String((crumb && crumb['name']) || '').trim()
            if (!name)
                continue
            const link = crumb['path'] ?
                mklink('album_tree', {'path': crumb['path']}) :
                mklink('album_tree')
            if (html)
                html += this.ui.tplRender('w_breadcrumbs.html', 'crumb_sep')
            html += this.ui.tplRender('w_breadcrumbs.html', 'crumb_link',
                                      {'link': escapeHtml(link),
                                       'title': escapeHtml(name)})
        }
        return html
    }

    // 12.10: the block «Конвертация видео» (todo6 2.7): the state of
    // the background task, the bars, the buttons and the log of the
    // last run. The block is shown only where the feature is on: the
    // client role and the machines with videoConvertEnabled off get no
    // controls at all (todo6 2.11)
    renderVideoConvert(convert) {
        const box = $$('status_videoconvert_block')
        const head = $$('status_videoconvert_head')
        if (!box || !head)
            return
        if (!convert || !convert['enabled'] || !convert['serverRole']) {
            box.style.display = 'none'
            return
        }
        box.style.display = ''
        // 29.12: the head (state, bars, the file, the buttons) and the
        // log are drawn apart. The head is redrawn only when its data
        // changed; the log lines are appended one by one, so the scroll
        // and the text selection of the log survive the polling
        const totals = convert['totals'] || {}
        const current = convert['current'] || null
        const running = !!convert['running'] ||
            convert['state'] == 'running'
        const percent = Math.max(0, Math.min(99,
            Number(convert['percent'] || 0)))
        const headData = {
            'state': convert['state'], 'running': running,
            'available': convert['available'],
            'enabled': convert['enabled'],
            'serverRole': convert['serverRole'],
            'totals': totals, 'current': current,
            'percent': percent, 'started': convert['started'],
            'finished': convert['finished']}
        const signature = JSON.stringify(headData)
        // 29.12: the bar is only for a run that goes on (or was stopped
        // in the middle); a finished run leaves its report and no bar.
        // The button says "Продолжить" only after a stop, otherwise
        // "Запустить конвертацию"
        const stopped = !running && convert['state'] == 'stopped' &&
            percent > 0 && percent < 100
        if (head.dataset.signature !== signature) {
            head.dataset.signature = signature
            const tpl = this.ui.tplOpen('w_status_videoconvert.html')
            tpl.assign(null, {
                'state_text': escapeHtml(this.convertStateText(convert)),
                'totals_text': escapeHtml(this.convertTotalsText(convert)),
                'percent': percent,
                'percent_bar': percent,
                'start_text': stopped ? 'Продолжить' :
                    'Запустить конвертацию',
                'started_text': escapeHtml(this.convertTimesText(convert))})
            if (running || stopped)
                tpl.assign('bar')
            if (running)
                tpl.assign('stop_btn')
            else
                tpl.assign('start_btn')
            if (current && running)
                tpl.assign('current',
                           {'current_html': this.convertCurrentHtml(current)})
            head.innerHTML = tpl.result()
        }
        this.renderConvertLog(convert)
    }

    // 29.12: the log of the run is appended line by line (every line of
    // the journal has its number n): the rows already drawn are never
    // recreated, so the scroll position and the selected text stay as
    // the user left them. The bottom is followed only when the user is
    // already at the bottom.
    renderConvertLog(convert) {
        const el = $$('status_videoconvert_log')
        if (!el)
            return
        const log = convert['log'] || []
        const runKey = String(convert['started'] || '')
        if (this.convertLogRun !== runKey) {
            // a new run (or the page is drawn for the first time)
            this.convertLogRun = runKey
            this.convertLogLast = 0
            el.innerHTML = ''
        }
        if (!log.length) {
            el.style.display = 'none'
            return
        }
        el.style.display = ''
        const last = Number(this.convertLogLast || 0)
        const first = Number(log[0]['n'] || 0)
        if (last && first > last + 1) {
            // the oldest lines are gone from the journal: start again
            el.innerHTML = ''
            this.convertLogLast = 0
        }
        if (!this.convertLogLast && first > 1)
            this.convertLogLast = first - 1
        const bottom = (el.scrollTop + el.clientHeight) >=
            (el.scrollHeight - 16)
        let added = false
        for (let row of log) {
            const n = Number(row['n'] || 0)
            if (n && n <= Number(this.convertLogLast || 0))
                continue
            el.insertAdjacentHTML('beforeend', this.convertLogHtml(row))
            if (n)
                this.convertLogLast = n
            added = true
        }
        if (added && bottom)
            el.scrollTop = el.scrollHeight
    }

    // 12.10: the state of the conversion in words (todo6 2.7)
    convertStateText(convert) {
        if (convert['available'])
            return 'Конвертация видео: ' + this.stateText(
                convert['state'] || 'idle')
        if (!convert['enabled'])
            return 'Конвертация видео выключена в настройках'
        if (!convert['serverRole'])
            return 'Конвертация видео идёт только на сервере'
        return 'Конвертация видео недоступна: нет ffmpeg'
    }

    // 12.10: «файлов 3 из 12 · было 5.1 ГБ, стало 0.8 ГБ · ошибок 0»
    convertTotalsText(convert) {
        const totals = convert['totals'] || {}
        const files = Number(totals['files'] || 0)
        const skipped = Number(totals['skipped'] || 0)
        if (!files && !skipped)
            return 'к конвертации нечего'
        const done = Number(totals['done'] || 0)
        const errors = Number(totals['errors'] || 0)
        let text = sprintf('файлов к конвертации: %d, готово %d', files,
                           done)
        if (skipped)
            text += sprintf(' · пропущено %d', skipped)
        if (totals['bytesBefore'])
            text += sprintf(' · было %s, стало %s',
                            formatSize(totals['bytesBefore'] || 0),
                            formatSize(totals['bytesAfter'] || 0))
        if (errors)
            text += sprintf(' · ошибок %d', errors)
        return text
    }

    // 12.10: when the last run started and finished (todo6 2.7)
    convertTimesText(convert) {
        const parts = []
        if (convert['started'])
            parts.push('начата ' + fmtDate(convert['started']))
        if (convert['finished'])
            parts.push('закончена ' + fmtDate(convert['finished']))
        return parts.join(' · ')
    }

    // 12.10: the file that is converted now: name, formats, the per
    // cent of this file, the speed and how long it has been going
    convertCurrentHtml(current) {
        const percent = Math.max(0, Math.min(99,
            Number(current['percent'] || 0)))
        const formats = sprintf('%s/%s → mp4/h264',
            current['from'] || '?', current['codecFrom'] || '?')
        const line = []
        line.push(sprintf('%d%%', percent))
        if (current['speed'])
            line.push(sprintf('скорость %.2f×', current['speed']))
        if (current['elapsed'])
            line.push('идёт ' + fmtDuration(current['elapsed']))
        return this.ui.tplRender('w_status_convert_current.html', null, {
            'name': escapeHtml(current['name'] || ''),
            'path': escapeHtml(current['path'] || ''),
            'formats': escapeHtml(formats),
            'size_text': escapeHtml('размер ' +
                formatSize(current['sizeBefore'] || 0)),
            'percent': percent,
            'percent_bar': percent,
            'line_text': escapeHtml(line.join(' · '))})
    }

    // 12.10: one line of the log of the conversion
    convertLogHtml(row) {
        const kind = String((row && row['kind']) || 'info')
        return this.ui.tplRender('w_status_convert_row.html', null, {
            'time': escapeHtml(fmtTime(row['at'])),
            'text': escapeHtml((row && row['text']) || ''),
            'kind_class': 'convert_row_' + escapeHtml(kind)})
    }

    // 12.10: the buttons of the block: start (or carry on) and stop
    onVideoConvertStart() {
        return this.runOperation('/api/status/videoconvert',
                                 {'action': 'start'})
    }

    onVideoConvertStop() {
        return this.runOperation('/api/status/videoconvert',
                                 {'action': 'stop'})
    }

    // Server archives (13.3)
    renderArchives(archives) {
        const el = $$('status_archives')
        if (!el)
            return
        if (!this.blockChanged(el, JSON.stringify(archives)))
            return
        const tpl = this.ui.tplOpen('w_status_archives.html')
        tpl.assign(null)
        if (!archives.length) {
            tpl.assign('archives_empty')
            el.innerHTML = tpl.result()
            return
        }
        tpl.assign('archives')
        for (let row of archives)
            tpl.assign('archive_row', {'html': this.archiveRowHtml(row)})
        el.innerHTML = tpl.result()
    }

    archiveStateText(state) {
        switch (state) {
        case 'building': return 'создаётся'
        case 'ready': return 'готов'
        case 'error': return 'ошибка'
        case 'cancelled': return 'отменён'
        default: return state || 'неизвестно'
        }
    }

    remainingText(seconds) {
        const total = Math.max(0, Math.floor(Number(seconds) || 0))
        const h = Math.floor(total / 3600)
        const m = Math.floor((total % 3600) / 60)
        if (h > 0)
            return sprintf('%d ч %d мин', h, m)
        if (m > 0)
            return sprintf('%d мин', m)
        return sprintf('%d с', total)
    }

    archiveRowHtml(row) {
        const tpl = this.ui.tplOpen('w_status_archive_row.html')
        const kind = row['kind'] == 'videos' ? 'видео' : 'фото'
        const subfolders = (row['subfolders'] === undefined ||
                            row['subfolders'] === null) ?
            true : !!row['subfolders']
        const kindText = kind + (subfolders ? ', с подпапками' :
                                            ', только папка')
        let userText = row['userName'] || row['userLogin'] || ''
        if (row['source'] == 'share')
            userText = 'по ссылке'
        if (!userText)
            userText = 'система'
        let pathText = row['path'] || row['rootName'] || '/'
        const size = row['size'] || row['bytesTotal'] || 0
        let expiresText = 'бессрочно'
        if (row['expires']) {
            expiresText = fmtDate(row['expires'])
            const left = (row['expiresIn'] === null ||
                          row['expiresIn'] === undefined) ? 0 :
                         row['expiresIn']
            expiresText += ' (осталось ' + this.remainingText(left) + ')'
        }
        const percent = Math.min(Math.round(row['percent'] || 0), 100)
        tpl.assign(null, {
            'id': escapeHtml(row['id']),
            'name': escapeHtml(row['name'] || row['fileName'] || 'архив'),
            'user_text': escapeHtml(userText),
            'path_text': escapeHtml(pathText),
            'kind_text': escapeHtml(kindText),
            'state_text': escapeHtml(this.archiveStateText(row['state'])),
            'percent': percent,
            'percent_text': percent,
            'size_text': escapeHtml(formatSize(size)),
            'created_text': escapeHtml(fmtDate(row['created'])),
            'expires_text': escapeHtml(expiresText),
            'download_url': escapeHtml(row['downloadUrl'] || '')})
        if (row['state'] == 'building')
            tpl.assign('progress')
        if (row['canDownload'])
            tpl.assign('download_btn')
        if (row['canCancel'])
            tpl.assign('cancel_btn')
        if (row['canDelete'] &&
                (row['state'] == 'ready' || row['state'] == 'error' ||
                 row['state'] == 'cancelled'))
            tpl.assign('delete_btn')
        if (row['state'] == 'error') {
            tpl.assign('error', {
                'error': escapeHtml(row['message'] || row['error'] ||
                                    'ошибка сборки архива')})
        }
        return tpl.result()
    }

    // Shared folders (13.4)
    renderShares(shares) {
        const el = $$('status_shares')
        if (!el)
            return
        if (!this.blockChanged(el, JSON.stringify(shares)))
            return
        const tpl = this.ui.tplOpen('w_status_shares.html')
        tpl.assign(null)
        if (!shares.length) {
            tpl.assign('shares_empty')
            el.innerHTML = tpl.result()
            return
        }
        tpl.assign('shares')
        for (let row of shares)
            tpl.assign('share_row', {'html': this.shareRowHtml(row)})
        el.innerHTML = tpl.result()
    }

    shareRowHtml(row) {
        const tpl = this.ui.tplOpen('w_status_share_row.html')
        let expiredText = 'бессрочно'
        if (row['shareExpired']) {
            expiredText = 'до ' + fmtDate(row['shareExpired'])
            if (row['shareRemaining'] !== null &&
                    row['shareRemaining'] !== undefined) {
                if (row['shareRemaining'] <= 0)
                    expiredText += ' (срок истёк)'
                else
                    expiredText += ' (осталось ' +
                                   this.remainingText(row['shareRemaining']) +
                                   ')'
            }
        }
        const author = row['shareCreatedByLogin'] || ''
        tpl.assign(null, {
            'path': escapeHtml(row['path']),
            // 13.4: the path is clickable - the same breadcrumbs as
            // in the album tree (every level opens that album)
            'breadcrumbs_html': this.sharePathHtml(row),
            'link': escapeHtml(row['link'] || ''),
            'mode_text': escapeHtml(row['shareMode'] ||
                (row['shareSubfolders'] ? 'с подпапками' : 'только папка')),
            'expired_text': escapeHtml(expiredText),
            'created_text': escapeHtml(fmtDate(row['shareCreated'])),
            'author_text': escapeHtml(author || 'неизвестен')})
        if (row['canClose'])
            tpl.assign('close_btn')
        return tpl.result()
    }

    // 13.4: the address of a shared album as clickable breadcrumbs:
    // "Альбомы / Индастриал / Бункеры / Бункер 703"
    sharePathHtml(row) {
        const crumbs = (row['breadcrumbs'] || []).slice()
        let html = this.ui.tplRender('w_breadcrumbs.html', 'crumb_link',
                                     {'link': escapeHtml(mklink('album_tree')),
                                      'title': 'Альбомы'})
        for (let crumb of crumbs) {
            const name = String((crumb && crumb['name']) || '').trim()
            if (!name)
                continue
            html += this.ui.tplRender('w_breadcrumbs.html', 'crumb_sep')
            const link = crumb['path'] ?
                mklink('album_tree', {'path': crumb['path']}) :
                mklink('album_tree')
            html += this.ui.tplRender('w_breadcrumbs.html', 'crumb_link',
                                      {'link': escapeHtml(link),
                                       'title': escapeHtml(name)})
        }
        return html
    }

    async runOperation(url, data={}) {
        if (this.state && this.state['busy'])
            return
        this.errorShow('')
        try {
            await this.ui.requestPost(url, data)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
        }
        await this.refresh()
    }

    onRunActualize() {
        return this.runOperation('/api/status/actualize')
    }

    // 13.10: synchronisation with the server chosen in the list
    onRunSync() {
        const el = $$('status_sync_server')
        const server = el ? el.value : ''
        return this.runOperation('/api/status/sync', {'server': server})
    }

    onRunRestore() {
        return this.runOperation('/api/status/restore')
    }

    onRunIntegrity() {
        return this.runOperation('/api/status/integrity')
    }

    // 29.12: the client sends its videos to the server with the
    // synchronization and keeps none of them: the button removes every
    // video of this storage with all the links. The question is asked
    // twice (the second answer is the last one before the files go)
    onDeleteAllVideos() {
        if (!this.syncIsClient())
            return
        if (!confirm('Удалить ВСЕ видеофайлы этого компьютера вместе со ' +
                     'всеми ссылками на них? Видео останутся только на ' +
                     'сервере.'))
            return
        if (!confirm('Точно удалить все видео? Это действие нельзя ' +
                     'отменить: файлы будут удалены с диска.'))
            return
        return this.runOperation('/api/status/videos/delete')
    }

    // 13.2: a click on a video in "Heaviest video files" opens the
    // video viewer, like in the album
    onVideoPlay(evData={}) {
        const hash = evData['hash'] || ''
        if (!hash)
            return
        const rows = this.videosTop || []
        const items = videoItemsFromRows(rows)
        let index = 0
        for (let i = 0; i < items.length; i++) {
            if (items[i]['hash'] == hash) {
                index = i
                break
            }
        }
        const shareMaxSize =
            (this.ui.config || {})['videoShareMaxSize'] || 0
        openVideoViewer(items, index, this.ui,
                        {'shareMaxSize': shareMaxSize})
    }

    // 13.2.4: delete a video file with a confirmation and folder list
    async onVideoDelete(evData) {
        const hash = evData['hash']
        if (!hash)
            return
        this.errorShow('')
        let url = '/api/media/' + encodeURIComponent(hash)
        try {
            await this.ui.requestDelete(url)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            if (!(err instanceof Ui.NetworkError &&
                    err.errCode == 'confirmRequired')) {
                this.errorShow(err.message || err)
                return
            }
            if (!confirm(err.message ||
                         'Удалить видеофайл и все его ссылки?'))
                return
            try {
                await this.ui.requestDelete(url, {'confirm': '1'})
            } catch (err2) {
                if (err2 instanceof Ui.AuthError)
                    throw err2
                this.errorShow(err2.message || err2)
                return
            }
        }
        await this.refresh()
    }

    // 13.3.2: delete an archive (13.3.4 - author or administrator only)
    async onArchiveDelete(evData) {
        const id = evData['id']
        if (!id)
            return
        if (!confirm('Удалить архив и его файл на диске?'))
            return
        this.errorShow('')
        try {
            await this.ui.requestDelete('/api/archive/' +
                                        encodeURIComponent(id))
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.refresh()
    }

    // 13.3.2: cancel the archive build (it is marked and deleted)
    async onArchiveCancel(evData) {
        const id = evData['id']
        if (!id)
            return
        if (!confirm('Отменить сборку архива?'))
            return
        this.errorShow('')
        try {
            await this.ui.requestDelete('/api/archive/' +
                                        encodeURIComponent(id))
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.refresh()
    }

    // 13.4.2, 20.1.3: close the access by link
    async onShareClose(evData) {
        const path = evData['path'] || ''
        if (!confirm('Закрыть доступ по ссылке? Ссылка перестанет работать'))
            return
        this.errorShow('')
        try {
            await this.ui.requestPost('/api/share/close', {'path': path})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.refresh()
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'runActualize':
            return this.onRunActualize()
        case 'runSync':
            return this.onRunSync()
        case 'runRestore':
            return this.onRunRestore()
        case 'runIntegrity':
            return this.onRunIntegrity()
        // 29.12: the button «Удалить все видео» of the client
        case 'deleteAllVideos':
            return this.onDeleteAllVideos()
        // 12.10: the buttons of the block «Конвертация видео» (todo6 2.10)
        case 'videoConvertStart':
            return this.onVideoConvertStart()
        case 'videoConvertStop':
            return this.onVideoConvertStop()
        case 'videoPlay':
            return this.onVideoPlay(evData)
        case 'videoDelete':
            return this.onVideoDelete(evData)
        case 'archiveDelete':
            return this.onArchiveDelete(evData)
        case 'archiveCancel':
            return this.onArchiveCancel(evData)
        case 'shareClose':
            return this.onShareClose(evData)
        case 'warningDelete':
            return this.onWarningDelete(evData)
        }
    }

    eventHandler(type, data) {}
}
