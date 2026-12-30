import { visualRect } from './InfoPanel.js'

// The blocking window of a long task (17.9): the actualization, the
// synchronization, restoring links and the archive check hold the
// storage, so the site is closed while one of them runs. The
// administrator who started the task gets the window with the progress
// and the "Stop" button on every page; everybody else gets the
// "maintenance" screen. The markup is in w_task_window.html and
// w_maintenance.html, the styles in ui.css (.task_window*).
//
// 17.12: the window shows the phases of the task: every phase has its
// own progress bar, counters, size, the line of what is being done now
// and the file it works on. The common bar is the per cent of the whole
// task (Status.taskPercent): it never reads 100% while the task runs.
//
// 21.4: the state is a long-poll (GET /api/task?wait=25): the request
// stays open on the server and answers at once when the state changes
// (a task started, its progress moved, it ended, the client
// synchronization lock was armed or released). One quiet request
// instead of a poll every 1.5 s; a hidden tab keeps no request at all.

const WAIT_SECONDS = 25
const RETRY_MS = [2000, 4000, 8000, 15000]
const LOOP_MS = 1000

let ui = null
let loopOn = false
let inflight = null
let wasMaintenance = false
let wasMine = false
// 17.15: the key of a finished task whose report is on the screen
let finishedKey = null
let lastState = {}
let retryIndex = 0


// Start the long-poll of the light task state (Ui.init): the window
// must appear on any page, in any tab, as soon as a blocking task runs
export function startTaskWatch(owner) {
    ui = owner
    watchViewport()
    if (loopOn)
        return
    loopOn = true
    runLoop()
}


// The last polled task state: Ui.render() shows a different text on
// the maintenance page for the initiator of the task and for the rest
export function taskWindowState() {
    return lastState
}


// Ask the state at once (no wait) and apply it: Ui.render() needs it to
// pick the text of the maintenance page
export async function taskStateNow() {
    if (!ui)
        return lastState
    let data = null
    const seq = ui.authSeq || 0
    try {
        data = await ui.requestGet('/api/task', {}, true)
    } catch (err) {
        return lastState
    }
    if (seq != (ui.authSeq || 0))
        return lastState
    apply(data || {})
    return lastState
}


// A hidden tab waits here: no request while the page is in the
// background (the phone radio and the battery are free)
function waitVisible() {
    if (!document.hidden)
        return Promise.resolve()
    return new Promise(resolve => {
        const onVisible = () => {
            if (document.hidden)
                return
            document.removeEventListener('visibilitychange', onVisible)
            resolve()
        }
        document.addEventListener('visibilitychange', onVisible)
    })
}


async function runLoop() {
    while (loopOn) {
        await waitVisible()
        if (!loopOn)
            break
        let data = null
        const seq = ui.authSeq || 0
        try {
            // 24.10: the long-poll is not a click of the user: no spinner
            data = await ui.requestGet('/api/task',
                                       {'wait': WAIT_SECONDS}, true)
            retryIndex = 0
        } catch (err) {
            data = null
        }
        if (data === null) {
            // 21.4: a broken connection waits 2/4/8/15 s and tries
            // again, it never hammers the server
            const delay = RETRY_MS[Math.min(retryIndex, RETRY_MS.length - 1)]
            retryIndex++
            await sleep(delay)
            continue
        }
        // 17.9: the answer of a request made before the login belongs
        // to nobody (user=None): it must not paint the maintenance
        // screen over the window of the administrator who has just
        // logged in
        if (seq != ui.authSeq)
            continue
        try {
            apply(data)
        } catch (err) {
            console.error('task window: ' + err)
        }
        if (!document.hidden)
            continue
        await sleep(LOOP_MS)
    }
}


async function pollNow() {
    if (inflight)
        return await inflight
    if (!ui)
        return lastState
    inflight = pollOnce()
    try {
        return await inflight
    } finally {
        inflight = null
    }
}


// The backdrop of the window is fitted to the visible area, like the
// viewers (on Android Chrome with "Desktop site" the layout viewport
// is wider than the screen)
function fitLayers() {
    const rect = visualRect()
    if (!rect)
        return
    for (let id of ['task_window', 'maintenance_screen']) {
        const el = $$(id)
        if (!el)
            continue
        el.style.left = rect.left + 'px'
        el.style.top = rect.top + 'px'
        el.style.width = rect.width + 'px'
        el.style.height = rect.height + 'px'
    }
}


