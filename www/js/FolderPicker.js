// Hierarchical folder picker widget (9.2.1). Opens as a modal dialog,
// lets user expand/collapse folders, select one, create a new subfolder
// inside the selected one and confirm or cancel.
export class FolderPicker {
    static Error = class extends Error {}

    constructor(ui) {
        this.ui = ui
        this.overlay = null
        this.folders = []
        this.selectedPath = ''
        this.expanded = new Set()
        this.excluded = []
        this.rootSelectable = false
        this.title = 'Выбор папки'
        this.allowCreate = true
        this.errorText = ''
        this.resolveFn = null
    }

    open(opts={}) {
        if (this.overlay)
            this.finish(null)
        this.title = opts['title'] || 'Выбор папки'
        this.selectedPath = opts['selectedPath'] || ''
        this.excluded = (opts['excludePaths'] || []).filter(x => x)
        this.rootSelectable = !!opts['rootSelectable']
        this.allowCreate = opts['allowCreate'] !== false
        this.errorText = ''
        this.folders = []
        this.expanded = new Set([''])
        this.buildOverlay()
        this.render()
        return new Promise((resolve) => {
            this.resolveFn = resolve
            this.load()
        })
    }

    buildOverlay() {
        const overlay = document.createElement('div')
        overlay.className = 'modal_overlay'
        overlay.id = 'folder_picker_overlay'
        const html = [
            '<div class="modal_box">',
            '  <div class="modal_title" id="fp_title"></div>',
            '  <div class="fp_selected" id="fp_selected"></div>',
            '  <div class="fp_tree" id="fp_tree"></div>',
            '  <div class="error_msg" id="fp_error"></div>',
            '  <div class="toolbar fp_actions">',
            '    <a class="btn btn_small btn_gray" id="fp_new">' +
            '+ Новая папка</a>',
            '    <a class="btn btn_small" id="fp_ok">Выбрать</a>',
            '    <a class="btn btn_small btn_gray" id="fp_cancel">Отмена</a>',
            '  </div>',
            '</div>'].join('\n')
        overlay.innerHTML = html
        document.body.appendChild(overlay)
        this.overlay = overlay
        overlay.querySelector('#fp_new').addEventListener(
            'click', () => this.onCreate())
        overlay.querySelector('#fp_ok').addEventListener(
            'click', () => this.onOk())
        overlay.querySelector('#fp_cancel').addEventListener(
            'click', () => this.finish(null))
    }

    async load() {
        try {
            const resp = await this.ui.requestGet('/api/folders')
            this.folders = resp['folders'] || []
        } catch (err) {
            this.folders = []
            this.errorText = err.message || String(err)
        }
        this.expanded = new Set([''])
        let p = this.selectedPath
        if (p) {
            this.expanded.add(p)
            while (p.includes('/')) {
                p = p.slice(0, p.lastIndexOf('/'))
                this.expanded.add(p)
            }
        }
        this.render()
    }

    displayPathOf(path) {
        if (!path)
            return '/'
        const row = this.folders.find(f => f['path'] == path)
        if (row && row['displayPath'])
            return row['displayPath']
        return path
    }

    isExcluded(path) {
        for (let excl of this.excluded) {
            if (path == excl || path.startsWith(excl + '/'))
                return true
        }
        return false
    }

    visibleChildren(path) {
        return this.folders
            .filter(f => (f['parentPath'] || '') == path &&
                !this.isExcluded(f['path']))
            .sort((a, b) => String(a['name']).toLowerCase()
                .localeCompare(String(b['name']).toLowerCase()))
    }

    hasChildren(path) {
        return this.visibleChildren(path).length > 0
    }

