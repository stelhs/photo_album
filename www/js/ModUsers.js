import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { FolderPicker } from './FolderPicker.js'


const AUDIT_ACTIONS = [
    ['login', 'Вход'],
    ['loginFail', 'Неудачный вход'],
    ['folderCreate', 'Создание папки'],
    ['folderRename', 'Переименование папки'],
    ['folderMove', 'Перемещение папки'],
    ['folderDelete', 'Удаление папки'],
    ['folderPrivacy', 'Приватность папки'],
    ['folderShareEnable', 'Включение ссылки'],
    ['folderShareDisable', 'Отключение ссылки'],
    ['photoUpload', 'Загрузка фото'],
    ['photoDelete', 'Удаление фото'],
    ['photoCopy', 'Копирование фото'],
    ['photoMove', 'Перенос фото'],
    ['photoMeta', 'Метаданные фото'],
    ['photoPrivacy', 'Приватность фото'],
    ['userCreate', 'Создание пользователя'],
    ['userUpdate', 'Изменение пользователя'],
    ['userDelete', 'Удаление пользователя'],
    ['userPassword', 'Смена пароля'],
    ['userSuperprivate', 'Показ суперприватного'],
    ['userColumns', 'Колонки альбомов'],
    ['taskStart', 'Запуск задачи'],
    ['taskDone', 'Завершение задачи']
]

const AUDIT_LIMIT = 50


function auditActionTitle(action) {
    for (let row of AUDIT_ACTIONS) {
        if (row[0] == action)
            return row[1]
    }
    return action
}


function fmtIsoTime(iso) {
    if (!iso)
        return ''
    const d = new Date(iso)
    if (isNaN(d.getTime()))
        return String(iso)
    return fmtDate(d.getTime() / 1000)
}


/**
 * The "Users" page (#users): the user table for an administrator
 *  (create, edit, block, delete, password, rights) and the own
 *  password form for a regular user.
 */
export class ModUsers extends ModuleBase {
    constructor(ui) {
        super(ui, 'users', 'Пользователи')
        this.picker = new FolderPicker(ui)
        this.userInfo = null
        this.tab = 'users'
        this.users = null
        this.folderLabels = {}
        this.editId = null
        this.origName = ''
        this.origLogin = ''
        this.formOpen = false
        this.form = null
        this.message = null
        this.audit = {'entries': [], 'total': 0}
        this.auditLoaded = false
        this.auditFilters = {'userId': '', 'action': '', 'from': '',
                             'to': ''}
    }

    async html(args) {
        this.userInfo = this.ui.userInfo ||
                        await this.ui.obtainUserInfo()
        const tpl = this.ui.tplOpen('mod_users.html')
        tpl.assign(null)
        this.assignMessage(tpl)
        if (!this.userInfo['isAdmin']) {
            this.tab = 'users'
            this.assignPassword(tpl)
            return tpl.result()
        }
        if (!this.tab)
            this.tab = 'users'
        tpl.assign('admin_title')
        tpl.assign('superprivate', {
            'checked': this.userInfo['show_superprivate'] ?
                ' checked' : ''})
        tpl.assign('tabs', {
            'tab_users_class': this.tab == 'users' ? 'tab active' : 'tab',
            'tab_history_class': this.tab == 'history' ?
                'tab active' : 'tab',
            'tab_password_class': this.tab == 'password' ?
                'tab active' : 'tab'})
        if (this.tab == 'history')
            await this.assignHistory(tpl)
        else if (this.tab == 'password')
            this.assignPassword(tpl)
        else
            await this.assignUsers(tpl)
        return tpl.result()
    }

    setMessage(text, isError=false) {
        if (!text) {
            this.message = null
            return
        }
        this.message = {'text': String(text), 'isError': !!isError}
    }

    assignMessage(tpl) {
        if (!this.message)
            return
        const cls = this.message['isError'] ?
            'error_msg visible' : 'ok_msg visible'
        tpl.assign('message', {
            'message_class': cls,
            'message_text': escapeHtml(this.message['text'])})
    }

    assignPassword(tpl) {
        tpl.assign('password')
    }

    async loadUsers() {
        const resp = await this.ui.requestGet('/api/users')
        this.users = resp['users'] || []
        return this.users
    }

    async loadFolderLabels() {
        const foldersResp = await this.ui.requestGet('/api/folders')
        this.folderLabels = {}
        for (let row of (foldersResp['folders'] || [])) {
            this.folderLabels[row['path']] = '/' +
                (row['displayPath'] ? ' ' + row['displayPath'] : '')
        }
    }

    async assignUsers(tpl) {
        await this.loadUsers()
        await this.loadFolderLabels()
        if (this.formOpen)
            this.assignUserCard(tpl)
        else
            this.assignUsersList(tpl)
    }

