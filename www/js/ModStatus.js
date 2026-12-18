import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'


export class ModStatus extends ModuleBase {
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
        const result = tpl.result()
        setTimeout(() => {
            this.refresh()
            this.startPolling()
        }, 0)
        return result
    }

    startPolling() {
        this.stopPolling()
        this.timer = setInterval(() => {
            const [module, args] = this.ui.urlParse()
            if (!module || module.name() != 'status') {
                this.stopPolling()
                return
            }
            this.refresh()
        }, 1000)
    }

    stopPolling() {
        if (this.timer) {
            clearInterval(this.timer)
            this.timer = null
        }
    }

    stateText(state) {
        switch (state) {
        case 'running': return 'выполняется'
        case 'done': return 'завершено'
        case 'error': return 'завершено с ошибкой'
        case 'waiting': return 'ожидание'
        default: return state || 'неизвестно'
        }
    }

    resultText(name, result) {
        if (result === null || result === undefined)
            return ''
        if (typeof result !== 'object')
            return String(result)
        const parts = []
        for (let key of Object.keys(result)) {
            let val = result[key]
            if (Array.isArray(val))
                val = val.length
            else if (val && typeof val === 'object')
                val = JSON.stringify(val)
            parts.push(key + '=' + val)
        }
        return parts.join(', ')
    }

    errorShow(msg) {
        const errDiv = $$('status_error')
        if (errDiv) {
            errDiv.innerHTML = msg ? escapeHtml(msg) : ''
            errDiv.className = msg ? 'error_msg visible' : 'error_msg'
        }
    }

    async refresh() {
        if (this.refreshing)
            return
        this.refreshing = true
        try {
            const state = await this.ui.requestGet('/api/status')
            this.state = state
            this.renderState(state)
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
        if (!$$('status_task') || !$$('status_summary'))
            return
        this.renderTask(state['task'] || null)
        this.renderLastSync(state['lastSync'] || null)
        this.renderSummary(state['summary'] || {})
        this.renderWarnings(state['summary'] || {})
        const busy = !!state['busy']
        for (let id of ['status_actualize', 'status_sync', 'status_restore']) {
            const btn = $$(id)
            if (!btn)
                continue
            if (busy)
                btn.classList.add('btn_disabled')
            else
                btn.classList.remove('btn_disabled')
        }
    }

    renderTask(task) {
        const el = $$('status_task')
        if (!el)
            return
        if (!task) {
            el.innerHTML = '<div class="empty_note">' +
                           'Операции ещё не запускались</div>'
            return
        }
        let html = '<div class="status_task_title">' +
                   escapeHtml(task['title'] || task['name'] || '') +
                   ' &mdash; ' +
                   escapeHtml(this.stateText(task['state'])) + '</div>'
        html += '<div class="status_line">Начало: ' +
                escapeHtml(fmtDate(task['started'])) +
                (task['finished'] ? ' &middot; Завершение: ' +
                 escapeHtml(fmtDate(task['finished'])) : '') + '</div>'
        const current = task['current'] || 0
        const total = task['total']
        if (task['state'] == 'running') {
            if (total !== null && total !== undefined && total !== '') {
                const totalNum = Number(total)
                const pct = totalNum > 0 ?
                    Math.min(100, Math.round(current / totalNum * 100)) : 0
                html += '<div class="progress_outer visible">' +
                        '<div class="progress_inner" style="width: ' +
                        pct + '%">' +
                        '</div></div>'
                html += '<div class="status_line">сделано ' + current +
                        ' из ' + totalNum + ' (' + pct + '%)</div>'
            } else {
                html += '<div class="status_spinner_row">' +
                        '<span class="status_spinner"></span>' +
                        '<span>сделано ' + current + '</span></div>'
            }
        } else if (current) {
            html += '<div class="status_line">сделано ' + current +
                    (total !== null && total !== undefined ?
                     ' из ' + total : '') + '</div>'
        }
        if (task['message'])
            html += '<div class="status_message">' +
                    escapeHtml(task['message']) + '</div>'
        if (task['error'])
            html += '<div class="error_msg visible">' +
                    escapeHtml(task['error']) + '</div>'
        if (task['result'])
            html += '<div class="status_line">Результат: ' +
                    escapeHtml(this.resultText(task['name'], task['result'])) +
                    '</div>'
        if (task['warnings'] && task['warnings'].length)
            html += '<div class="status_line">Предупреждений: ' +
                    task['warnings'].length + '</div>'
        el.innerHTML = html
    }

    renderLastSync(lastSync) {
        const el = $$('status_sync_block')
        if (!el)
            return
        if (!lastSync) {
            el.innerHTML = '<div class="empty_note">' +
                           'Синхронизация ещё не выполнялась</div>'
            return
        }
        let html = '<div class="status_line">Состояние: ' +
                   escapeHtml(this.stateText(lastSync['state'])) + '</div>'
        html += '<div class="status_line">Начало: ' +
                escapeHtml(fmtDate(lastSync['started'])) +
                (lastSync['finished'] ? ' &middot; Завершение: ' +
                 escapeHtml(fmtDate(lastSync['finished'])) : '') + '</div>'
        html += '<div class="status_line">Перенесено файлов: ' +
                (lastSync['copied'] || 0) + ' &middot; Удалено файлов: ' +
                (lastSync['deleted'] || 0) + '</div>'
        let conflicts = lastSync['conflicts']
        if (Array.isArray(conflicts))
            conflicts = conflicts.length
        html += '<div class="status_line">Конфликтов: ' +
                (conflicts || 0) + '</div>'
        if (lastSync['message'])
            html += '<div class="status_message">' +
                    escapeHtml(lastSync['message']) + '</div>'
        if (lastSync['error'])
            html += '<div class="error_msg visible">' +
                    escapeHtml(lastSync['error']) + '</div>'
        el.innerHTML = html
    }

    renderSummary(summary) {
        const el = $$('status_summary')
        if (!el)
            return
        let html = '<div class="status_summary">'
        html += '<div>Файлов в blob/: ' + (summary['blobCount'] || 0) + '</div>'
        html += '<div>Размер blob/: ' +
                escapeHtml(fmtSize(summary['blobSize'] || 0)) + '</div>'
        html += '<div>Свободно на ФС: ' +
                escapeHtml(fmtSize(summary['freeSpace'] || 0)) + '</div>'
        html += '<div>Папок: ' + (summary['folderCount'] || 0) +
                ' &middot; альбомов: ' + (summary['albumCount'] || 0) + '</div>'
        html += '<div>Предупреждений: ' +
                (summary['warningsCount'] || 0) + '</div>'
        html += '</div>'
        el.innerHTML = html
    }

    renderWarnings(summary) {
        const el = $$('status_warnings')
        if (!el)
            return
        const warnings = summary['warnings'] || []
        if (!warnings.length) {
            el.innerHTML = '<div class="empty_note">Предупреждений нет</div>'
            return
        }
        let html = '<ul class="status_warnings_list">'
        for (let warning of warnings)
            html += '<li>' + escapeHtml(warning) + '</li>'
        html += '</ul>'
        el.innerHTML = html
    }

    async runOperation(url) {
        if (this.state && this.state['busy'])
            return
        this.errorShow('')
        try {
            await this.ui.requestPost(url, {})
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

    onRunSync() {
        return this.runOperation('/api/status/sync')
    }

    onRunRestore() {
        return this.runOperation('/api/status/restore')
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'runActualize':
            return this.onRunActualize()
        case 'runSync':
            return this.onRunSync()
        case 'runRestore':
            return this.onRunRestore()
        }
    }

    eventHandler(type, data) {}
}
