import { StrontiumTpl } from './StrontiumTpl.js'
import { ModuleBase } from './ModuleBase.js'
import { ModLogin } from './ModLogin.js'
import { ModAlbumTree } from './ModAlbumTree.js'
import { ModFolder } from './ModFolder.js'
import { ModAll } from './ModAll.js'
import { ModSearch } from './ModSearch.js'
import { ModRecent } from './ModRecent.js'
import { ModStatus } from './ModStatus.js'
import { ModUsers } from './ModUsers.js'
import { Uploader } from './Uploader.js'
import { PhotoCard } from './PhotoCard.js'
import { ThumbQueue } from './ThumbQueue.js'
import { startTaskWatch, taskStateNow, taskWindowState }
    from './TaskWindow.js'
import { busyEnd, busyStart } from './Busy.js'

// 17.9: the text shown on the page while a long task closes the site
// (17.21: the administrator who runs the task sees its name and the
// window, everybody else only learns that the site is unavailable for a
// short while)
function maintenanceText() {
    const state = taskWindowState()
    if (state.mine)
        return 'Идёт «' + (state.title || 'операция') +
               '» — сайт закрыт до конца операции'
    return 'Сайт временно недоступен. Подождите, пожалуйста, сайт ' +
           'будет доступен чуть позже.'
}


/**
 * The core object of the SPA: the routes by hash, the page render,
 *  the requests (requestGet/requestPost/requestDelete, CSRF), the
 *  notifications, the upload entry points, the clipboard helpers.
 */
export class Ui {
    static Error = class extends Error {}
    static ModuleNotRegistred = class extends Ui.Error {}
    static AuthError = class extends Ui.Error {}
    static NetworkError = class extends Ui.Error {
        constructor(msg, errCode=null) {
            super(msg);
            this.errCode = errCode;
        }
    }

    // 13.4.1: how long the silence of the connection is waited out
    // while a file is on its way to the server (ms): then the upload
    // is aborted as a network failure and the file is sent again
    static STALL_MS = 45000

    // 24.10: how long a request may take before the spinner appears
    // (ms): a fast answer never flashes it
    static BUSY_DELAY = 250

    // 11.20: how long the status line of the top bar stays (ms): what
    // has just been copied or moved, then it goes away by itself
    static TOP_STATUS_MS = 20000

    constructor() {
        this.templates = {}
        this.divMainContent = $$('mainContent')
        this.userInfo = null
        this.topStatusText = ''
        this.topStatusUntil = 0
        this.topStatusTimer = null
        // 17.9: bumped on a login and on a logout: the answers of the
        // requests made before it belong to the previous user
        this.authSeq = 0
        this.config = {}
        this.modules = [new ModLogin(this), new ModAlbumTree(this),
                        new ModFolder(this), new ModAll(this),
                        new ModSearch(this), new ModRecent(this),
                        new ModStatus(this), new ModUsers(this)]
        this.uploader = new Uploader(this)
        // 11.9: the modal card of one photo (the pencil of a tile and
        // the pencil of the viewer)
        this.photoCard = new PhotoCard(this)
    }

    async init() {
        await this.obtainSetup();
        window.addEventListener('hashchange', () => this.render())
        // 17.9: the blocking window of the running task on every page
        startTaskWatch(this)
        this.render()
    }

    urlParse() {
        let url = window.location.hash
        if (url.startsWith('#'))
            url = url.slice(1)

        let [moduleName, queryString] = url.split('?')
        const args = {}

        if (queryString) {
            const urlParams = new URLSearchParams(queryString)
            for (const [key, value] of urlParams.entries())
                args[key] = value
        }

        if (!moduleName)
            moduleName = "album_tree"

        if (moduleName == "album_list" || moduleName == "tree") {
            moduleName = "album_tree"
            try {
                history.replaceState(null, "", "#album_tree")
            } catch (err) {}
        }

        let mod = null
        try {
            mod = this.moduleByName(moduleName)
        } catch (err) {
            switch(true) {
            case err instanceof Ui.ModuleNotRegistred:
                break;
            default: throw err;
            }
        }

        return [mod, args]
    }