    folderLabel(path) {
        if (!path)
            return '/'
        if (this.folderLabels && (path in this.folderLabels))
            return this.folderLabels[path]
        return '/' + path
    }

    assignUsersList(tpl) {
        tpl.assign('users_list')
        for (let row of this.users)
            tpl.assign('user_row', {'html': this.userRowHtml(row)})
    }

    userRowHtml(row) {
        const opts = row['options'] || {}
        const folders = opts['folders'] || []
        const foldersText = folders.length ?
            folders.map(p => this.folderLabel(p)).join(', ') : 'все'
        const status = row['is_enabled'] ? 'активен' : 'заблокирован'
        return this.ui.tplRender('w_user_row.html', null, {
            'id': escapeHtml(String(row['id'])),
            'name': escapeHtml(row['name']),
            'login': escapeHtml(row['login']),
            'status': escapeHtml(status),
            'folders': escapeHtml(foldersText)})
    }

    defaultForm() {
        return {'name': '', 'login': '', 'password': '',
                'isEnabled': true,
                'isAdmin': false, 'canViewPrivate': false,
                'readOnly': false, 'folders': []}
    }

    ensureForm() {
        if (!this.form)
            this.form = this.defaultForm()
        return this.form
    }

    assignUserCard(tpl) {
        const form = this.ensureForm()
        const editing = (this.editId !== null &&
                         this.editId !== undefined)
        tpl.assign('user_card', {
            'name': escapeHtml(form.name),
            'login': escapeHtml(form.login),
            'password': escapeHtml(form.password),
            'password_hint': editing ?
                ' (оставьте пустым, чтобы не менять)' :
                ' (оставьте пустым, чтобы сгенерировать)',
            'enabled_checked': form.isEnabled ? ' checked' : '',
            'admin_checked': form.isAdmin ? ' checked' : '',
            'private_checked': form.canViewPrivate ? ' checked' : '',
            'readonly_checked': form.readOnly ? ' checked' : ''})
        if (editing) {
            tpl.assign('card_title_edit', {
                'orig_name': escapeHtml(this.origName),
                'orig_login': escapeHtml(this.origLogin)})
            tpl.assign('delete_btn',
                       {'id': escapeHtml(String(form.id))})
        } else {
            tpl.assign('card_title_new')
        }
        for (let path of form.folders) {
            tpl.assign('folder_chip', {
                'label': escapeHtml(this.folderLabel(path)),
                'path': escapeHtml(path)})
        }
    }

    captureForm() {
        const form = this.ensureForm()
        const val = (id) => {
            const el = $$(id)
            return el ? el.value : null
        }
        const chk = (id) => {
            const el = $$(id)
            return el ? !!el.checked : null
        }
        let v = val('user_name_input')
        if (v !== null)
            form.name = v
        v = val('user_login_input')
        if (v !== null)
            form.login = v
        v = val('user_password_input')
        if (v !== null)
            form.password = v
        v = chk('user_enabled')
        if (v !== null)
            form.isEnabled = v
        v = chk('opt_is_admin')
        if (v !== null)
            form.isAdmin = v
        v = chk('opt_can_view_private')
        if (v !== null)
            form.canViewPrivate = v
        v = chk('opt_read_only')
        if (v !== null)
            form.readOnly = v
    }

    randomPassword() {
        const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz' +
                      '0123456789'
        let out = ''
        if (window.crypto && window.crypto.getRandomValues) {
            const arr = new Uint32Array(10)
            window.crypto.getRandomValues(arr)
            for (let i = 0; i < arr.length; i++)
                out += chars[arr[i] % chars.length]
            return out
        }
        for (let i = 0; i < 10; i++)
            out += chars[Math.floor(Math.random() * chars.length)]
        return out
    }

    async onPasswordGenerate() {
        this.captureForm()
        this.ensureForm().password = this.randomPassword()
        await this.ui.render()
    }

    async onFolderAdd() {
        this.captureForm()
        const res = await this.picker.open({
            'title': 'Выберите доступную папку',
            'selectedPath': '',
            'rootSelectable': false,
            'allowCreate': false})
        if (!res)
            return
        const form = this.ensureForm()
        if (res['path'] && form.folders.indexOf(res['path']) < 0)
            form.folders.push(res['path'])
        await this.ui.render()
    }

    async onFolderRemove(evData) {
        this.captureForm()
        const path = evData['path']
        const form = this.ensureForm()
        form.folders = form.folders.filter(x => x != path)
        await this.ui.render()
    }

    async onUserNew() {
        this.editId = null
        this.origName = ''
        this.origLogin = ''
        this.formOpen = true
        this.form = this.defaultForm()
        this.setMessage(null)
        await this.ui.render()
    }