function watchViewport() {
    if (window._taskWindowViewport)
        return
    window._taskWindowViewport = () => fitLayers()
    const vv = window.visualViewport
    if (vv) {
        vv.addEventListener('resize', window._taskWindowViewport)
        vv.addEventListener('scroll', window._taskWindowViewport)
    }
    window.addEventListener('resize', window._taskWindowViewport)
    window.addEventListener('scroll', window._taskWindowViewport)
}


function stateText(state) {
    switch (state) {
    case 'running': return 'выполняется'
    case 'done': return 'завершено'
    case 'cancelled': return 'остановлено'
    case 'error': return 'завершено с ошибкой'
    case 'waiting': return 'ожидание'
    default: return state || 'неизвестно'
    }
}


// 17.12: "0:35" or "1:02:10" - the time passed or left
function clockText(seconds) {
    if (!isFinite(seconds) || seconds < 0)
        return ''
    const total = Math.round(seconds)
    const hours = Math.floor(total / 3600)
    const min = Math.floor((total % 3600) / 60)
    const sec = total % 60
    if (hours > 0)
        return sprintf('%d:%02d:%02d', hours, min, sec)
    return sprintf('%d:%02d', min, sec)
}


async function pollOnce() {
    let data = null
    try {
        data = await ui.requestGet('/api/task', {}, true)
    } catch (err) {
        return lastState
    }
    apply(data || {})
    return lastState
}


// 17.15: the identity of a task row (its name and the moment it started)
function taskKey(task) {
    if (!task)
        return ''
    return String(task['name'] || '') + '|' + String(task['started'] || '')
}


function apply(data) {
    const maintenance = !!data['maintenance']
    const task = data['task'] || null
    const mine = !!data['mine']
    // 17.15: the task that has just ended: its report stays on the
    // screen until the user closes the window by hand
    const last = data['last'] || null
    lastState = {'maintenance': maintenance, 'mine': mine,
                 'title': (task && task['title']) || ''}
    const ended = wasMaintenance && !maintenance
    const endedMine = ended && (wasMine || !!$$('task_window'))
    wasMaintenance = maintenance
    wasMine = maintenance && mine
    if (maintenance && mine) {
        finishedKey = null
        removeElement('maintenance_screen')
        updateWindow(task, !!data['canStop'], false)
        return
    }
    if (maintenance) {
        removeElement('task_window')
        if (!$$('maintenance_screen'))
            showMaintenance(task)
        return
    }
    if (endedMine && last) {
        finishedKey = taskKey(last)
        updateWindow(last, false, true)
        removeElement('maintenance_screen')
        if (ui && ui.render)
            ui.render()
        return
    }
    if (finishedKey !== null && last && taskKey(last) === finishedKey) {
        updateWindow(last, false, true)
        return
    }
    finishedKey = null
    removeElement('task_window')
    removeElement('maintenance_screen')
    if (ended && ui && ui.render)
        ui.render()
}


function removeElement(id) {
    const el = $$(id)
    if (el && el.parentNode)
        el.parentNode.removeChild(el)
}


function setText(root, selector, text) {
    const node = root.querySelector(selector)
    if (node)
        node.textContent = text
}


// The window is built once: the polling only updates the texts, the
// progress bars and the "Stop" button (a rebuilt button would lose the
// click under the finger)
function buildWindow() {
    const tpl = ui.tplOpen('w_task_window.html')
    tpl.assign(null)
    tpl.assign('window', {'stop_label': 'Остановить'})
    const holder = document.createElement('div')
    holder.innerHTML = tpl.result()
    const el = holder.firstElementChild
    if (!el)
        return null
    document.body.appendChild(el)
    fitLayers()
    const stop = el.querySelector('#task_window_stop')
    if (stop) {
        stop.addEventListener('click', (e) => {
            e.preventDefault()
            stopTask()
        })
    }
    // 17.15: the "Close" button of the report of a finished task
    const close = el.querySelector('#task_window_close')
    if (close) {
        close.addEventListener('click', (e) => {
            e.preventDefault()
            finishedKey = null
            removeElement('task_window')
        })
    }
    return el
}


