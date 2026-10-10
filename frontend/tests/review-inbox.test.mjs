import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

const source = readFileSync(new URL('../src/ReviewInbox.tsx', import.meta.url), 'utf8')
const code = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
}).outputText
const context = vm.createContext({ React, exports: {} })
vm.runInContext(code, context)
const { ReviewInbox } = context.exports

test('inbox displays the four backend review statuses with distinct styles', () => {
  const statuses = ['Queued', 'Running', 'Completed', 'Failed']
  const html = renderToStaticMarkup(React.createElement(ReviewInbox, {
    reviews: statuses.map((status, index) => ({
      id: String(index), repository: 'team/project', pullRequestNumber: index + 1, title: `Review ${index + 1}`, status,
    })),
  }))
  for (const status of statuses) {
    assert.ok(html.includes(`review-status ${status.toLowerCase()}`))
    assert.ok(html.includes(`Review status: ${status}`))
  }
  assert.ok(html.includes('team/project'))
  assert.ok(!html.includes('No reviews to display yet.'))
})

test('inbox has an empty state without fabricated reviews', () => {
  const html = renderToStaticMarkup(React.createElement(ReviewInbox))
  assert.ok(html.includes('No reviews to display yet.'))
  assert.ok(!html.includes('review-status'))
})