    async onUserCancel() {
        this.editId = null
        this.origName = ''
        this.origLogin = ''
        this.formOpen = false
        this.form = null
        this.setMessage(null)
        await this.ui.render()
    }

    async onUserEdit(evData) {
        const id = evData['id']
        const user = (this.users || []).find(
            row => String(row['id']) == String(id))
        if (!user) {
            this.setMessage('Пользователь не найден', true)
            await this.ui.render()
            return
        }
        const opts = user['options'] || {}
        this.editId = user['id']
        this.origName = user['name'] || ''
        this.origLogin = user['login'] || ''
        this.formOpen = true
        this.form = {
            'id': user['id'],
            'name': user['name'] || '',
            'login': user['login'] || '',
            'password': '',
            'isEnabled': !!user['is_enabled'],
            'isAdmin': !!opts['is_admin'],
            'canViewPrivate': !!opts['can_view_private'],
            'readOnly': !!opts['read_only'],
            'folders': (opts['folders'] || []).slice()}
        this.setMessage(null)
        await this.ui.render()
    }

    async onUserSave() {
        this.captureForm()
        const form = this.ensureForm()
        const login = String(form.login || '').trim()
        if (!login) {
            this.setMessage('Введите логин', true)
            await this.ui.render()
            return
        }
        const options = {'is_admin': !!form.isAdmin,
                         'can_view_private': !!form.canViewPrivate,
                         'read_only': !!form.readOnly,
                         'folders': form.folders.slice()}
        try {
            if (this.editId === null || this.editId === undefined) {
                const resp = await this.ui.requestPost('/api/users', {
                    'name': form.name, 'login': login,
                    'password': form.password || '',
                    'is_enabled': !!form.isEnabled,
                    'options': options})
                let text = sprintf('Пользователь %s создан', login)
                if (resp['password']) {
                    text += sprintf('. Пароль: %s (сохраните его, ' +
                                    'больше он не будет показан)',
                                    resp['password'])
                }
                this.setMessage(text)
                this.editId = null
                this.formOpen = false
                this.form = null
            } else {
                const payload = {'id': this.editId,
                                 'name': form.name, 'login': login,
                                 'is_enabled': !!form.isEnabled,
                                 'options': options}
                if (form.password)
                    payload['password'] = form.password
                await this.ui.requestPost('/api/user/update', payload)
                this.setMessage('Пользователь сохранён')
                this.editId = null
                this.formOpen = false
                this.form = null
            }
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.setMessage(err.message || String(err), true)
        }
        this.origName = ''
        this.origLogin = ''
        await this.ui.render()
    }

    async onUserDelete(evData) {
        if (!this.users)
            await this.loadUsers()
        const id = evData['id']
        const user = (this.users || []).find(
            row => String(row['id']) == String(id))
        if (!user)
            return
        if (!confirm(sprintf('Удалить пользователя «%s» (%s)?',
                             user['login'], user['name'])))
            return
        try {
            await this.ui.requestPost('/api/user/delete',
                                      {'id': user['id']})
            this.setMessage('Пользователь удалён')
            this.editId = null
            this.formOpen = false
            this.form = null
            this.origName = ''
            this.origLogin = ''
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.setMessage(err.message || String(err), true)
        }
        await this.ui.render()
    }

    async onSuperprivateToggle() {
        const el = $$('show_superprivate')
        if (!el)
            return
        try {
            const resp = await this.ui.requestPost(
                '/api/user/superprivate', {'value': !!el.checked})
            if (resp['userInfo']) {
                this.ui.userInfo = resp['userInfo']
                this.userInfo = resp['userInfo']
            }
            this.auditLoaded = false
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.setMessage(err.message || String(err), true)
        }
        await this.ui.render()
    }

    async onPasswordChange() {
        const oldEl = $$('pwd_old')
        const newEl = $$('pwd_new')
        const repEl = $$('pwd_repeat')
        const oldPassword = oldEl ? oldEl.value : ''
        const newPassword = newEl ? newEl.value : ''
        const repeat = repEl ? repEl.value : ''
        if (!oldPassword || !newPassword) {
            this.setMessage('Введите старый и новый пароль', true)
            await this.ui.render()
            return
        }
        if (newPassword != repeat) {
            this.setMessage('Новый пароль и повтор не совпадают', true)
            await this.ui.render()
            return
        }
        try {
            const resp = await this.ui.requestPost('/api/user/password', {
                'oldPassword': oldPassword,
                'newPassword': newPassword})
            if (resp['userInfo']) {
                this.ui.userInfo = resp['userInfo']
                this.userInfo = resp['userInfo']
            }
            this.setMessage('Пароль изменён')
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            let msg = err.message || String(err)
            if (err instanceof Ui.NetworkError &&
                    err.errCode == 'userCredentialsErr') {
                msg = 'Неверный старый пароль'
            }
            this.setMessage(msg, true)
        }
        await this.ui.render()
    }

