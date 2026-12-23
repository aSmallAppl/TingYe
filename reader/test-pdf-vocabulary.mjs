// Run with node --test reader/test-pdf-vocabulary.mjs
import test from 'node:test'
import assert from 'node:assert/strict'
import { pdfTokens } from './web/pdf-vocabulary.js'
import { analyze, scanSenses } from './web/material.js'

const words = text => pdfTokens(text).map(m=>m[0])
test('operators, matrix products, OCR norm bars, functions and indices',()=>{
    for (const text of [
        'A = UΣVᵀ, Ax = λx, a + b = c, x-y, AᵀA, P-J, ||v||, llvll, A99, x2',
        'sin θ, cos 0, det(A), A^TA, x_i, aij, QᵀQ = I',
        'cv + dw = 0', 'v · w = 0', 'llvll 2 + llwll 2 = llv - wll 2 .',
        '[COSCJ,] _ U', 'AT A = AAT', 'x² + y² = z²',
    ]) assert.deepEqual(words(text),[],text)
})
test('keep actual English and preserve offsets in a mixed sentence',()=>{
    const text = 'I see a matrix A and a vector x. A positive eigenvalue is possible.'
    assert.deepEqual(words(text),'I see a matrix and a vector A positive eigenvalue is possible'.split(' '))
    assert.deepEqual(words('The SVD of a rectangular matrix.'),['The','SVD','of','a','rectangular','matrix'])
    assert.deepEqual(words('Perpendicular vectors have v · w = 0.'),['Perpendicular','vectors','have'])
    assert.deepEqual(words("I'm reading a half-plane example."),["I'm",'reading','a','half-plane','example'])
    for (const m of pdfTokens(text)) assert.equal(text.slice(m.index,m.index+m[0].length),m[0])
    assert.deepEqual(pdfTokens('x + cv',false).map(m=>m[0]),['x','cv'])
})
test('reading analysis and sense scanning share the filter without changing context',async()=>{
    const textContent = 'The matrix A has positive eigenvalues. Ax = b.'
    const section = {createDocument:async()=>({body:{textContent,querySelectorAll:()=>[]}})}
    const book = {book:{sections:[section], filterMath:true}}
    const view = {lastLocation:{section:{current:0}}}
    const pairs = []
    const api = async (op,data)=>{
        if (op==='sense_batch') pairs.push(...data.pairs)
        return {}
    }
    const active=()=>true, report=()=>{}
    const result=await analyze(book,view,api,'book',report,active)
    assert.equal(result.total,5)
    await scanSenses(book,view,'section',api,null,active,report)
    assert.deepEqual(pairs.map(p=>p[0]),['The','matrix','has','positive','eigenvalues'])
    assert.equal(pairs[0][1],'The matrix A has positive eigenvalues.')
    book.book.filterMath=false
    assert.equal((await analyze(book,view,api,'book',report,active)).total,8)
})

