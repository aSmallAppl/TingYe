import { fileStore } from './book.js'
import { makeBook } from './foliate/view.js'

const $ = id => document.getElementById(id)
const span = (cls, text = '') => {
    const node = document.createElement('span')
    node.className = cls
    node.textContent = text
    return node
}

// Keep thumbnails separate from both the original File and the small progress records.
// Older imports use the same file keys and acquire their thumbnails on first display.
async function thumbnail(id) {
    const key = 'cover:' + id
    const cached = await fileStore(key)
    if (cached !== undefined) return cached
    const file = await fileStore(id)
    if (!file) return null
    if (/\.pdf$/i.test(file.name)) return null
    const book = await makeBook(file)
    try {
        const blob = await book.getCover?.()
        let image = null
        if (blob?.size) {
            const img = new Image()
            img.src = URL.createObjectURL(blob)
            try {
                await img.decode()
                const canvas = document.createElement('canvas')
                const scale = Math.min(1, 360 / img.naturalWidth, 540 / img.naturalHeight)
                canvas.width = Math.max(1, Math.round(img.naturalWidth * scale))
                canvas.height = Math.max(1, Math.round(img.naturalHeight * scale))
                canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height)
                image = await new Promise(resolve => canvas.toBlob(resolve, 'image/webp', .88))
            } finally {
                URL.revokeObjectURL(img.src)
            }
        }
        await fileStore(key, image || false).catch(() => {})
        return image
    } finally {
        book.destroy?.()
    }
}

export function createShelf({ shelf, button, open, sample, guard }) {
    const pending = new Set()
    let loading = false
    // Unpack at most one EPUB at a time, and only for covers near the viewport.
    async function load() {
        if (loading) return
        loading = true
        while (pending.size) {
            const node = pending.values().next().value
            pending.delete(node)
            observer.unobserve(node)
            if (!node.isConnected || $('library').hidden) continue
            try {
                const blob = await thumbnail(node.dataset.id)
                if (!blob || !node.isConnected) continue
                const img = new Image()
                img.alt = ''
                img.src = URL.createObjectURL(blob)
                try {
                    await img.decode()
                    node.replaceChildren(img)
                } finally {
                    URL.revokeObjectURL(img.src)
                }
            } catch {
                // A missing or malformed image leaves the typeset cover intact.
            }
        }
        loading = false
    }
    const observer = new IntersectionObserver(items => {
        for (const { target, isIntersecting } of items) {
            if (isIntersecting) pending.add(target)
            else pending.delete(target)
        }
        load()
    }, { root: $('workspace'), rootMargin: '200px' })

    function cover(id, meta) {
        const node = span('book-cover')
        node.setAttribute('aria-hidden', 'true')
        node.dataset.id = id
        node.dataset.tone = parseInt(id.slice(0, 4), 16) % 6
        node.append(span('jacket-label', meta.type), span('jacket-title', meta.title), span('jacket-art'))
        if (['EPUB','PDF'].includes(meta.type)) observer.observe(node)
        return node
    }

    function featureBook() {
        const recent = shelf[localStorage.last]
        const feature = $('featured')
        const copy = span('feature-copy')
        copy.append(span('feature-label', recent ? '上次阅读' : '试读短篇'),
            span('feature-title', recent?.title || 'The Last Ferry'),
            span('feature-detail', recent ? [recent.percent, recent.chapter !== recent.title && recent.chapter]
                .filter(Boolean).join('　·　') : '点词查义，选中段落逐句精读'),
            span('feature-link', recent ? '继续阅读　→' : '开始试读　→'))
        feature.replaceChildren(cover(localStorage.last || '0000', recent || {type:'TXT', title:'The Last Ferry'}), copy)
    }
    function draw() {
        const query = $('bookSearch').value.trim().toLowerCase()
        const books = Object.entries(shelf).filter(([, m]) => m.title.toLowerCase().includes(query))
        books.sort(([, a], [, b]) => $('bookSort').value === 'title'
            ? a.title.localeCompare(b.title, 'zh-CN') : b.time - a.time)
        $('bookCount').textContent = books.length + ' 本'
        const list = $('books')
        for (const node of list.querySelectorAll('.book-cover[data-id]')) {
            observer.unobserve(node)
            pending.delete(node)
        }
        list.replaceChildren()
        for (const [id, meta] of books) {
            const card = button('', () => open(id), 'book-card')
            card.title = [meta.title, meta.chapter].filter(Boolean).join('\n')
            const progress = span('book-progress')
            const fill = span('')
            fill.style.width = meta.percent || '0%'
            progress.append(fill)
            card.append(cover(id, meta), span('book-name', meta.title),
                span('book-detail', meta.type + '　·　' + (meta.percent ? '已读 ' + meta.percent : '未读')), progress)
            list.append(card)
        }
        $('noBooks').hidden = !query || books.length > 0
        if (!query) {
            const add = button('', () => $('file').click(), 'book-card add-book')
            const face = span('book-cover')
            face.append(span('add-plus', '＋'), span('', '导入书籍'), span('book-detail', 'PDF / EPUB / TXT'))
            add.append(face)
            list.append(add)
        }
    }
    $('bookSearch').oninput = draw
    $('bookSort').onchange = draw
    const resume = () => shelf[localStorage.last] ? open(localStorage.last) : sample()
    $('featured').onclick = () => guard(resume)
    return {
        show() {
            $('bookSearch').value = ''
            $('workspace').scrollTop = 0
            observer.disconnect()
            pending.clear()
            featureBook()
            draw()
        },
        resume,
    }
}