    async assignHistory(tpl) {
        if (!this.users)
            await this.loadUsers()
        if (!this.auditLoaded) {
            this.audit = await this.auditFetch(0)
            this.auditLoaded = true
        }
        tpl.assign('history')
        this.assignAuditFilters(tpl)
        this.assignAuditTable(tpl)
    }

    async auditFetch(offset) {
        const params = {'limit': AUDIT_LIMIT, 'offset': offset}
        const f = this.auditFilters
        if (f.userId)
            params['userId'] = f.userId
        if (f.action)
            params['action'] = f.action
        if (f.from)
            params['from'] = f.from + 'T00:00:00'
        if (f.to)
            params['to'] = f.to + 'T23:59:59'
        try {
            return await this.ui.requestGet('/api/audit', params)
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.setMessage(err.message || String(err), true)
            return {'entries': [], 'total': 0, 'limit': AUDIT_LIMIT,
                    'offset': offset}
        }
    }

    assignAuditFilters(tpl) {
        const f = this.auditFilters
        tpl.assign('audit_filters', {
            'from': escapeHtml(f.from),
            'to': escapeHtml(f.to)})
        for (let row of (this.users || [])) {
            tpl.assign('user_option', {
                'value': escapeHtml(String(row['id'])),
                'selected': String(row['id']) == f.userId ?
                    ' selected' : '',
                'title': escapeHtml(row['login'])})
        }
        for (let [value, title] of AUDIT_ACTIONS) {
            tpl.assign('action_option', {
                'value': escapeHtml(value),
                'selected': value == f.action ? ' selected' : '',
                'title': escapeHtml(title)})
        }
    }

    assignAuditTable(tpl) {
        const audit = this.audit || {'entries': [], 'total': 0}
        const entries = audit['entries'] || []
        tpl.assign('audit_table', {'total': audit['total'] || 0})
        if (!entries.length) {
            tpl.assign('audit_empty')
            return
        }
        tpl.assign('audit_entries')
        for (let row of entries)
            tpl.assign('audit_row', {'html': this.auditRowHtml(row)})
        if (entries.length < (audit['total'] || 0))
            tpl.assign('audit_more')
    }

    auditRowHtml(row) {
        const title = auditActionTitle(row['action'] || '')
        let details = row['details']
        if (details && typeof details === 'object')
            details = JSON.stringify(details)
        return this.ui.tplRender('w_audit_row.html', null, {
            'time': escapeHtml(fmtIsoTime(row['time'])),
            'login': escapeHtml(row['login'] || ''),
            'action': escapeHtml(title),
            'target': escapeHtml(row['target'] || ''),
            'details': escapeHtml(details || '')})
    }

    async onUsersTab(evData) {
        this.tab = evData['tab'] || 'users'
        this.editId = null
        this.origName = ''
        this.origLogin = ''
        this.formOpen = false
        this.form = null
        this.setMessage(null)
        if (this.tab == 'history')
            this.auditLoaded = false
        await this.ui.render()
    }

    async onAuditApply() {
        const val = (id) => {
            const el = $$(id)
            return el ? el.value.trim() : ''
        }
        this.auditFilters = {'userId': val('audit_user'),
                             'action': val('audit_action'),
                             'from': val('audit_from'),
                             'to': val('audit_to')}
        this.auditLoaded = false
        this.setMessage(null)
        await this.ui.render()
    }

    async onAuditReset() {
        this.auditFilters = {'userId': '', 'action': '', 'from': '',
                             'to': ''}
        this.auditLoaded = false
        this.setMessage(null)
        await this.ui.render()
    }

    async onAuditMore() {
        const offset = (this.audit['entries'] || []).length
        const more = await this.auditFetch(offset)
        this.audit['entries'] = (this.audit['entries'] || []).concat(
            more['entries'] || [])
        this.audit['total'] = more['total']
        await this.ui.render()
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'usersTab':
            return this.onUsersTab(evData)
        case 'superprivateToggle':
            return this.onSuperprivateToggle()
        case 'passwordGenerate':
            return this.onPasswordGenerate()
        case 'folderAdd':
            return this.onFolderAdd()
        case 'folderRemove':
            return this.onFolderRemove(evData)
        case 'userNew':
            return this.onUserNew()
        case 'userCancel':
            return this.onUserCancel()
        case 'userEdit':
            return this.onUserEdit(evData)
        case 'userSave':
            return this.onUserSave()
        case 'userDelete':
            return this.onUserDelete(evData)
        case 'passwordChange':
            return this.onPasswordChange()
        case 'auditApply':
            return this.onAuditApply()
        case 'auditReset':
            return this.onAuditReset()
        case 'auditMore':
            return this.onAuditMore()
        }
    }

    eventHandler(type, data) {}
}
