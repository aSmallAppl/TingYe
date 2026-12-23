import { getDocument, GlobalWorkerOptions, TextLayer } from './pdfjs/pdf.js'
import { wordRange } from './book.js'
import { pdfWordRanges } from './pdf-vocabulary.js'

const $ = id => document.getElementById(id)
const asset = path => new URL('./pdfjs/' + path, import.meta.url).href
GlobalWorkerOptions.workerSrc = asset('worker.js')
const clamp = (n, min, max) => Math.min(max, Math.max(min, n))
const clean = text => text.replace(/\s+/g, ' ').trim()

async function outline(pdf, items, depth = 0) {
    const rows = []
    for (const item of items || []) {
        let href
        try {
            const dest = typeof item.dest === 'string' ? await pdf.getDestination(item.dest) : item.dest
            if (dest) href = typeof dest[0] === 'number' ? dest[0] : await pdf.getPageIndex(dest[0])
        } catch { /* Keep the children of an invalid bookmark. */ }
        const subitems = depth < 12 && item.items?.length ? await outline(pdf, item.items, depth+1) : []
        if (href != null || subitems.length) rows.push({ label:item.title, href, subitems })
    }
    return rows
}

export async function openPDF(bytes) {
    const task = getDocument({
        data: new Uint8Array(bytes), isEvalSupported:false, enableXfa:false,
        standardFontDataUrl:asset('standard_fonts/'), cMapUrl:asset('cmaps/'), cMapPacked:true,
        wasmUrl:asset('wasm/'), iccUrl:asset('iccs/'),
    })
    try {
        const pdf = await task.promise
        const metadata = await pdf.getMetadata().catch(()=>null)
        const title = metadata?.info?.Title?.trim()
        const toc = await outline(pdf, await pdf.getOutline().catch(()=>null))
        const sections = Array.from({length:pdf.numPages}, (_,i)=>({
            async createDocument() {
                const page = await pdf.getPage(i+1)
                const text = await page.getTextContent()
                const doc = document.implementation.createHTMLDocument('')
                doc.body.textContent = text.items.map(x => x.str + (x.hasEOL ? '\n' : '')).join('')
                page.cleanup()
                return doc
            }
        }))
        return { pdf, sections, toc, metadata:{title}, destroy:()=>task.destroy() }
    } catch (err) {
        await task.destroy().catch(()=>{})
        if (err.name === 'PasswordException') throw Error('请先解锁 PDF 再导入')
        throw Error('无法解析 PDF，请检查文件是否完整')
    }
}

// Page-local offsets stay stable as the viewport, zoom and sidebar change.
function position(value) {
    if (Number.isInteger(value)) return { index:value }
    const m = /^pdf:(\d+)(?::(\d+):(\d+))?$/.exec(value)
    if (!m) throw Error('PDF 页码无效')
    return { index:Number(m[1])-1, from:Number(m[2]), to:Number(m[3]) }
}
function offsets(layer, r) {
    const prefix = document.createRange()
    prefix.selectNodeContents(layer)
    prefix.setEnd(r.startContainer, r.startOffset)
    const from = prefix.toString().length
    return [from, from+r.toString().length]
}
function restore(layer, from, to) {
    if (!(to > from)) return
    const walk = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT)
    const r = document.createRange()
    let start = 0
    for (let n=walk.nextNode(); n; n=walk.nextNode()) {
        const end = start+n.length
        if (from >= start && from < end) r.setStart(n, from-start)
        if (to <= end) {
            r.setEnd(n, to-start)
            return r
        }
        start = end
    }
}

