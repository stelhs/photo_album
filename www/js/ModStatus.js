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
        for (let id of ['status_actualize', 'status_sync',
                        'status_restore']) {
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
        const tpl = this.ui.tplOpen('w_status_task.html')
        tpl.assign(null)
        if (!task) {
            tpl.assign('task_empty')
            el.innerHTML = tpl.result()
            return
        }
        tpl.assign('task', {
            'title': escapeHtml(task['title'] || task['name'] || ''),
            'state': escapeHtml(this.stateText(task['state'])),
            'started': escapeHtml(fmtDate(task['started']))})
        if (task['finished']) {
            tpl.assign('finished',
                       {'finished': escapeHtml(fmtDate(task['finished']))})
        }
        const current = task['current'] || 0
        const total = task['total']
        const hasTotal = total !== null && total !== undefined &&
                         total !== ''
        if (task['state'] == 'running') {
            if (hasTotal) {
                const totalNum = Number(total)
                const pct = totalNum > 0 ?
                    Math.min(100,
                             Math.round(current / totalNum * 100)) : 0
                tpl.assign('progress', {
                    'pct': pct,
                    'current': current,
                    'total': totalNum})
            } else {
                tpl.assign('spinner', {'current': current})
            }
        } else if (current) {
            tpl.assign('done_count', {
                'current': current,
                'total_part': hasTotal ? ' из ' + total : ''})
        }
        if (task['message']) {
            tpl.assign('message',
                       {'message': escapeHtml(task['message'])})
        }
        if (task['error'])
            tpl.assign('error', {'error': escapeHtml(task['error'])})
        if (task['result']) {
            tpl.assign('result', {
                'result': escapeHtml(
                    this.resultText(task['name'], task['result']))})
        }
        if (task['warnings'] && task['warnings'].length) {
            tpl.assign('warnings',
                       {'count': task['warnings'].length})
        }
        el.innerHTML = tpl.result()
    }

    renderLastSync(lastSync) {
        const el = $$('status_sync_block')
        if (!el)
            return
        const tpl = this.ui.tplOpen('w_status_sync.html')
        tpl.assign(null)
        if (!lastSync) {
            tpl.assign('sync_empty')
            el.innerHTML = tpl.result()
            return
        }
        let conflicts = lastSync['conflicts']
        if (Array.isArray(conflicts))
            conflicts = conflicts.length
        tpl.assign('sync', {
            'state': escapeHtml(this.stateText(lastSync['state'])),
            'started': escapeHtml(fmtDate(lastSync['started'])),
            'copied': lastSync['copied'] || 0,
            'deleted': lastSync['deleted'] || 0,
            'conflicts': conflicts || 0})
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

    renderSummary(summary) {
        const el = $$('status_summary')
        if (!el)
            return
        const html = this.ui.tplRender('w_status_summary.html', null, {
            'blob_count': summary['blobCount'] || 0,
            'blob_size': escapeHtml(fmtSize(summary['blobSize'] || 0)),
            'free_space': escapeHtml(fmtSize(summary['freeSpace'] || 0)),
            'folder_count': summary['folderCount'] || 0,
            'album_count': summary['albumCount'] || 0,
            'warnings_count': summary['warningsCount'] || 0})
        el.innerHTML = html
    }

    renderWarnings(summary) {
        const el = $$('status_warnings')
        if (!el)
            return
        const warnings = summary['warnings'] || []
        const tpl = this.ui.tplOpen('w_status_warnings.html')
        tpl.assign(null)
        if (!warnings.length) {
            tpl.assign('warnings_empty')
        } else {
            tpl.assign('warnings')
            for (let warning of warnings)
                tpl.assign('warning',
                           {'text': escapeHtml(warning)})
        }
        el.innerHTML = tpl.result()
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
