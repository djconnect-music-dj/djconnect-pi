.pragma library

const asciiText = /^[\x00-\x7f]*$/

function createIndex(backend, text) {
    if (asciiText.test(text))
        return {key: text.toLowerCase(), splits: [], ascii: true}

    const record = backend.localSearchIndex(text)
    return {key: record.key, splits: Array.from(record.splits), ascii: false}
}

function find(record, query, from) {
    const key = record.key
    const splits = record.splits
    let start = key.indexOf(query, from)
    while (start >= 0 && splits.length && (splits.includes(start) || splits.includes(start + query.length)))
        start = key.indexOf(query, start + 1)
    return start
}
