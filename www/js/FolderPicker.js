// Hierarchical folder picker widget (9.2.1). Opens as a modal dialog,
// lets user expand/collapse folders, select one, create a new subfolder
// inside the selected one and confirm or cancel.
// The dialog and tree node markup lives in folder_picker.html and
// w_picker_node.html.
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
        // 11.9: above a modal window (the photo card) it was opened from
        this.overModal = !!opts['overModal']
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
        overlay.className = this.overModal ?
            'modal_overlay fp_over_modal' : 'modal_overlay'
        overlay.id = 'folder_picker_overlay'
        document.body.appendChild(overlay)
        this.overlay = overlay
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
        let toggle = '\u00b7'
        if (hasChildren)
            toggle = isExpanded ? '-' : '+'
        const tpl = this.ui.tplOpen('w_picker_node.html')
        tpl.assign(null, {
            'selected_cls': isSelected ? ' selected' : '',
            'root_cls': path === '' ? ' fp_root' : '',
            'path': escapeHtml(path),
            'padding': depth * 18 + 8,
            'toggle': toggle,
            'name': escapeHtml(name),
            'check': isSelected ? '\u2713' : ''})
        let childrenHtml = ''
        if (hasChildren && isExpanded) {
            for (let child of children) {
                childrenHtml += this.nodeHtml(child['path'], child['name'],
                                              depth + 1)
            }
        }
        tpl.assign('children', {'children_html': childrenHtml})
        return tpl.result()
    }

    render() {
        if (!this.overlay)
            return
        let selectedText
        if (this.selectedPath)
            selectedText = 'Выбрано: ' + this.displayPathOf(this.selectedPath)
        else if (this.rootSelectable)
            selectedText = 'Выбрано: /'
        else
            selectedText = 'Папка не выбрана'

        const tpl = this.ui.tplOpen('folder_picker.html')
        tpl.assign(null, {
            'title': escapeHtml(this.title),
            'selected_text': escapeHtml(selectedText),
            'tree_html': this.nodeHtml('', 'Все папки', 0),
            'error_class': this.errorText ?
                'error_msg visible' : 'error_msg',
            'error_text': escapeHtml(this.errorText)})
        if (this.allowCreate)
            tpl.assign('create_btn')
        this.overlay.innerHTML = tpl.result()

        const newBtn = this.overlay.querySelector('#fp_new')
        if (newBtn)
            newBtn.addEventListener('click', () => this.onCreate())
        this.overlay.querySelector('#fp_ok').addEventListener(
            'click', () => this.onOk())
        this.overlay.querySelector('#fp_cancel').addEventListener(
            'click', () => this.finish(null))
        const rows = this.overlay.querySelectorAll('.fp_node_row')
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
