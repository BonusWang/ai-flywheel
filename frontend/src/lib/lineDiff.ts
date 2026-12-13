/**
 * A line diff for showing what a planned write will change, built on the longest common
 * subsequence of two line lists.
 *
 * It is for reading a change, not for patching: unchanged lines that both texts share are
 * kept once, and a document too long to compare in a browser answers `null`, so the caller
 * shows the new text on its own rather than a diff that stopped half way.
 */

export interface DiffLine {
  kind: 'same' | 'add' | 'del'
  text: string
  /** 1-based line number in the text this line comes from; `undefined` for the other side. */
  oldNo?: number
  newNo?: number
}

/** The largest middle section (old lines x new lines) that is compared; beyond it there is no diff. */
const MAX_CELLS = 4_000_000

const split = (text: string) => text.replace(/\r\n?/g, '\n').split('\n')

export function diffLines(oldText: string, newText: string): DiffLine[] | null {
  const oldLines = split(oldText)
  const newLines = split(newText)

  let start = 0
  while (start < oldLines.length && start < newLines.length && oldLines[start] === newLines[start]) {
    start += 1
  }
  let endOld = oldLines.length
  let endNew = newLines.length
  while (endOld > start && endNew > start && oldLines[endOld - 1] === newLines[endNew - 1]) {
    endOld -= 1
    endNew -= 1
  }

  const removed = oldLines.slice(start, endOld)
  const added = newLines.slice(start, endNew)
  const rows = removed.length
  const cols = added.length
  if (rows * cols > MAX_CELLS) return null

  // `common[i][j]` is the length of the longest common subsequence of the two remainders.
  const width = cols + 1
  const common = new Uint32Array((rows + 1) * width)
  for (let i = rows - 1; i >= 0; i -= 1) {
    for (let j = cols - 1; j >= 0; j -= 1) {
      common[i * width + j] =
        removed[i] === added[j]
          ? common[(i + 1) * width + j + 1] + 1
          : Math.max(common[(i + 1) * width + j], common[i * width + j + 1])
    }
  }

  const middle: DiffLine[] = []
  let i = 0
  let j = 0
  while (i < rows && j < cols) {
    if (removed[i] === added[j]) {
      middle.push({ kind: 'same', text: removed[i] })
      i += 1
      j += 1
    } else if (common[(i + 1) * width + j] >= common[i * width + j + 1]) {
      middle.push({ kind: 'del', text: removed[i] })
      i += 1
    } else {
      middle.push({ kind: 'add', text: added[j] })
      j += 1
    }
  }
  for (; i < rows; i += 1) middle.push({ kind: 'del', text: removed[i] })
  for (; j < cols; j += 1) middle.push({ kind: 'add', text: added[j] })

  const all: DiffLine[] = [
    ...oldLines.slice(0, start).map((text) => ({ kind: 'same' as const, text })),
    ...middle,
    ...oldLines.slice(endOld).map((text) => ({ kind: 'same' as const, text })),
  ]
  let oldNo = 0
  let newNo = 0
  for (const line of all) {
    if (line.kind !== 'add') line.oldNo = ++oldNo
    if (line.kind !== 'del') line.newNo = ++newNo
  }
  return all
}
