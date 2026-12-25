import { visualRect } from './InfoPanel.js'

// The blocking window of a long task (17.9): the actualization, the
// synchronization, restoring links and the archive check hold the
// storage, so the site is closed while one of them runs. The
// administrator who started the task gets the window with the progress
// and the "Stop" button on every page; everybody else gets the
// "maintenance" screen. The markup is in w_task_window.html and
// w_maintenance.html, the styles in ui.css (.task_window*).

const POLL_MS = 1500

let ui = null
let timer = null
let inflight = null
let wasMaintenance = false
let lastState = {}


// Start polling the light task state (Ui.init): the window must appear
// on any page, in any tab, as soon as a blocking task is running
export function startTaskWatch(owner) {
    ui = owner
    if (timer)
        clearInterval(timer)
    watchViewport()
    poll()
    timer = setInterval(poll, POLL_MS)
}


// The last polled task state: Ui.render() shows a different text on
// the maintenance page for the initiator of the task and for the rest
export function taskWindowState() {
    return lastState
}


// Poll at once and wait for the answer (Ui.render() needs the state of
// the running task to pick the text of the maintenance page)
export async function taskStateNow() {
    return await poll()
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


async function poll() {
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


async function pollOnce() {
    let data = null
    try {
        data = await ui.requestGet('/api/task')
    } catch (err) {
        return lastState
    }
    apply(data || {})
    return lastState
}


function apply(data) {
    const maintenance = !!data['maintenance']
    const task = data['task'] || null
    const mine = !!data['mine']
    lastState = {'maintenance': maintenance, 'mine': mine,
                 'title': (task && task['title']) || ''}
    const ended = wasMaintenance && !maintenance
    wasMaintenance = maintenance
    if (maintenance && mine) {
        removeElement('maintenance_screen')
        updateWindow(task, !!data['canStop'])
        return
    }
    if (maintenance) {
        removeElement('task_window')
        if (!$$('maintenance_screen'))
            showMaintenance(task)
        return
    }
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
// progress bar and the "Stop" button (a rebuilt button would lose the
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
    return el
}


function updateWindow(task, canStop) {
    let el = $$('task_window')
    if (!el)
        el = buildWindow()
    if (!el || !task)
        return
    setText(el, '#task_window_title',
            task['title'] || task['name'] || 'Операция')
    setText(el, '#task_window_state',
            'Состояние: ' + stateText(task['state']) + ' \u00b7 начало: ' +
            fmtDate(task['started']))
    const current = Number(task['current'] || 0)
    const total = task['total']
    const hasTotal = total !== null && total !== undefined && total !== ''
    const bar = el.querySelector('#task_window_bar')
    if (hasTotal) {
        const totalNum = Number(total)
        const pct = totalNum > 0 ?
            Math.min(100, Math.floor(current / totalNum * 100)) : 0
        if (bar)
            bar.style.width = pct + '%'
        setText(el, '#task_window_counts',
                pct + '% \u00b7 сделано ' + current + ' из ' + totalNum +
                ' \u00b7 осталось ' + Math.max(totalNum - current, 0))
    } else {
        if (bar)
            bar.style.width = '0%'
        setText(el, '#task_window_counts', 'Обработано: ' + current)
    }
    setText(el, '#task_window_message', task['message'] || '')
    const warnings = (task['warnings'] || []).length
    setText(el, '#task_window_warnings',
            warnings ? 'Предупреждений: ' + warnings : '')
    setText(el, '#task_window_note',
            task['cancelling'] ?
            'Останавливаю: текущий шаг завершается...' : '')
    const stop = el.querySelector('#task_window_stop')
    if (stop) {
        stop.style.display = (canStop && !task['cancelling']) ? '' : 'none'
        stop.textContent = 'Остановить'
    }
}


function showMaintenance(task) {
    const tpl = ui.tplOpen('w_maintenance.html')
    tpl.assign(null)
    const title = (task && task['title']) ? task['title'] : ''
    tpl.assign('screen', {
        'title': escapeHtml(title || 'Технические работы'),
        'message': 'Идут технические работы — сайт временно недоступен. ' +
                   'Дождитесь, пожалуйста, их завершения.',
        'hint': 'Страница откроется сама, когда работы закончатся.'})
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
    poll()
}