    // The "+Media" button in the top bar works from any section: in a
    // folder into that folder, in "Albums" and other sections into a
    // folder named by today date (6.5)
    // 7.4: the upload always makes a new folder inside this path
    // (its name is typed in the upload window or is the date and time)
    uploadTarget() {
        const [module, args] = this.urlParse()
        let path = ''
        if (module && (module.name() == 'folder' ||
                       module.name() == 'album_tree'))
            path = args['path'] || ''
        let pathText = 'Альбомы'
        if (path)
            pathText += ' / ' + path
        // 13.4.6: the folder of the upload is made by the uploader
        // itself (one folder, before the first file)
        return {'path': path, 'pathText': pathText}
    }

    uploadShow() {
        this.uploader.open(this.uploadTarget())
    }

    // The icon button next to a share link: copies the field text
    // to the clipboard and highlights the button for a second
    async copyShareLink(elId, btn=null) {
        const el = $$(elId)
        if (!el)
            return
        const text = (el.textContent || '').trim()
        if (!text)
            return
        let ok = true
        try {
            await copyToClipboard(text)
        } catch (err) {
            ok = false
        }
        if (!btn)
            return
        btn.classList.remove('copied', 'copy_failed')
        btn.classList.add(ok ? 'copied' : 'copy_failed')
        if (btn.copyTimer)
            clearTimeout(btn.copyTimer)
        btn.copyTimer = setTimeout(() => {
            btn.classList.remove('copied', 'copy_failed')
        }, 1500)
    }

    // 24.10: a page change on a slow network: the spinner is on the
    // screen while the new page is on its way
    async render(retried=false) {
        const seq = (this.renderSeq = (this.renderSeq || 0) + 1)
        busyStart(this, Ui.BUSY_DELAY)
        try {
            await this.renderPage(seq, retried)
        } finally {
            busyEnd()
        }
    }

