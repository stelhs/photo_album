/**
 * Tags in the interface (15.5).
 *
 * A tag is a short word-label of an album or of a photo (15.5): the
 * tags are shown as links - a click opens the search by that tag - and
 * the tag field of the edit forms offers the existing tags, so a new
 * tag is typed in the same words as the old ones and no "гранит" /
 * "Гранит" pair appears.
 */


// 15.5: the link of the search by one tag
export function tagLink(tag) {
    return mklink('search', {'tag': String(tag || '')})
}


// 15.5: the comparison key of a tag (like Album.Tags.key in Python):
// lower case, "ё" as "е", single spaces
export function tagKey(tag) {
    return String(tag || '').trim().toLowerCase()
        .split('ё').join('е').split(/\s+/).filter(p => p).join(' ')
}


// 15.5: the tags of an object as links to the search by a tag
export function tagsHtml(tags) {
    let parts = []
    for (let tag of (tags || [])) {
        const text = String(tag || '').trim()
        if (!text)
            continue
        parts.push('<a class="tag" href="' +
            escapeHtml(tagLink(text)) + '">' +
            escapeHtml('#' + text) + '</a>')
    }
    return parts.join(' ')
}


// 15.5: the list of the existing tags under a tag field: the tags are
// filtered by the word the user is typing, a click adds or removes the
// tag in the field
export class TagsSuggest {
    static MAX_SHOWN = 60

    constructor(ui, inputId, hintId) {
        this.ui = ui
        this.input = $$(inputId)
        this.hint = $$(hintId)
        this.tags = null
        if (!this.input || !this.hint)
            return
        this.hint.classList.add('tags_hint')
        this.input.addEventListener('input', () => this.render())
        this.input.addEventListener('focus', () => this.render())
        this.hint.addEventListener('mousedown', (e) => e.preventDefault())
        this.hint.addEventListener('click', (e) => this.onClick(e))
        this.load()
    }

    // the whole list of the existing tags (GET /api/tags)
    async load() {
        if (this.tags)
            return
        try {
            const resp = await this.ui.requestGet('/api/tags', {})
            this.tags = resp['tags'] || []
        } catch (err) {
            this.tags = []
        }
        this.render()
    }

    // the tags of the field as they are typed now
    typed() {
        const value = this.input ? (this.input.value || '') : ''
        return value.split(/[,\s]+/).filter(t => t)
    }

    // the word the user is typing now (after the last comma or space)
    currentWord() {
        const value = this.input ? (this.input.value || '') : ''
        if (!value.trim() || /[,\s]$/.test(value))
            return ''
        const parts = value.split(/[,\s]+/)
        return parts[parts.length - 1] || ''
    }

    render() {
        if (!this.hint)
            return
        if (!this.tags) {
            this.hint.innerHTML = ''
            return
        }
        const word = tagKey(this.currentWord())
        const selected = {}
        for (let tag of this.typed())
            selected[tagKey(tag)] = true
        let rows = []
        for (let row of this.tags) {
            const key = tagKey(row['name'] || '')
            if (!key)
                continue
            if (word && selected[key] !== true && key.indexOf(word) < 0)
                continue
            rows.push(row)
        }
        rows.sort((a, b) => (b['count'] || 0) - (a['count'] || 0))
        rows = rows.slice(0, TagsSuggest.MAX_SHOWN)
        let parts = []
        for (let row of rows) {
            const name = String(row['name'] || '')
            const key = tagKey(name)
            const cls = selected[key] ? 'tag tag_on' : 'tag'
            parts.push('<a class="' + cls + '" data-tag="' +
                escapeHtml(name) + '" href="#">' + escapeHtml(name) +
                '</a>')
        }
        this.hint.innerHTML = parts.length ?
            '<span class="tags_hint_title">Существующие теги:</span> ' +
                parts.join(' ') :
            ''
    }

    onClick(e) {
        const el = e.target.closest ? e.target.closest('[data-tag]') : null
        if (!el)
            return
        e.preventDefault()
        const tag = el.getAttribute('data-tag') || ''
        if (tag)
            this.toggle(tag)
        this.render()
        this.input.focus()
    }

    // a click on a chip: the tag is added to the field or removed from it
    toggle(tag) {
        const key = tagKey(tag)
        if (!key)
            return
        const value = this.input ? (this.input.value || '') : ''
        const partial = tagKey(this.currentWord())
        let items = value.split(/[,\s]+/).filter(t => t)
        if (partial && items.length)
            items.pop()
        const kept = []
        let found = false
        for (let item of items) {
            if (tagKey(item) == key) {
                found = true
                continue
            }
            kept.push(item)
        }
        if (!found)
            kept.push(tag)
        this.input.value = kept.join(', ')
    }
}
