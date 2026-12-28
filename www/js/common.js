
function $$(id)
{
    return document.getElementById(id);
}

function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

function mklink(modName, args={}) {
    let url = "#" + modName
    if (Object.keys(args).length) {
        const urlParams = new URLSearchParams(args);
        url += sprintf("?%s", urlParams);
    }
    return url
}

function escapeHtml(text) {
    if (text === null || text === undefined)
        return '';
    // '$', '{' and '}' are used by StrontiumTpl/string.replace as service
    // symbols, so they are escaped too
    return String(text)
        .split('&').join('&amp;')
        .split('<').join('&lt;')
        .split('>').join('&gt;')
        .split('"').join('&quot;')
        .split("'").join('&#39;')
        .split('$').join('&#36;')
        .split('{').join('&#123;')
        .split('}').join('&#125;');
}

function pluralRu(n, one, few, many) {
    const abs = Math.abs(Number(n));
    const n10 = abs % 10;
    const n100 = abs % 100;
    if (n10 == 1 && n100 != 11)
        return one;
    if (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14))
        return few;
    return many;
}

function fmtDate(timestamp) {
    if (!timestamp)
        return '';
    const d = new Date(timestamp * 1000);
    const pad = n => (n < 10 ? '0' + n : '' + n);
    return pad(d.getDate()) + '.' + pad(d.getMonth() + 1) + '.' +
           d.getFullYear() + ' ' + pad(d.getHours()) + ':' +
           pad(d.getMinutes());
}

// Binary units of the sizes from kilobytes up (12.2): below 1 MB the
// size is in KB, below 1 GB in MB, below 1 TB in GB and so on
const SIZE_UNITS = ['КБ', 'МБ', 'ГБ', 'ТБ', 'ПБ', 'ЭБ'];

// Size in the binary units with one decimal place (12.2): the unit is
// picked by the thresholds, the value is rounded to tenths and a value
// that rounds up to 1024.0 moves to the next unit ("1024.0 КБ" is never
// shown). This is the only size format of the client: the same rule is
// implemented by humanSize in lib/common.py.
function formatSize(bytes) {
    if (bytes === null || bytes === undefined)
        return '';
    let num = Number(bytes);
    if (isNaN(num) || num < 0)
        num = 0;
    let value = num / 1024;
    let index = 0;
    while (true) {
        const rounded = Math.round(value * 10) / 10;
        if (rounded < 1024 || index == SIZE_UNITS.length - 1)
            return rounded.toFixed(1) + ' ' + SIZE_UNITS[index];
        value = rounded / 1024;
        index += 1;
    }
}

// Privacy values and their labels for the interface
const PRIVACY_VALUES = ['public', 'private', 'superPrivate'];

const PRIVACY_LABELS = {'public': 'Видят все',
                        'private': 'Приватный',
                        'superPrivate': 'Суперприватный'};

function privacyLabel(value) {
    return PRIVACY_LABELS[value] || PRIVACY_LABELS['public'];
}


// The folder path chain: "Albums / alb1 / Sub". The last level has
// no link, the middle ones lead to "Albums" of that level.
// provider - whoever has tplRender (the page module or ui).
function breadcrumbsHtml(provider, folder) {
    let crumbs = ((folder && folder['breadcrumbs']) || []).slice()
    // the storage root has no crumb of its own: empty names and "/"
    // are not shown in the address line (otherwise "Albums / /")
    crumbs = crumbs.filter((crumb) => {
        const name = String((crumb && crumb['name']) || '').trim()
        return name != '' && name != '/'
    })
    crumbs.unshift({'name': 'Альбомы', 'path': ''})
    let html = ''
    for (let i = 0; i < crumbs.length; i++) {
        const crumb = crumbs[i]
        if (i > 0)
            html += provider.tplRender('w_breadcrumbs.html', 'crumb_sep')
        const title = escapeHtml(crumb['name'])
        if (i == crumbs.length - 1) {
            html += provider.tplRender('w_breadcrumbs.html',
                                       'crumb_current', {'title': title})
        } else {
            const link = crumb['path'] ?
                mklink('album_tree', {'path': crumb['path']}) :
                mklink('album_tree')
            html += provider.tplRender('w_breadcrumbs.html', 'crumb_link',
                                       {'link': escapeHtml(link),
                                        'title': title})
        }
    }
    return html
}

// Copy text to the clipboard. Over http in a local network
// navigator.clipboard is unavailable, so there is a fallback.
// 13.4.4: the sha256 of a file as lowercase hex, computed in the browser
// (crypto.subtle) before the upload: the storage is asked whether it
// already has that very file and, when it has, the body is not sent at
// all. A file bigger than maxBytes is not hashed ('' comes back): reading
// a whole film into memory of a phone is worse than sending it once.
function fileSha256(file, maxBytes=64000000) {
    return new Promise((resolve) => {
        const subtle = window.crypto && window.crypto.subtle
        if (!subtle || !file || file.size > maxBytes) {
            resolve('')
            return
        }
        Promise.resolve(file.arrayBuffer()).then((buffer) => {
            return subtle.digest('SHA-256', buffer)
        }).then((digest) => {
            const bytes = new Uint8Array(digest)
            let hex = ''
            for (let i = 0; i < bytes.length; i++) {
                const part = bytes[i].toString(16)
                hex += part.length < 2 ? '0' + part : part
            }
            resolve(hex)
        }).catch(() => resolve(''))
    })
}

function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext)
        return navigator.clipboard.writeText(text)
    return new Promise((resolve, reject) => {
        try {
            const ta = document.createElement('textarea')
            ta.value = text
            ta.setAttribute('readonly', '')
            ta.style.position = 'fixed'
            ta.style.top = '-1000px'
            ta.style.opacity = '0'
            document.body.appendChild(ta)
            ta.select()
            ta.setSelectionRange(0, text.length)
            const ok = document.execCommand('copy')
            document.body.removeChild(ta)
            if (ok)
                resolve()
            else
                reject(new Error('copy failed'))
        } catch (err) {
            reject(err)
        }
    })
}