// 17.12: the per cent of one phase (done is 100, running never shows
// 100 until it is over)
function phasePercent(phase) {
    const state = phase['state'] || 'waiting'
    if (state == 'done')
        return 100
    if (state == 'waiting')
        return 0
    if (phase['percent'] !== undefined && phase['percent'] !== null &&
            phase['percent'] !== '')
        return Math.min(99, Math.max(0, Number(phase['percent'])))
    const total = Number(phase['total'] || 0)
    if (total > 0) {
        const current = Math.min(Number(phase['current'] || 0), total)
        return Math.min(99, Math.floor(current * 100 / total))
    }
    const bytesTotal = Number(phase['bytesTotal'] || 0)
    if (bytesTotal > 0) {
        const bytes = Math.min(Number(phase['bytes'] || 0), bytesTotal)
        return Math.min(99, Math.floor(bytes * 100 / bytesTotal))
    }
    return 0
}


// 17.12: the numbers of one phase: counters, size, speed, the file it
// works on now and where the data comes from and goes to
function phaseNumbers(phase) {
    const parts = []
    const total = Number(phase['total'] || 0)
    const current = Number(phase['current'] || 0)
    if (total > 0)
        parts.push(sprintf('%d из %d', Math.min(current, total), total))
    const bytesTotal = Number(phase['bytesTotal'] || 0)
    const bytes = Number(phase['bytes'] || 0)
    if (bytesTotal > 0)
        parts.push(sprintf('%s из %s', formatSize(bytes),
                           formatSize(bytesTotal)))
    else if (bytes > 0)
        parts.push(formatSize(bytes))
    return parts.join(' \u00b7 ')
}


function phaseRoute(phase) {
    const from = phase['from'] || ''
    const to = phase['to'] || ''
    if (!from && !to)
        return ''
    return (from || '?') + ' \u2192 ' + (to || '?')
}


// One row of the list of the phases: the name, the per cent, the small
// bar, the numbers and the line of what is happening now
function buildPhaseRow(phase) {
    const row = document.createElement('div')
    row.className = 'task_phase'
    const head = document.createElement('div')
    head.className = 'task_phase_head'
    const name = document.createElement('span')
    name.className = 'task_phase_name'
    const pct = document.createElement('span')
    pct.className = 'task_phase_pct'
    head.appendChild(name)
    head.appendChild(pct)
    const barOuter = document.createElement('div')
    barOuter.className = 'progress_outer task_phase_bar'
    const bar = document.createElement('div')
    bar.className = 'progress_inner'
    barOuter.appendChild(bar)
    const numbers = document.createElement('div')
    numbers.className = 'task_phase_line'
    const text = document.createElement('div')
    text.className = 'task_phase_line task_phase_text'
    const file = document.createElement('div')
    file.className = 'task_phase_line task_phase_file'
    const route = document.createElement('div')
    route.className = 'task_phase_line task_phase_route'
    row.appendChild(head)
    row.appendChild(barOuter)
    row.appendChild(numbers)
    row.appendChild(text)
    row.appendChild(file)
    row.appendChild(route)
    row._parts = {'name': name, 'pct': pct, 'bar': bar,
                  'numbers': numbers, 'text': text, 'file': file,
                  'route': route}
    return row
}


function updatePhaseRow(row, phase) {
    const p = row._parts
    const level = Number(phase['level'] || 0)
    const state = phase['state'] || 'waiting'
    row.className = 'task_phase task_phase_' + state +
        (level > 0 ? ' task_phase_nested' : '')
    row.style.marginLeft = (level * 16) + 'px'
    p.name.textContent = phase['name'] || ''
    const pct = phasePercent(phase)
    p.pct.textContent = (state == 'done') ? '\u2713' :
        (state == 'waiting' ? '' : pct + '%')
    p.pct.className = 'task_phase_pct task_phase_pct_' + state
    p.bar.style.width = pct + '%'
    p.bar.className = 'progress_inner task_bar_' + state
    p.numbers.textContent = phaseNumbers(phase)
    p.numbers.style.display = p.numbers.textContent ? '' : 'none'
    p.text.textContent = phase['text'] || ''
    p.text.style.display = p.text.textContent ? '' : 'none'
    const fileName = phase['file'] || ''
    p.file.textContent = fileName ? 'сейчас: ' + fileName : ''
    p.file.style.display = fileName ? '' : 'none'
    const route = phaseRoute(phase)
    p.route.textContent = route
    p.route.style.display = route ? '' : 'none'
}


