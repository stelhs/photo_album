import { ModuleBase } from './ModuleBase.js'
import { Ui } from './Ui.js'
import { FolderPicker } from './FolderPicker.js'


export class ModTree extends ModuleBase {
    constructor(ui) {
        super(ui, 'tree', 'Дерево папок')
        this.picker = new FolderPicker(ui)
        this.folders = []
    }

    async html(args) {
        const resp = await this.ui.requestGet('/api/folders')
        this.folders = resp['folders'] || []
        const tpl = this.ui.tplOpen('mod_tree.html')
        tpl.assign(null, {'tree_html': this.buildTreeHtml('', 0)})
        return tpl.result()
    }

    buildTreeHtml(parentPath, depth) {
        const children = this.folders
            .filter(f => (f['parentPath'] || '') == parentPath)
            .sort((a, b) => String(a['name']).toLowerCase()
                .localeCompare(String(b['name']).toLowerCase()))
        let html = ''
        for (let row of children) {
            const path = row['path']
            html += '<div class="tree_node" style="margin-left: ' +
                    (depth * 18) + 'px">'
            html += '<div class="tree_node_row">'
            html += '<a class="tree_title" href="' +
                    escapeHtml(mklink('folder', {'path': path})) + '">' +
                    escapeHtml(row['name']) + '</a>'
            html += '<span class="tree_meta">' +
                    sprintf('%d фото', row['photoCount']) + '</span>'
            html += '<span class="tree_actions">'
            html += '<a class="btn btn_small btn_gray" data-path="' +
                    escapeHtml(path) + '" onclick="ui.pushUiEvent(' +
                    '\'treeAddChild\', this.dataset)">+ папка</a>'
            html += '<a class="btn btn_small btn_gray" data-path="' +
                    escapeHtml(path) + '" onclick="ui.pushUiEvent(' +
                    '\'treeRename\', this.dataset)">&#9998;</a>'
            html += '<a class="btn btn_small btn_gray" data-path="' +
                    escapeHtml(path) + '" onclick="ui.pushUiEvent(' +
                    '\'treeMove\', this.dataset)">Переместить</a>'
            html += '<a class="btn btn_small btn_red" data-path="' +
                    escapeHtml(path) + '" onclick="ui.pushUiEvent(' +
                    '\'treeDelete\', this.dataset)">Удалить</a>'
            html += '</span>'
            html += '</div>'
            html += this.buildTreeHtml(path, depth + 1)
            html += '</div>'
        }
        return html
    }

    folderByPath(path) {
        return this.folders.find(f => f['path'] == path) || null
    }

    errorShow(msg) {
        const errDiv = $$('tree_error')
        if (errDiv) {
            errDiv.innerHTML = escapeHtml(msg)
            errDiv.className = 'error_msg visible'
        }
    }

    async onTreeAddRoot() {
        const name = prompt('Название новой папки')
        if (name === null || !name.trim())
            return
        try {
            await this.ui.requestPost('/api/folder', {'parentPath': '',
                                                      'name': name.trim()})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.ui.render()
    }

    async onTreeAddChild(evData) {
        const path = evData['path']
        const name = prompt('Название новой подпапки')
        if (name === null || !name.trim())
            return
        try {
            await this.ui.requestPost('/api/folder', {'parentPath': path,
                                                      'name': name.trim()})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.ui.render()
    }

    async onTreeRename(evData) {
        const folder = this.folderByPath(evData['path'])
        if (!folder)
            return
        const name = prompt('Новое название папки', folder['name'])
        if (name === null || !name.trim())
            return
        try {
            await this.ui.requestPost(
                '/api/folder/update',
                {'path': folder['path'], 'name': name.trim()})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.ui.render()
    }

    async onTreeMove(evData) {
        const folder = this.folderByPath(evData['path'])
        if (!folder)
            return
        const res = await this.picker.open({
            'title': 'Переместить папку «' + folder['name'] + '»',
            'selectedPath': folder['parentPath'] || '',
            'rootSelectable': true,
            'excludePaths': [folder['path']]})
        if (!res)
            return
        if (res['path'] == (folder['parentPath'] || ''))
            return
        try {
            await this.ui.requestPost('/api/folder/update', {
                'path': folder['path'],
                'parentPath': res['path']})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.ui.render()
    }

    async onTreeDelete(evData) {
        const folder = this.folderByPath(evData['path'])
        if (!folder)
            return
        if (!confirm(sprintf('Удалить папку «%s» со всем содержимым? ' +
                             'Подпапки и ссылки на фото будут удалены, ' +
                             'физические блобы останутся до актуализации.',
                             folder['name'])))
            return
        try {
            await this.ui.requestPost('/api/folder/delete',
                                      {'path': folder['path']})
        } catch (err) {
            if (err instanceof Ui.AuthError)
                throw err
            this.errorShow(err.message || err)
            return
        }
        await this.ui.render()
    }

    uiEventHandler(evType, evData={}) {
        switch (evType) {
        case 'treeAddRoot':
            return this.onTreeAddRoot()
        case 'treeAddChild':
            return this.onTreeAddChild(evData)
        case 'treeRename':
            return this.onTreeRename(evData)
        case 'treeMove':
            return this.onTreeMove(evData)
        case 'treeDelete':
            return this.onTreeDelete(evData)
        }
    }

    eventHandler(type, data) {}
}
