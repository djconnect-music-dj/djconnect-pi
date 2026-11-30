.pragma library

function displayName(value, reported, fromIdentifier, unavailable) {
    const name = String(value || "").trim()
    const compact = name.replace(/-/g, "")
    if (!reported && !name) return ""
    if (!name || fromIdentifier || name === "Unknown" || /^[0-9a-f]{32,}$/i.test(compact))
        return unavailable
    return name
}