function selection(layer, index, r) {
    const text = layer.textContent
    const [from,to] = offsets(layer,r)
    const quote = clean(text.slice(from,to))
    if (!quote || quote.length > 2400) throw Error('请选取 1 至 2400 个字符')
    const left = text.slice(0,from)
    const prefix = left.split(/(?<=[.?!][”’"]?)\s+/).at(-1).slice(-500)
    const suffix = text.slice(to,to+500).split(/(?<=[.?!][”’"]?)\s+/)[0]
    const short = quote.length <= 120 && /^[a-zA-Z’' -]+$/.test(quote)
    const sentence = short ? clean(prefix+text.slice(from,to)+suffix) : quote
    return {
        doc:document, r, quote, sentence, index,
        prior:clean(left.slice(0,short ? from-prefix.length : from).slice(-1200)),
        sentenceKey:JSON.stringify([index,short ? from-prefix.length : from,sentence]),
        cfi:'pdf:'+(index+1)+':'+from+':'+to,
    }
}

function crop(canvas, rect, index) {
    const [x,y,w,h] = rect
    const result = document.createElement('canvas')
    const scale = Math.min(1, 2000/Math.max(w*canvas.width,h*canvas.height))
    result.width = Math.max(1, Math.round(w*canvas.width*scale))
    result.height = Math.max(1, Math.round(h*canvas.height*scale))
    result.getContext('2d').drawImage(canvas,x*canvas.width,y*canvas.height,w*canvas.width,h*canvas.height,
        0,0,result.width,result.height)
    const image = result.toDataURL('image/jpeg',.92)
    if (image.length > 2600000) throw Error('截图过大，请缩小框选范围')
    const quote = 'PDF 第 '+(index+1)+' 页 · 框选区域'
    return { image, quote, sentence:quote, prior:'', index, sentenceKey:JSON.stringify([index,rect]) }
}

export function createPdfView(book, { onSelect, onPage, marks, fail, cover, zoom }) {
    const { pdf } = book
    const root = document.createElement('div')
    root.className = 'pdf-scroll'
    const sheet = document.createElement('div')
    sheet.className = 'pdf-sheet'
    const box = document.createElement('div')
    box.className = 'pdf-box'
    box.hidden = true
    root.append(sheet)
    let words = []
    let index = -1, target = 0, serial = 0, render, layer, canvas, viewport, drag, press, lastWheel = 0
    let mode = zoom === 'page' || (typeof zoom==='number' && zoom>=.5 && zoom<=4) ? zoom : 'width'
    const observer = new ResizeObserver(layout)
    observer.observe(root)
    function layout() {
        if (!viewport || !root.clientWidth) return
        const {width,height} = viewport
        const fit = (root.clientWidth-20)/width
        const scale = mode==='page' ? Math.min(fit,(root.clientHeight-16)/height)
            : fit*(mode==='width' ? 1 : mode)
        sheet.style.width = width*scale+'px'
        sheet.style.height = height*scale+'px'
        layer.style.transform = 'scale('+scale+') '+({
            0:'',90:'translateX('+width+'px) rotate(90deg)',
            180:'translate('+width+'px,'+height+'px) rotate(180deg)',
            270:'translateY('+height+'px) rotate(270deg)'
        }[viewport.rotation])
        $('pdfFit').textContent = mode==='width' ? '适宽' : mode==='page' ? '整页' : Math.round(mode*100)+'%'
    }
    function setZoom(next) {
        const ratio = (root.scrollTop+root.clientHeight/2)/root.scrollHeight
        mode = next
        layout()
        root.scrollTop = ratio*root.scrollHeight-root.clientHeight/2
        root.scrollLeft = (root.scrollWidth-root.clientWidth)/2
        if (view.lastLocation) {
            view.lastLocation.zoom = mode
            onPage(view.lastLocation,true)
        }
    }
    function step(n) {
        if (!viewport) return
        const current = sheet.clientWidth/(root.clientWidth-20)
        setZoom(clamp(Math.round((current+n*.15)*20)/20,.5,4))
    }
    function annotate() {
        if (!layer || !CSS.highlights) return
        const ranges = []
        for (const cfi of marks()) {
            if (!cfi.startsWith('pdf:'+(index+1)+':')) continue
            const {from,to} = position(cfi)
            if (book.filterMath && !words.some(w=>w.from<to && w.to>from)) continue
            const r = restore(layer,from,to)
            if (r) ranges.push(r)
        }
        CSS.highlights.set('pdf-saved',new Highlight(...ranges))
    }
    function toggleCrop(enabled) {
        drag = null
        box.hidden = true
        sheet.classList.toggle('cropping',enabled)
        $('pdfCrop').setAttribute('aria-pressed',String(enabled))
        $('pdfCrop').textContent = enabled ? '取消框选' : '框选讲解'
        if (enabled) document.getSelection().removeAllRanges()
    }
    function point(e) {
        const b = canvas.getBoundingClientRect()
        return [clamp((e.clientX-b.left)/b.width,0,1),clamp((e.clientY-b.top)/b.height,0,1)]
    }
    function rectangle(e) {
        const [x,y] = point(e)
        return [Math.min(x,drag.x),Math.min(y,drag.y),Math.abs(x-drag.x),Math.abs(y-drag.y)]
    }
    sheet.onpointerdown = e => {
        if (e.button!==0 || !e.isPrimary || !layer) return
        if (!sheet.classList.contains('cropping')) {
            press = [e.clientX,e.clientY]
            return
        }
        e.preventDefault()
        const [x,y] = point(e)
        drag = { x,y,id:e.pointerId }
        sheet.setPointerCapture(e.pointerId)
    }
    sheet.onpointermove = e => {
        if (drag?.id===e.pointerId) {
            const [x,y,w,h] = rectangle(e).map(n=>n*100+'%')
            Object.assign(box.style,{left:x,top:y,width:w,height:h})
            box.hidden = false
        } else if (press && e.buttons===1 && Math.hypot(e.clientX-press[0],e.clientY-press[1])>3)
            sheet.classList.add('selecting')
    }
    function release() {
        press = null
        sheet.classList.remove('selecting')
    }
    const life = new AbortController()
    window.addEventListener('pointerup',release,{signal:life.signal})
    sheet.onpointercancel = () => { release(); toggleCrop(false) }
    sheet.onpointerup = e => {
        if (e.button!==0 || !layer) return
        try {
            if (drag?.id===e.pointerId) {
                const rect = rectangle(e)
                toggleCrop(false)
                if (rect[2]*sheet.clientWidth < 8 || rect[3]*sheet.clientHeight < 8)
                    return fail('请按住鼠标拖出一个选区')
                return onSelect(crop(canvas,rect,index))
            }
            if (!press || sheet.classList.contains('cropping')) return
            const s = document.getSelection()
            const dragged = !s.isCollapsed
            let r = dragged ? s.getRangeAt(0).cloneRange() : wordRange(document,e)
            if (!r || !layer.contains(r.commonAncestorContainer)) return
            const [from,to] = offsets(layer,r)
            const hits = words.filter(word=>word.from<to && word.to>from)
            // A tap on a symbol does nothing. Deliberate selections remain available for study.
            if (!dragged) {
                if (!hits.length) return
                r = hits[0].range.cloneRange()
            }
            const picked = selection(layer,index,r)
            // Never turn a fragment of an expression (or part of a word) into an automatic lookup.
            if (dragged) {
                picked.manualOnly = !hits.length || hits[0].from < from || hits.at(-1).to > to ||
                    clean(hits.map(w=>w.word).join(' ')) !== picked.quote
            }
            onSelect(picked)
        } catch (err) { fail(err.message) }
    }
    root.onwheel = e => {
        if (e.ctrlKey) {
            e.preventDefault()
            step(Math.sign(-e.deltaY))
            return
        }
        if (e.shiftKey || drag || Math.abs(e.deltaY)<5) return
        const down = e.deltaY>0
        if (down ? root.scrollTop+root.clientHeight<root.scrollHeight-1 : root.scrollTop>1) return
        e.preventDefault()
        const now = performance.now()
        if (now-lastWheel>300) (down ? view.next() : view.prev(true)).catch(err=>fail(err.message))
        lastWheel = now
    }

    async function goTo(value, bottom=false) {
        const pos = position(value)
        if (pos.index<0 || pos.index>=pdf.numPages) throw Error('页码超出范围')
        const ticket = ++serial
        target = pos.index
        render?.cancel()
        toggleCrop(false)
        release()
        root.setAttribute('aria-busy','true')
        try {
            const page = await pdf.getPage(target+1)
            if (ticket!==serial) return
            const base = page.getViewport({scale:1})
            const scale = Math.min(2400/base.width,3200/base.height,Math.sqrt(6000000/(base.width*base.height)))
            const raster = page.getViewport({scale})
            const next = document.createElement('canvas')
            next.width = Math.ceil(raster.width)
            next.height = Math.ceil(raster.height)
            render = page.render({ canvas:next, viewport:raster })
            const text = document.createElement('div')
            text.className = 'pdf-text'
            text.lang = 'en'
            // Keep the PDF's measured line widths even when WebView substitutes a different font.
            const getLayer = async () => {
                const content = await page.getTextContent()
                const tl = new TextLayer({container:text, viewport:base, textContentSource:content})
                await tl.render()
                return {content,tl}
            }
            const [,geometry] = await Promise.all([render.promise,getLayer().catch(()=>null)])
            if (ticket!==serial) return
            for (const br of text.querySelectorAll('br')) br.replaceWith('\n')
            text.style.width = base.rawDims.pageWidth+'px'
            text.style.height = base.rawDims.pageHeight+'px'
            layer = text
            canvas = next
            viewport = base
            index = pos.index
            CSS.highlights?.delete('focus')
            sheet.replaceChildren(canvas,layer,box)
            if (geometry) {
                const {tl,content} = geometry
                const widths = tl.textDivs.map(span=>span.getBoundingClientRect().width)
                tl.textDivs.forEach((span,i)=>{
                    const width = content.items[i]?.width
                    if (width && widths[i] && !span.style.getPropertyValue('--rotate')) {
                        const old = Number(span.style.getPropertyValue('--scale-x')) || 1
                        span.style.setProperty('--scale-x',old*width/widths[i])
                    }
                })
            }
            layout()
            root.scrollTop = bottom ? root.scrollHeight : 0
            root.scrollLeft = (root.scrollWidth-root.clientWidth)/2
            if (!index && cover) {
                const thumb = document.createElement('canvas')
                const ratio = Math.min(360/canvas.width,540/canvas.height)
                thumb.width = Math.max(1,canvas.width*ratio)
                thumb.height = Math.max(1,canvas.height*ratio)
                thumb.getContext('2d').drawImage(canvas,0,0,thumb.width,thumb.height)
                thumb.toBlob(cover,'image/webp',.88)
                cover = null
            }
            $('pdfPage').value = index+1
            const range = document.createRange()
            range.selectNodeContents(layer)
            const label = '第 '+(index+1)+' 页'
            words = pdfWordRanges(layer,book.filterMath)
            view.lastLocation = { pdfWords:words, cfi:'pdf:'+(index+1), fraction:(index+1)/pdf.numPages,
                section:{current:index}, tocItem:{label}, range, zoom:mode }
            annotate()
            onPage(view.lastLocation)
            if (!layer.textContent.trim()) fail('本页没有可选文字，可用「框选讲解」')
            page.cleanup()
        } catch (err) {
            if (ticket!==serial) return
            target = index
            console.error(err)
            throw Error('这一页未能显示，请重试或跳到其他页')
        } finally {
            if (ticket===serial) {
                render = null
                root.removeAttribute('aria-busy')
            }
        }
    }
    const view = {
        root, goTo, annotate,
        refreshWords() {
            if (!layer) return
            words = pdfWordRanges(layer,book.filterMath)
            view.lastLocation.pdfWords = words
            annotate()
        },
        prev:(bottom=false)=>target>0 ? goTo(target-1,bottom) : Promise.resolve(),
        next:()=>target<pdf.numPages-1 ? goTo(target+1) : Promise.resolve(),
        goToFraction:f=>goTo(clamp(Math.round(f*pdf.numPages)-1,0,pdf.numPages-1)),
        cancelCrop() {
            if (!sheet.classList.contains('cropping')) return false
            toggleCrop(false)
            return true
        },
        async init(start) {
            $('pdfPage').max = pdf.numPages
            $('pdfCount').textContent = '/ '+pdf.numPages
            $('pdfTools').onsubmit = e => {
                e.preventDefault()
                if (!$('pdfPage').value) return
                goTo(Number($('pdfPage').value)-1).catch(err=>fail(err.message))
                $('pdfPage').blur()
            }
            $('pdfPlus').onclick = ()=>step(1)
            $('pdfMinus').onclick = ()=>step(-1)
            $('pdfFit').onclick = ()=>setZoom(mode==='width'?'page':'width')
            $('pdfCrop').onclick = ()=>{ toggleCrop(!sheet.classList.contains('cropping')); $('pdfCrop').blur() }
            await goTo(start || 0)
        },
        extract(cfi) {
            const pos = position(cfi)
            const r = index===pos.index && restore(layer,pos.from,pos.to)
            if (!r) throw Error('未找到 PDF 中的原文位置')
            const b = r.getBoundingClientRect(), outer = root.getBoundingClientRect()
            root.scrollTop += b.top-outer.top-root.clientHeight/3
            root.scrollLeft += b.left-outer.left-root.clientWidth/3
            return selection(layer,index,r)
        },
        close() {
            ++serial
            render?.cancel()
            life.abort()
            observer.disconnect()
            toggleCrop(false)
            for (const key of ['pdf-saved','focus','tap','study-known','study-studying','study-other'])
                CSS.highlights?.delete(key)
            for (const id of ['pdfMinus','pdfPlus','pdfFit','pdfCrop']) $(id).onclick = null
            $('pdfTools').onsubmit = null
            view.lastLocation = null
        }
    }
    return view
}