    // 24.11: the page was asked for without a login (a link to a photo
    // opened in a new browser): the login form comes first, and after
    // the login the user gets that very address (Ui.loginReturn)
    redirectLogin() {
        const hash = String(window.location.hash || '')
        const target = hash.replace(/^#/, '')
        if (target && target != 'login' && !target.startsWith('login?'))
            this.loginReturn = target
        this.redirect('login', true)
    }

    // 24.11: where to go after the login: the page that was asked for
    // before it, or the albums
    loginTarget() {
        const target = this.loginReturn || ''
        this.loginReturn = ''
        return target || 'album_tree'
    }

    // 24.10: a page is put on the screen only when it is the page of the
    // last render: the slow answer of an old click does not replace the
    // page the user asked for later
    contentSetPage(seq, html) {
        if (seq != this.renderSeq)
            return false
        this.contentSet(html)
        // 11.20: the top bar is drawn again with the page: the status
        // line of what has happened lately comes back into it
        this.topStatusApply()
        return true
    }

    // 11.20: the status line of the top bar (the owner's requirement):
    // the news of what has just happened (copied / moved N objects)
    // instead of a browser alert with the OK button; the line is next to
    // the page title and goes away by itself after TOP_STATUS_MS
    topStatus(text) {
        const msg = String(text === null || text === undefined ?
                           '' : text).trim()
        if (!msg)
            return
        this.topStatusText = msg
        this.topStatusUntil = Date.now() + Ui.TOP_STATUS_MS
        clearTimeout(this.topStatusTimer)
        this.topStatusTimer = setTimeout(() => {
            this.topStatusText = ''
            this.topStatusApply()
        }, Ui.TOP_STATUS_MS)
        this.topStatusApply()
    }

    // 11.20: puts the current status line into the top bar (nothing when
    // there is no news or the time of the line is over)
    topStatusApply() {
        const el = $$('topbar_status')
        if (!el)
            return
        const text = (this.topStatusText &&
                      Date.now() < this.topStatusUntil) ?
            this.topStatusText : ''
        el.textContent = text
    }

    async renderPage(seq, retried=false) {
        // 21.3: the page is being changed: the thumbnails of the old
        // one let their connections go, so the request of the new page
        // does not wait behind the pictures
        ThumbQueue.cancel()
        const [module, args] = this.urlParse()
        this.currentArgs = args
        const tpl = this.tplOpen('body.html')

        if (!module) {
            tpl.assign('page_404')
            this.contentSetPage(seq, tpl.result())
            return
        }

        try {
            if (module.name() == 'login') {
                const html = await module.html(args)
                tpl.assign('page', {'topbar_title': 'Фотоальбом'})
                tpl.assign('module_html', {'html': html})
                this.contentSetPage(seq, tpl.result())
                return
            }

            if (!this.userInfo)
                this.userInfo = await this.obtainUserInfo()

            const html = await module.html(args)
            tpl.assign('page',
                       {'topbar_title': escapeHtml(module.menuName() || '')})
            tpl.assign('logout_btn',
                       {'user_name': escapeHtml(this.userInfo.name)})
            tpl.assign('module_html', {'html': html})
            this.contentSetPage(seq, tpl.result())
        } catch (err) {
            switch(true) {
            case err instanceof Ui.AuthError:
                this.userInfo = null
                this.redirectLogin()
                break;
            case err instanceof Ui.NetworkError &&
                    err.errCode == 'maintenance': {
                // 17.9: the site is closed while a task runs; the task
                // window (or the maintenance screen) covers the page
                const state = await taskStateNow()
                if (!state.maintenance && !retried) {
                    // the task ended while the page was loading
                    return await this.renderPage(seq, true)
                }
                tpl.assign('page_maintenance',
                           {'message': escapeHtml(maintenanceText())})
                this.contentSetPage(seq, tpl.result())
                return
            }
            case err instanceof Ui.Error:
            case err instanceof ModuleBase.Error:
                tpl.assign('page_500', {'msg': escapeHtml(err)})
                this.contentSetPage(seq, tpl.result())
                return
            default:
                throw err;
            }
        }
    }

    moduleByName(name) {
        for (var mod of this.modules) {
            if (mod.name() == name)
                return mod
        }
        throw new Ui.ModuleNotRegistred(
            sprintf("Module %s is not registred", name))
    }

    async pushUiEvent(evType, evData={}, moduleName=null) {
        if (moduleName) {
            let mod = this.moduleByName(moduleName)
            return mod.uiEventHandler(evType, evData)
        }
        let [module, args] = this.urlParse()
        module.uiEventHandler(evType, evData, args)
    }

    // 24.10: every request of the site goes through here: while it is
    // on its way (a slow mobile link) the spinner tells that the click
    // went through
    // quiet: a background request of the page (the long-poll of the
    // task state, the poll of the "Status" page): it must not show the
    // spinner - it is not a click of the user
    async request(url, opts={}, quiet=false) {
        if (quiet)
            return await this.requestRaw(url, opts)
        busyStart(this, Ui.BUSY_DELAY)
        try {
            return await this.requestRaw(url, opts)
        } finally {
            busyEnd()
        }
    }

    async requestRaw(url, opts={}) {
        let resp = null
        try {
            resp = await fetch(url, opts)
        } catch (err) {
            // 21.5.6: the server drops an idle keep-alive connection after
            // two minutes; the browser may pick that very connection for
            // the next request and the fetch fails at once. One more try
            // on a fresh connection is cheap and keeps the page alive
            await new Promise((resolve) => setTimeout(resolve, 200))
            try {
                resp = await fetch(url, opts)
            } catch (err2) {
                throw new Ui.NetworkError(sprintf("Can't fetch %s", url))
            }
        }

        let data = null
        try {
            data = await resp.json()
        } catch (err) {
            throw new Ui.NetworkError(
                sprintf('%s request error: %s', url, resp.statusText))
        }

        if (!('status' in data))
            throw new Ui.NetworkError("field 'status' is absent")

        if (data['status'] != 'ok') {
            let reason = 'unknown'
            let errCode = ''
            if ('reason' in data)
                reason = data['reason']
            if ('errCode' in data)
                errCode = data['errCode']
            if (errCode == "authErr")
                throw new Ui.AuthError("Autentification error")
            throw new Ui.NetworkError(sprintf("error responce: %s", reason),
                                      errCode)
        }
        return data
    }

    async requestGet(url, params={}, quiet=false) {
        if (Object.keys(params).length) {
            const urlParams = new URLSearchParams(params)
            url += sprintf("?%s", urlParams)
        }
        return this.request(url, {credentials: 'same-origin'}, quiet)
    }

    async requestPost(url, params={}, quiet=false) {
        return this.request(url, {method: 'POST',
                                  credentials: 'same-origin',
                                  headers: {'Content-Type': 'application/json',
                                            'X-Requested-With':
                                                'XMLHttpRequest'},
                                  body: JSON.stringify(params)}, quiet)
    }

    async requestDelete(url, params={}, quiet=false) {
        let query = ''
        if (Object.keys(params).length) {
            const urlParams = new URLSearchParams(params)
            query = sprintf("?%s", urlParams)
        }
        return this.request(url + query,
                            {method: 'DELETE', credentials: 'same-origin',
                             headers: {'X-Requested-With':
                                           'XMLHttpRequest'}})
    }

    // upload photo by raw body (not multipart). Progress is available
    // because fetch doesn't report upload progress, XMLHttpRequest does.
    // control - an optional object: abort() is put into it, so the
    // upload can be interrupted (the "Cancel" button); stallMs - how
    // long the silence of the connection is waited out before the
    // upload is aborted as a network failure (the Uploader sends the
    // file again)
    uploadPhoto(url, file, onProgress, control=null) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest()
            xhr.open('POST', url, true)
            xhr.withCredentials = true
            let stalled = false
            let stallTimer = null
            const clearStall = () => {
                if (stallTimer) {
                    clearTimeout(stallTimer)
                    stallTimer = null
                }
            }
            const touchStall = () => {
                const limit = control && control.stallMs !== undefined ?
                    Number(control.stallMs) : Ui.STALL_MS
                if (!limit)
                    return
                clearStall()
                stallTimer = setTimeout(() => {
                    stalled = true
                    try { xhr.abort() } catch (err) {}
                }, limit)
            }
            if (control) {
                control.abort = () => {
                    clearStall()
                    try { xhr.abort() } catch (err) {}
                }
            }
            xhr.setRequestHeader('Content-Type',
                                 file.type || 'application/octet-stream')
            xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest')
            if (xhr.upload) {
                // the silence is watched only while the bytes are on
                // their way: after the body is sent the server may
                // work on the file for a long time
                xhr.upload.onloadstart = () => touchStall()
                xhr.upload.onprogress = (e) => {
                    touchStall()
                    if (onProgress && e.lengthComputable)
                        onProgress(e.loaded / e.total, e.loaded, e.total)
                }
                xhr.upload.onload = () => clearStall()
            }
            xhr.onload = () => {
                clearStall()
                let data = null
                try {
                    data = JSON.parse(xhr.responseText)
                } catch (err) {
                    let text = ''
                    try {
                        text = String(xhr.responseText || '').slice(0, 200)
                    } catch (e) {}
                    reject(new Ui.NetworkError(sprintf(
                        'ошибка загрузки: %s %s', xhr.status,
                        text || xhr.statusText), 'protocol'))
                    return
                }
                if (data['status'] == 'ok') {
                    resolve(data)
                    return
                }
                const errCode = data['errCode'] || ''
                const reason = data['reason'] || 'unknown error'
                if (errCode == 'authErr')
                    reject(new Ui.AuthError(reason))
                else
                    reject(new Ui.NetworkError(reason, errCode))
            }
            xhr.onerror = () => {
                clearStall()
                reject(new Ui.NetworkError(
                    'ошибка сети при загрузке (сервер закрыл соединение)',
                    'network'))
            }
            xhr.onabort = () => {
                clearStall()
                if (stalled)
                    reject(new Ui.NetworkError(
                        'связь с сервером прервалась', 'network'))
                else
                    reject(new Ui.NetworkError('загрузка отменена',
                                                'aborted'))
            }
            xhr.send(file)
        })
    }

    // 21.5: the setup carries the version of the templates and the user
    // of the request. The client remembers the templates of that version
    // in localStorage and sends the version back: a repeated page load
    // gets a tiny answer (config + user) instead of 85 KB of templates.
    // The user comes with the setup, so the first page needs one request
    // instead of two (/api/user is asked only when it is absent).
    async obtainSetup() {
        while (1) {
            try {
                const stored = Ui.templateStoreLoad()
                const params = {}
                if (stored && stored['version'])
                    params['v'] = stored['version']
                const resp = await this.requestGet('/api/setup', params)
                if (resp['templates']) {
                    this.templates = resp['templates']
                    if (resp['version']) {
                        Ui.templateStoreSave(resp['version'],
                                             resp['templates'])
                    }
                } else if (stored) {
                    this.templates = stored['templates'] || {}
                }
                if (resp['version'] && resp['templates'])
                    this.templatesVersion = resp['version']
                this.config = resp['config'] || {}
                // 11.13: the public name of the site for the links the
                // pages copy (web_public_url of http_server.conf)
                if (typeof setSiteUrl === 'function')
                    setSiteUrl(this.config['publicUrl'])
                if (resp['userInfo'])
                    this.userInfo = resp['userInfo']
                if (Object.keys(this.templates || {}).length == 0)
                    throw new Ui.NetworkError('templates are absent')
                return
            } catch (err) {
                switch(true) {
                case err instanceof Ui.NetworkError:
                    console.error(sprintf("Can't obtain configs: %s", err))
                    await sleep(1000)
                    continue;
                default:
                    throw err;
                }
            }
        }
    }

    // The templates of the previous visit (21.5): version and texts
    static templateStoreLoad() {
        try {
            const raw = window.localStorage.getItem('pa_templates')
            if (!raw)
                return null
            const data = JSON.parse(raw)
            if (!data || !data['version'] || !data['templates'])
                return null
            return data
        } catch (err) {
            return null
        }
    }

    static templateStoreSave(version, templates) {
        try {
            window.localStorage.setItem('pa_templates', JSON.stringify({
                'version': version, 'templates': templates}))
        } catch (err) {
            // private mode or a full storage: the templates are simply
            // fetched again on the next load
        }
    }

    async obtainUserInfo() {
        const resp = await this.requestGet('/api/user')
        return resp['userInfo']
    }

    // replace: the new address takes the place of the current one in the
    // history (after a login the Back button must not return to the
    // login form)
    redirect(url, replace=false) {
        const link = "#" + url
        if (replace) {
            try {
                window.location.replace(link)
                return
            } catch (err) {}
        }
        window.location.hash = link
    }

    contentSet(html) {
        this.divMainContent.innerHTML = html
        this.topbarBind()
        // 21.3: the thumbnails of the page are loaded by the queue
        ThumbQueue.attach(this.divMainContent)
    }

    topbarBind() {
        const input = $$('top_search_input')
        if (!input)
            return
        const [module, args] = this.urlParse()
        if (module && module.name() == 'search')
            input.value = args['q'] || ''
        input.addEventListener('keydown', (e) => {
            if (e.key == 'Enter') {
                e.preventDefault()
                this.searchSubmit()
            }
        })
    }

    searchSubmit() {
        const input = $$('top_search_input')
        const q = input ? input.value.trim() : ''
        const link = q ? mklink('search', {'q': q}) : mklink('search')
        if (window.location.hash == link)
            this.render()
        else
            window.location.hash = link
    }

    tplOpen(fName, marks={}) {
        if (!(fName in this.templates))
            throw new Ui.Error(sprintf('Template %s is not defined', fName))
        return new StrontiumTpl(this.templates[fName], marks)
    }

    // Render a template or one of its blocks straight away (for small
    // fragments, e.g. one table row or one card)
    // Size in binary units (12.2) - see formatSize in common.js
    formatSize(bytes) {
        return formatSize(bytes)
    }

    tplRender(fName, block=null, data={}) {
        const tpl = this.tplOpen(fName)
        tpl.assign(null)
        if (block)
            tpl.assign(block, data)
        else
            tpl.assign(null, data)
        return tpl.result()
    }
}


// 17.21: the main page (index.html) has #mainContent and starts the
// whole SPA here; the public share page (share.html, /s/<token>) only
// imports the modules it needs (Ui.js gets into its graph through
// Archives_UI.js) and runs its own Share object - it must not start the
// task watch nor show the maintenance screen while the storage is
// actualized or synchronized
if ($$('mainContent')) {
    window.addEventListener('load', ()=>{
        const ui = new Ui()
        window.ui = ui
        ui.init()
    })
}