// The list of the phases is updated in place: the rows are built once
// (a rebuilt row is never noticed as a flicker)
function updatePhases(el, phases) {
    const box = el.querySelector('#task_window_phases')
    if (!box)
        return
    if (!box._rows)
        box._rows = []
    const rows = box._rows
    for (let i = 0; i < phases.length; i++) {
        if (!rows[i]) {
            rows[i] = buildPhaseRow(phases[i])
            box.appendChild(rows[i])
        }
        updatePhaseRow(rows[i], phases[i])
    }
    while (rows.length > phases.length) {
        const row = rows.pop()
        if (row.parentNode)
            row.parentNode.removeChild(row)
    }
    box.style.display = phases.length ? '' : 'none'
}


// The common numbers of the whole task: per cent, time passed and
// left, bytes of all the phases
function elapsedSeconds(task) {
    const started = Number(task['started'] || 0)
    if (!started)
        return 0
    const finished = Number(task['finished'] || 0)
    const end = finished ? finished : Date.now() / 1000
    return Math.max(end - started, 0)
}


// 12.13: the speed of the transfer (bytes per second) as the task moves
// the data: how many bytes the phases added since the previous poll,
// smoothed; "" while nothing moves (a task that is not running, the
// first poll, a phase without bytes)
function speedText(el, task) {
    const nowMs = Date.now()
    let bytes = 0
    for (let phase of (task['phases'] || []))
        bytes += Number(phase['bytes'] || 0)
    const prev = el._speed || null
    if (!prev || task['state'] != 'running') {
        el._speed = {'bytes': bytes, 'time': nowMs, 'value': 0}
        return ''
    }
    const dt = (nowMs - prev.time) / 1000
    if (dt < 0.5)
        return (prev.value > 0) ? formatSize(prev.value) + '/с' : ''
    const value = Math.max(bytes - prev.bytes, 0) / dt
    let smooth = value
    if (prev.value > 0 && value > 0)
        smooth = (prev.value + value) / 2
    el._speed = {'bytes': bytes, 'time': nowMs, 'value': smooth}
    return (smooth > 0) ? formatSize(smooth) + '/с' : ''
}


function overallText(el, task, percent) {
    const elapsed = elapsedSeconds(task)
    const parts = [percent + '%']
    const phases = task['phases'] || []
    let bytes = 0
    let bytesTotal = 0
    for (let phase of phases) {
        bytes += Number(phase['bytes'] || 0)
        bytesTotal += Number(phase['bytesTotal'] || 0)
    }
    if (bytesTotal > 0)
        parts.push(sprintf('%s из %s', formatSize(Math.min(bytes,
                                                            bytesTotal)),
                           formatSize(bytesTotal)))
    // 12.13: the speed of the transfer is at the top of the window
    const speed = speedText(el, task)
    if (speed)
        parts.push(speed)
    if (elapsed > 0) {
        parts.push('прошло ' + clockText(elapsed))
        // 17.12: the time left is an estimate by the per cent so far
        if (percent > 0 && percent < 100) {
            const left = elapsed * (100 - percent) / percent
            if (isFinite(left) && left >= 1)
                parts.push('осталось ~' + clockText(left))
        }
    }
    return parts.join(' \u00b7 ')
}


