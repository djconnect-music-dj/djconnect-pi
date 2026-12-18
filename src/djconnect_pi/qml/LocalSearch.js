.pragma library

function find(record, query, from) {
    let start = record.key.indexOf(query, from)
    while (start >= 0 && (record.splits.includes(start) || record.splits.includes(start + query.length)))
        start = record.key.indexOf(query, start + 1)
    return start
}
