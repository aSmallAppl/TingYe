import { pdfTokens } from './pdf-vocabulary.js'

// A short starter checklist, not a ranked or standardized vocabulary test.
const basics = `a an the this that these those my your his her its our their mine yours ours theirs
i me you he him she it we us they them myself yourself himself herself itself ourselves themselves
every each any both either neither all some no none one another other few many much several enough more most less little
who whom whose what when where why how which whatever whoever whenever whether
and or but so if because though although unless until while as before after since than once yet even still also too not never
in on at by for from to with of about through across into behind above below between near past around along toward beside against within beyond without under over during among off up down out away back here there
be have do can may might shall should must will would could need want like love hate prefer know understand mean think believe guess imagine suppose feel remember forget hope expect seem become look see watch hear listen sound smell taste touch
say ask tell speak talk call answer reply repeat explain describe mention promise agree accept refuse admit offer suggest decide choose wish allow let help try keep make get give take bring leave put set find miss lose show use hold wait stay go come return follow lead carry send receive pass reach stop start begin end finish turn run walk move jump fall stand sit lie rise open close pull push throw catch lift drop cut break fix pick change grow play read write learn study teach meet live die save kill drive ride fly swim wear buy sell pay cost spend eat drink cook sleep wake smile laugh cry shout sing dance work win fight beat hurt hit hide cross cover fill build create draw clean wash share join plan visit happen matter appear continue rest travel hurry wonder learn search raise face understand protect serve prepare arrive happen enter escape lose fail remember trust fear forget care mind surprise check point add count follow allow believe
day week month year hour minute second time moment morning afternoon evening night today tomorrow yesterday summer winter spring autumn early late noon midnight birthday age past present future life death beginning world place way road path street corner town city village country home house room door wall window floor bed chair table desk kitchen garden school class office shop store hospital station church library hotel bank market bridge park field land water sea river lake mountain forest tree flower grass sky sun moon star rain wind snow storm fire air light dark shadow ground earth stone rock island beach ocean wood nature space weather season
man woman boy girl child baby person people family parent father mother brother sister husband wife daughter son friend neighbor stranger student teacher doctor police king queen soldier player captain guest group team crowd everyone someone anyone nobody enemy dog cat bird horse fish animal
head hair eye ear nose mouth lip neck face hand finger arm leg foot heart body blood voice name word sentence book story page letter paper picture song music film game end idea question problem truth reason fact thing something anything nothing part side kind number example information news message secret dream memory thought feeling joy sadness pain hope love chance choice job money price food bread fruit tea coffee milk meat rice cake egg glass cup bottle bag key phone car bus train boat ship clothes shoe coat color sound sign power force help gift piece order business seat task rule language answer mistake problem result decision reason question fact
good bad new old young small big large great long short tall low high full empty beautiful pretty nice strange different special common easy hard difficult important possible true false right wrong real sure clear ready happy sad afraid angry sorry tired alone free safe quiet loud cold hot warm cool fast slow simple dark red green blue white black rich poor fine better best worse last next first final same own whole only close deep wide strong weak far near lost heavy bright open soft careful serious interesting kind dear busy able perfect true usual terrible sweet hard
now then always often sometimes again already soon really very just almost quite ever together again finally suddenly exactly probably perhaps maybe actually especially quickly slowly simply well badly usually later sometimes almost rather certainly nearly ago only instead
yes please thank hello goodbye okay oh
two three four five six seven eight nine ten eleven twelve twenty hundred thousand half pair million`
const token = /[a-zA-Z]+(?:['’-][a-zA-Z]+)*/g
const clean = s => s.toLowerCase().replaceAll('’',"'")
const countsOf = (text,filterMath=false) => {
    const counts = new Map()
    for (const m of filterMath ? pdfTokens(text) : text.matchAll(token)) {
        const word = clean(m[0])
        if (word.length <= 80) counts.set(word,(counts.get(word)||0)+1)
    }
    return counts
}
export async function analyze(book, view, api, scope, report, active, custom='') {
    const parts = book?.book.sections || []
    const i = view?.lastLocation?.section?.current ?? view?.renderer.getContents()[0]?.index ?? 0
    const sections = scope === 'book' ? parts.filter(s=>s.linear!=='no') : [parts[i]]
    const checklist = ['basic','custom'].includes(scope)
    const forms = checklist ? countsOf(scope==='basic'?basics:custom) : new Map()
    let done = 0
    for (const section of checklist ? [] : sections) {
        if (!active()) return
        report('本地分析 · '+(++done)+' / '+sections.length+' 节')
        // Parse inert documents. Never navigate the live book or move the saved location.
        const doc = await section.createDocument()
        const body = doc.body || doc.documentElement
        body.querySelectorAll('style,script,rt,noscript').forEach(e=>e.remove())
        body.querySelectorAll('p,li,div,h1,h2,h3,h4,br,td,blockquote').forEach(e=>e.after(' '))
        for (const [word,n] of countsOf(body.textContent,book.book.filterMath)) forms.set(word,(forms.get(word)||0)+n)
        if (done%8===0) await new Promise(resolve=>setTimeout(resolve,0))
    }
    const merged = new Map(), lemmas=new Map()
    const list = Array.from(forms)
    let total = 0
    for (let n=0;n<list.length;n+=1200) {
        if (!active()) return
        report('正在归并词形 · '+Math.min(n+1200,list.length)+' / '+list.length)
        const counts = Object.fromEntries(list.slice(n,n+1200))
        const mapping = await api('map_words',{counts})
        for (const [surface,c] of Object.entries(counts)) {
            const term = mapping[surface] || surface
            lemmas.set(surface,term)
            merged.set(term,(merged.get(term)||0)+c)
            total += c
        }
    }
    if (checklist) return {total:merged.size,scope,rows:[...merged.keys()].map(t=>[t,1])}
    return { total, scope, lemmas, rows: [...merged].sort((a,b)=>b[1]-a[1]) }
}

// Rescan the requested sections in bounded chunks. Only the offline bridge sees this text.
export async function scanSenses(book,view,scope,api,wanted,active,report) {
    const parts=book.book.sections
    const index=view.lastLocation?.section?.current ?? view.renderer.getContents()[0]?.index ?? 0
    const sections=scope==='book'?parts.filter(s=>s.linear!=='no'):[parts[index]]
    const totals={skip:0,api:0,manual:0,local:0,inferred:0}
    let pairs=[], bytes=0, section=0
    async function flush() {
        if(!pairs.length || !active()) return
        const chunk=await api('sense_batch',{pairs})
        for(const key in totals) totals[key]+=chunk[key]
        report(totals,section,sections.length,chunk.preview)
        pairs=[]
        bytes=0
    }
    for (const part of sections) {
        if(!active()) return
        section++
        const doc=await part.createDocument()
        const body=doc.body || doc.documentElement
        body.querySelectorAll('style,script,rt,noscript').forEach(e=>e.remove())
        body.querySelectorAll('p,li,h1,h2,h3,h4,blockquote,div,br').forEach(e=>e.after('\n'))
        const raw = body.textContent
        // Classify against the whole page as in the live view, but keep the source sentence intact.
        const allowed = book.book.filterMath ? new Set(pdfTokens(raw).map(m=>m.index)) : null
        const texts=raw.split(/(?<=[.?!][”’"]?)\s+|\n+/)
        let offset=0
        for(const phrase of texts) {
            if(!active()) return
            const text=phrase.trim()
            if(!text) continue
            const start=raw.indexOf(text,offset)
            offset=start+text.length
            if(text.length>1600) continue
            const matches=[...text.matchAll(token)].filter(m=>!allowed || allowed.has(start+m.index))
            if(matches.length<2) continue
            const seen=new Set()
            for(const match of matches) {
                const word=match[0], form=clean(word)
                if(word.length>80 || seen.has(form) || (wanted && !wanted.has(form))) continue
                seen.add(form)
                const before=text.slice(0,match.index).slice(-500)
                const after=text.slice(match.index+word.length,match.index+word.length+500)
                const pair=[word,(before+word+after).trim()]
                const size=new TextEncoder().encode(JSON.stringify(pair)).length+1
                if(pairs.length>=48 || bytes+size>90000) await flush()
                if(!active()) return
                pairs.push(pair)
                bytes+=size
            }
        }
        if(section%8===0) await new Promise(r=>setTimeout(r,0))
    }
    await flush()
    return totals
}

// Reading and listening have separate tracks. Colour is only a presentation grouping.
export function readingGroup(state) {
    if (state==='known') return 'known'
    if (state==='learning' || state==='consolidating') return 'studying'
    return 'other'
}
export const colorsOn = () => localStorage.wordColors !== 'off'
export function setColors(enabled) {
    localStorage.wordColors = enabled ? 'on' : 'off'
    for (const box of document.querySelectorAll('[data-word-colors]')) box.checked = enabled
}

const visited = new WeakMap()
const groups = ['known','studying','other']
let timer, dwell, revision = 0

function pageWords(doc, range, pdfWords) {
    const root = range.commonAncestorContainer
    const walk = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    const words = new Map()
    if (pdfWords) {
        for (const {word,range} of pdfWords) {
            const key = clean(word)
            if (!words.has(key)) words.set(key,[])
            words.get(key).push(range)
        }
        return words
    }
    for (let n=root.nodeType===3 ? root : walk.nextNode(); n; n=walk.nextNode()) {
        if (!range.intersectsNode(n) || n.parentElement?.closest('style,script,rt,noscript')) continue
        const start = n===range.startContainer ? range.startOffset : 0
        const end = n===range.endContainer ? range.endOffset : n.length
        for (const m of n.data.matchAll(token)) {
            if (m.index>=end || m.index+m[0].length<=start) continue
            const key = clean(m[0])
            if (!words.has(key)) words.set(key,[])
            words.get(key).push([n,m.index,m[0].length])
        }
    }
    return words
}

export function previewPage(view, book, api, record = true) {
    if (!view || !book) return
    clearTimeout(timer)
    if (record) clearTimeout(dwell)
    const ticket = ++revision
    timer = setTimeout(async () => {
        const loc = view.lastLocation
        const range = loc?.range
        const doc = range?.startContainer.ownerDocument
        const win = doc?.defaultView
        if (!win?.CSS.highlights) return
        const registry = win.CSS.highlights
        const enabled = colorsOn()
        if (!enabled) for (const group of groups) registry.delete('study-'+group)
        const tag = loc.cfi
        const log = record && visited.get(view)!==tag
        if (!enabled && !log) return
        const pdfWords = loc.pdfWords
        const words = pageWords(doc,range,pdfWords)
        const entries = Array.from(words,([word,hits])=>[word,hits.length])
        const source = '阅读 · '+book.title
        // Redrawing colours must not inflate encounter counts on quick turns or state changes.
        if (log && entries.length) dwell = setTimeout(async()=>{
            if (!doc.defaultView || document.hidden || document.querySelector('#popup').open || !document.querySelector('#library').hidden
                || (document.body.dataset.view && document.body.dataset.view!=='reader') ||
                view.lastLocation?.cfi!==tag || loc.pdfWords!==pdfWords || visited.get(view)===tag) return
            try {
                await api('page_seen',{counts:Object.fromEntries(entries.slice(0,1200)),source,record:true})
                visited.set(view,tag)
            } catch (e) { console.warn('本页词汇统计不可用',e) }
        },900)
        if (!enabled) return
        const highlights = Object.fromEntries(groups.map(g=>[g,new win.Highlight()]))
        try {
            for (let i=0;i<entries.length;i+=1200) {
                const counts = Object.fromEntries(entries.slice(i,i+1200))
                const levels = await api('page_seen',{counts,source,record:false})
                if (ticket!==revision || !doc.defaultView || !colorsOn()) return
                for (const word of Object.keys(counts)) {
                    // Ignored words share the ink colour without counting towards mastery.
                    const state = levels[word]
                    const highlight = highlights[state==='ignored' ? 'known' : readingGroup(state)]
                    if (pdfWords) {
                        for (const range of words.get(word)) highlight.add(range)
                        continue
                    }
                    for (const [n,start,length] of words.get(word)) {
                        const r = doc.createRange()
                        r.setStart(n,start)
                        r.setEnd(n,start+length)
                        highlight.add(r)
                    }
                }
            }
            for (const group of groups) {
                highlights[group].priority = -1
                registry.set('study-'+group,highlights[group])
            }
        } catch (e) { console.warn('本页词汇着色不可用',e) }
    },record ? 75 : 0)
}