function updateWindow(task, canStop, finished=false) {
    let el = $$('task_window')
    if (!el)
        el = buildWindow()
    if (!el || !task)
        return
    setText(el, '#task_window_title',
            task['title'] || task['name'] || 'Операция')
    let stateLine = 'Состояние: ' + stateText(task['state']) +
        ' \u00b7 начало: ' + fmtDate(task['started'])
    if (finished)
        stateLine += ' \u00b7 длительность: ' +
                     clockText(elapsedSeconds(task))
    setText(el, '#task_window_state', stateLine)
    let percent = null
    if (task['percent'] !== undefined && task['percent'] !== null &&
            task['percent'] !== '')
        percent = Number(task['percent'])
    if (percent === null || isNaN(percent)) {
        const current = Number(task['current'] || 0)
        const total = Number(task['total'] || 0)
        percent = total > 0 ?
            Math.min(100, Math.floor(current / total * 100)) : 0
    }
    // 17.12: a task that still runs never reads 100%
    if (task['state'] == 'done')
        percent = 100
    else if (!finished && percent >= 100)
        percent = 99
    const bar = el.querySelector('#task_window_bar')
    if (bar)
        bar.style.width = Math.max(0, Math.min(100, percent)) + '%'
    setText(el, '#task_window_counts',
            overallText(el, task, percent))
    updatePhases(el, task['phases'] || [])
    // 17.12: the line of the message is shown only when it adds
    // something to the text of the phase that runs now
    const phases = task['phases'] || []
    let runningText = ''
    for (let i = phases.length - 1; i >= 0; i--) {
        if ((phases[i]['state'] || '') == 'running') {
            runningText = phases[i]['text'] || phases[i]['name'] || ''
            break
        }
    }
    // 17.15: a finished task has no running phase - the line of the
    // message must not repeat the name of the last one either
    if (!runningText && phases.length) {
        const lastPhase = phases[phases.length - 1]
        runningText = lastPhase['name'] || ''
    }
    const message = String(task['message'] || '')
    setText(el, '#task_window_message',
            message && message != runningText ? message : '')
    const warnings = (task['warnings'] || []).length
    setText(el, '#task_window_warnings',
            warnings ? 'Предупреждений: ' + warnings : '')
    let note = ''
    if (task['cancelling'])
        note = 'Останавливаю: текущий шаг завершается...'
    else if (task['client'] && task['remaining'])
        note = sprintf('Сайт откроется сам: не позднее чем через %d с',
                       Math.max(0, Number(task['remaining'] || 0)))
    else if (finished)
        note = (task['state'] == 'done') ?
            'Работа закончена — окно можно закрыть' : ''
    setText(el, '#task_window_note', note)
    const stop = el.querySelector('#task_window_stop')
    if (stop) {
        stop.style.display = (!finished && canStop && !task['cancelling']) ?
            '' : 'none'
        stop.textContent = 'Остановить'
    }
    // 17.15: the "Close" button of the report
    const close = el.querySelector('#task_window_close')
    if (close)
        close.style.display = finished ? '' : 'none'
    if (finished && task['error'])
        setText(el, '#task_window_message', String(task['error']))
}


function showMaintenance(task) {
    const tpl = ui.tplOpen('w_maintenance.html')
    tpl.assign(null)
    const title = (task && task['title']) ? task['title'] : ''
    let hint = 'Страница откроется сама, когда работы закончатся.'
    if (task && task['client'] && task['remaining']) {
        // 17.10: the client synchronization holds the site by a
        // heartbeat: the window tells when it opens at the latest
        hint = sprintf('Страница откроется сама: не позднее чем через ' +
                       '%d с', Math.max(0, Number(task['remaining'] || 0)))
    }
    tpl.assign('screen', {
        'title': escapeHtml(title || 'Технические работы'),
        'message': 'Идут технические работы — сайт временно недоступен. ' +
                   'Дождитесь, пожалуйста, их завершения.',
        'hint': escapeHtml(hint)})
    const holder = document.createElement('div')
    holder.innerHTML = tpl.result()
    const el = holder.firstElementChild
    if (el && !$$('maintenance_screen')) {
        document.body.appendChild(el)
        fitLayers()
    }
}


async function stopTask() {
    if (!ui)
        return
    const stop = $$('task_window_stop')
    if (stop) {
        stop.textContent = 'Остановка...'
        stop.classList.add('btn_disabled')
    }
    try {
        await ui.requestPost('/api/task/stop')
    } catch (err) {
        if (stop) {
            stop.textContent = 'Остановить'
            stop.classList.remove('btn_disabled')
        }
        return
    }
    pollNow()
}
