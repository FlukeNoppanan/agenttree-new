import { displayResult } from '@/lib/playground-execution'
import type { ReactNode } from 'react'

/** Restrained text formatting. HTML and links remain literal and React-escaped. */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`|~~[^~\n]+~~)/g).map((part, index) =>
    part.startsWith('**') && part.endsWith('**') && part.length > 4 ? <strong key={index}>{part.slice(2, -2)}</strong>
      : part.startsWith('`') && part.endsWith('`') && part.length > 2 ? <code key={index} className="rounded bg-muted px-1 text-[0.9em]">{part.slice(1, -1)}</code>
        : part.startsWith('~~') && part.endsWith('~~') && part.length > 4 ? <del key={index}>{part.slice(2, -2)}</del>
          : part)
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  const cells: string[] = []
  let current = ''
  for (let i = 0; i < trimmed.length; i++) {
    if (trimmed[i] === '\\' && trimmed[i + 1] === '|') {
      current += '|'
      i++
    } else if (trimmed[i] === '|') {
      cells.push(current.trim())
      current = ''
    } else {
      current += trimmed[i]
    }
  }
  cells.push(current.trim())
  return cells
}

function parseTableAlignments(line: string): Array<'left' | 'center' | 'right'> | null {
  if (!line.includes('|')) return null
  const cells = splitTableRow(line)
  if (!cells.length) return null
  const alignments: Array<'left' | 'center' | 'right'> = []
  for (const cell of cells) {
    if (!/^:?-{3,}:?$/.test(cell)) return null
    if (cell.startsWith(':') && cell.endsWith(':')) alignments.push('center')
    else if (cell.endsWith(':')) alignments.push('right')
    else alignments.push('left')
  }
  return alignments
}

export function ResultText({ text }: { text: string }) {
  const lines = text.replace(/\r\n?/g, '\n').split('\n'), blocks: ReactNode[] = []
  const heading = (line: string) => /^(#{1,6})\s+(.+)$/.exec(line)
  const item = (line: string) => /^\s*(?:([-*+])|([0-9]+)[.)])\s+(.+)$/.exec(line)
  const fence = (line: string) => /^\s*```(\S*)\s*$/.exec(line)
  const rule = (line: string) => /^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)
  const quote = (line: string) => /^\s*>\s?(.*)$/.exec(line)
  const isTableStart = (at: number) =>
    at + 1 < lines.length && lines[at].includes('|') && parseTableAlignments(lines[at + 1]) !== null

  let index = 0
  while (index < lines.length) {
    if (!lines[index].trim()) { index++; continue }
    const key = index
    const openFence = fence(lines[index])
    if (openFence) {
      const codeLines: string[] = []
      index++
      while (index < lines.length && !/^\s*```\s*$/.test(lines[index])) {
        codeLines.push(lines[index++])
      }
      if (index < lines.length) index++
      blocks.push(
        <pre key={key} className="motion-chat-code overflow-x-auto rounded-md border border-border bg-muted/60 p-3 text-xs leading-5">
          <code>{codeLines.join('\n')}</code>
        </pre>,
      )
      continue
    }
    if (isTableStart(index)) {
      const headers = splitTableRow(lines[index])
      const alignments = parseTableAlignments(lines[index + 1]) ?? []
      index += 2
      const rows: string[][] = []
      while (index < lines.length && lines[index].trim() && lines[index].includes('|')) {
        if (fence(lines[index]) || heading(lines[index])) break
        rows.push(splitTableRow(lines[index++]))
      }
      const colCount = Math.max(headers.length, alignments.length, ...rows.map(r => r.length))
      blocks.push(
        <div key={key} className="studio-chat-table overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr>
                {Array.from({ length: colCount }, (_, col) => (
                  <th key={col} style={{ textAlign: alignments[col] ?? 'left' }}>
                    {inline(headers[col] ?? '')}
                  </th>
                ))}
              </tr>
            </thead>
            {rows.length > 0 && (
              <tbody>
                {rows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {Array.from({ length: colCount }, (_, col) => (
                      <td key={col} style={{ textAlign: alignments[col] ?? 'left' }}>
                        {inline(row[col] ?? '')}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            )}
          </table>
        </div>,
      )
      continue
    }
    if (rule(lines[index])) {
      blocks.push(<hr key={key} className="my-3 border-border" />)
      index++
      continue
    }
    const firstQuote = quote(lines[index])
    if (firstQuote) {
      const quoted: string[] = []
      while (index < lines.length) {
        const match = quote(lines[index])
        if (!match) break
        quoted.push(match[1]); index++
      }
      blocks.push(
        <blockquote key={key} className="border-l-2 border-primary/50 pl-3 text-muted-foreground whitespace-pre-wrap break-words">
          {inline(quoted.join('\n'))}
        </blockquote>,
      )
      continue
    }
    const title = heading(lines[index]), firstItem = item(lines[index])
    if (title) {
      const Heading = `h${Math.min(6, title[1].length + 2)}` as 'h3' | 'h4' | 'h5' | 'h6'
      blocks.push(<Heading key={key} className="font-semibold">{inline(title[2])}</Heading>); index++
    } else if (firstItem) {
      const ordered = Boolean(firstItem[2]), items: string[] = []
      while (index < lines.length) {
        const match = item(lines[index])
        if (!match || Boolean(match[2]) !== ordered) break
        items.push(match[3]); index++
      }
      const children = items.map((value, position) => <li key={position}>{inline(value)}</li>)
      blocks.push(ordered
        ? <ol key={key} start={Number(firstItem[2])} className="list-decimal space-y-1 pl-5">{children}</ol>
        : <ul key={key} className="list-disc space-y-1 pl-5">{children}</ul>)
    } else {
      const paragraph: string[] = []
      do { paragraph.push(lines[index++]) }
      while (
        index < lines.length
        && lines[index].trim()
        && !heading(lines[index])
        && !item(lines[index])
        && !fence(lines[index])
        && !rule(lines[index])
        && !quote(lines[index])
        && !isTableStart(index)
      )
      blocks.push(<p key={key} className="whitespace-pre-wrap break-words">{inline(paragraph.join('\n'))}</p>)
    }
  }
  return <div className="space-y-3 break-words">{blocks}</div>
}
/** Domain-neutral structured rendering. Text and keys are always React-escaped. */
function Formatted({ value, depth = 0 }: { value: unknown; depth?: number }) {
  if (value == null) return <span className="text-muted-foreground">null</span>
  if (depth > 5) return <pre className="whitespace-pre-wrap break-words text-xs">{JSON.stringify(value, null, 2)}</pre>
  if (Array.isArray(value)) return <ol className="list-decimal space-y-2 pl-5">{value.map((item, index) => <li key={index}><Formatted value={item} depth={depth + 1} /></li>)}</ol>
  if (typeof value === 'object') return <dl className="space-y-3">{Object.entries(value).map(([key, item]) => <div key={key}><dt className="mb-1 text-xs font-semibold text-muted-foreground">{key}</dt><dd className="border-l border-border pl-3"><Formatted value={item} depth={depth + 1} /></dd></div>)}</dl>
  return <p className="whitespace-pre-wrap break-words">{String(value)}</p>
}
export function PlaygroundResult({ value, raw }: { value: unknown; raw: boolean }) {
  const displayed = displayResult(value)
  return <div className="mt-3 text-sm leading-6">{raw ? <pre className="whitespace-pre-wrap break-words">{JSON.stringify(value, null, 2)}</pre> : typeof displayed === 'string' && displayed === value ? <ResultText text={displayed} /> : <Formatted value={displayed} />}</div>
}