    nodeHtml(path, name, depth) {
        const children = this.visibleChildren(path)
        const hasChildren = children.length > 0
        const isExpanded = this.expanded.has(path)
        const isSelected = (path === '') ?
            (this.rootSelectable && this.selectedPath === '') :
            (this.selectedPath === path)
        let html = '<div class="fp_node">'
        html += '<div class="fp_node_row' + (isSelected ? ' selected' : '') +
                (path === '' ? ' fp_root' : '') + '" data-path="' +
                escapeHtml(path) + '" style="padding-left: ' +
                (depth * 18 + 8) + 'px">'
        html += '<span class="fp_toggle">' +
                (hasChildren ? (isExpanded ? '-' : '+') : '&#183;') + '</span>'
        html += '<span class="fp_name">' + escapeHtml(name) + '</span>'
        html += '<span class="fp_check">' +
                (isSelected ? '&#10003;' : '') + '</span>'
        html += '</div>'
        if (hasChildren && isExpanded) {
            for (let child of children)
                html += this.nodeHtml(child['path'], child['name'], depth + 1)
        }
        html += '</div>'
        return html
    }

    render() {
        if (!this.overlay)
            return
        const titleEl = this.overlay.querySelector('#fp_title')
        titleEl.textContent = this.title
        const selectedEl = this.overlay.querySelector('#fp_selected')
        let selectedText
        if (this.selectedPath)
            selectedText = 'Выбрано: ' + this.displayPathOf(this.selectedPath)
        else if (this.rootSelectable)
            selectedText = 'Выбрано: /'
        else
            selectedText = 'Папка не выбрана'
        selectedEl.textContent = selectedText

        const tree = this.overlay.querySelector('#fp_tree')
        tree.innerHTML = this.nodeHtml('', 'Все папки', 0)
        const rows = tree.querySelectorAll('.fp_node_row')
        for (let row of rows) {
            row.addEventListener('click', (e) => {
                const target = e.target
                if (target && target.classList &&
                        target.classList.contains('fp_toggle')) {
                    e.stopPropagation()
                    this.toggleExpand(row.dataset.path)
                    return
                }
                this.onNodeClick(row.dataset.path)
            })
        }

        const errEl = this.overlay.querySelector('#fp_error')
        errEl.textContent = this.errorText
        errEl.className = this.errorText ? 'error_msg visible' : 'error_msg'
        const newBtn = this.overlay.querySelector('#fp_new')
        newBtn.style.display = this.allowCreate ? '' : 'none'
    }

    toggleExpand(path) {
        if (this.expanded.has(path))
            this.expanded.delete(path)
        else
            this.expanded.add(path)
        this.render()
    }

    onNodeClick(path) {
        if (path === '') {
            if (!this.rootSelectable || this.selectedPath === '') {
                this.toggleExpand('')
                return
            }
            this.selectedPath = ''
            this.errorText = ''
            this.expanded.add('')
            this.render()
            return
        }
        const wasSelected = this.selectedPath === path
        this.selectedPath = path
        this.errorText = ''
        if (this.hasChildren(path)) {
            if (wasSelected) {
                this.toggleExpand(path)
                return
            }
            this.expanded.add(path)
        }
        this.render()
    }

    async onCreate() {
        const name = prompt('Название новой папки')
        if (name === null || !name.trim())
            return
        try {
            const resp = await this.ui.requestPost('/api/folder', {
                'parentPath': this.selectedPath, 'name': name.trim()})
            const rows = await this.ui.requestGet('/api/folders')
            this.folders = rows['folders'] || []
            this.selectedPath = resp['path']
            this.errorText = ''
            this.expanded.add('')
            let p = this.selectedPath
            this.expanded.add(p)
            while (p.includes('/')) {
                p = p.slice(0, p.lastIndexOf('/'))
                this.expanded.add(p)
            }
        } catch (err) {
            if (err instanceof this.ui.constructor.AuthError)
                throw err
            this.errorText = err.message || String(err)
        }
        this.render()
    }

    onOk() {
        if (!this.rootSelectable && !this.selectedPath) {
            this.errorText = 'Выберите папку'
            this.render()
            return
        }
        const display = this.selectedPath ?
            this.displayPathOf(this.selectedPath) : '/'
        this.finish({'path': this.selectedPath, 'displayPath': display})
    }

    finish(result) {
        if (this.overlay) {
            this.overlay.remove()
            this.overlay = null
        }
        const resolve = this.resolveFn
        this.resolveFn = null
        if (resolve)
            resolve(result)
    }
}
