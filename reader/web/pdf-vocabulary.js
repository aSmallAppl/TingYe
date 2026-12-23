// PDF text often splits words across spans or flattens subscripts into digits.
// Classify the entire text layer, retaining its original offsets for saved places.
const token = /[a-zA-Z]+(?:['’-][a-zA-Z]+)*/g
const shortWords = new Set(('am an as at be by do go he if in is it me my no of oh on or so to up us we ' +
    'ad ah aw ax ex hi id ok ox pi re uh vs ma pa mr ms dr st ed eg ie ai uk').split(' '))
const functions = /^(?:sin|cos|tan|cot|sec|csc|arcsin|arccos|arctan|sinh|cosh|tanh|log|ln|exp|lim|det|diag|dim|ker|tr|min|max|mod|gcd|arg|sup|inf)$/i
const acronym = /^(?:SVD|PCA|FFT|DFT|PDF|DNA|CPU|GPU|API|ISBN|MIT|USA|IEEE|HTML|NASA|HTTP|URL|AI|UK|US)$/
const operator = /[-=+−×÷⋅·•±∓≤≥≠≈≡∝→←⇒⇔∈∉∑∏√∫∞∂∇∧∨∩∪⊥∥|^_*<>\\/]/u
const script = /[\d₀-₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿᵀ′″α-ωΑ-Ω]/u

function isMath(word, before, after) {
    const lower = word.toLowerCase()
    const left = before.trimEnd(), right = after.trimStart()
    const adjacent = operator.test(left.at(-1) || '') || operator.test(right[0] || '')
    const indexed = script.test(before.at(-1) || '') || script.test(after[0] || '')
    const variable = /\b(?:matrix|vector|scalar|entry|element|coefficient|variable|pivot|column|row|number|denote|let|of|by|from|for|with|times|plus|minus|equals)$/i.test(left)
    if (indexed && word.length <= 5) return true
    const trig = /\b(?:sin|cos|tan|cot|sec|csc)$/i.test(left)
    if (trig && word.length === 1) return true
    if (word.length === 1) {
        // English articles and the pronoun I can also denote matrices or scalars.
        if (!/^[aAI]$/.test(word)) return true
        if (adjacent || !right || /^[,.)\];:'’\d]/.test(right) || /^[ \t]*\n/.test(after) && variable) return true
        if (/^(?:is|are|has|was|equals|times|plus|minus|itself|and|or|multiplies|multiplied|contains|acts|sends|maps|becomes|gives|can be|will be|to the power)\b/i.test(right)) return true
        if (word === 'I') return variable && !/^(?:am|have|want|think|can|will|would|use)\b/i.test(right)
        if (word === 'A' && (variable || /\b[A-Z]{1,3}$/.test(left) || /^(?:provides|defines|represents|depends|needs|must)\b/.test(right))) return true
        return /^[a-zA-Z](?:\s|$)/.test(right) && !/^x[- ]axis\b/i.test(right)
    }
    if (acronym.test(word)) return false
    if (/^[a-z](?:[-'’][a-z])+$/i.test(word) && !/^(?:i'm|i'd)$/i.test(word)) return true
    if (/^(?:cos|sin|tan|cot)[a-z]{1,2}$/i.test(word) && (adjacent || /[[(]$/.test(left) || /^[,;)\]]/.test(right))) return true
    if (functions.test(word)) {
        if (adjacent || /^[([{\dα-ωΑ-Ω]|^[a-zA-Z](?![a-zA-Z])/.test(right) || !right) return true
        if (/^(?:sin|cos|tan|det|dim|ker|ln|exp|lim|diag|mod)$/i.test(word) && /^(?:of|and|or)\b/i.test(right)) return true
    }
    // Common OCR substitutions for double norm bars, angle signs and matrix indices.
    if (/^(?:[li]{2}[a-z]{1,5}[li]{2}|[li]{2}[vwxuyz]|[vwxuyz][li]{2}|[a-z][ijk]{2,3})$/i.test(word)) return true
    if (/^(?:goo|go|go-o)$/i.test(word) && /\b(?:than|angle|above|below|at|of)$/.test(left)) return true
    if (/^[a-z]{1,3}[-'][a-z]{1,2}$/i.test(word) && !/['’]s$/i.test(word) && (adjacent || /^[a-z]-[a-z]$/i.test(word))) return true
    if (word.length === 2) {
        if (/^[A-Z]{2}$/.test(word) && (adjacent || variable || /^[A-Z]\b/.test(right))) return true
        if (lower === 'ax' && (word === 'Ax' || adjacent || variable)) return true
        if (/^(?:pi|ex|id)$/i.test(word) && adjacent) return true
        return !shortWords.has(lower)
    }
    if (word.length <= 5) {
        if (/^[a-z]+[A-Z]+[a-zA-Z]*$|^[A-Z]{2,}[a-z]$|^[A-Z][a-z][A-Z]/.test(word)) return true
        if (/^[A-Z]{2,}$/.test(word) && (adjacent || variable || !/[AEIOU]/.test(word) || /^(?:[A-Z]T[A-Z]|[A-Z][A-Z]T|[A-Z]TU[A-Z])$/.test(word))) return true
        if (!/[aeiouy]/i.test(word) && !/^(?:nth|th|mrs|why|shh|hmm)$/i.test(word)) return true
        if (/^(?:xyz|abc|uvw|ijk|[uvwxzy]{2,4})$/i.test(word)) return true
    }
    return false
}

export function pdfTokens(text, filter=true) {
    const words = []
    for (const match of text.matchAll(token)) {
        const start = match.index, end = start + match[0].length
        if (filter && isMath(match[0], text.slice(Math.max(0,start-40),start), text.slice(end,end+36))) continue
        words.push(match)
    }
    return words
}

// Build DOM ranges in a single walk; a word may span several PDF text runs.
export function pdfWordRanges(layer, filter) {
    const walk = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT)
    let node = walk.nextNode(), base = 0
    const result = []
    for (const m of pdfTokens(layer.textContent,filter)) {
        const from = m.index, to = from+m[0].length
        while (node && base+node.length <= from) {
            base += node.length
            node = walk.nextNode()
        }
        if (!node) break
        const range = document.createRange()
        range.setStart(node,from-base)
        while (node && base+node.length < to) {
            base += node.length
            node = walk.nextNode()
        }
        if (!node) break
        range.setEnd(node,to-base)
        result.push({from,to,word:m[0],range})
    }
    return result
}
