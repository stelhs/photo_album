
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

function fmtSize(bytes) {
    if (bytes === null || bytes === undefined)
        return '';
    if (bytes < 1024 * 1024)
        return (bytes / 1024).toFixed(0) + ' КБ';
    return (bytes / (1024 * 1024)).toFixed(1) + ' МБ';
}

// Значения приватности и их подписи для интерфейса
const PRIVACY_VALUES = ['public', 'private', 'superPrivate'];

const PRIVACY_LABELS = {'public': 'Видят все',
                        'private': 'Приватный',
                        'superPrivate': 'Суперприватный'};

function privacyLabel(value) {
    return PRIVACY_LABELS[value] || PRIVACY_LABELS['public'];
}
