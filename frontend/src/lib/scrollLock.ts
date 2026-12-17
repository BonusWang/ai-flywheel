/**
 * Single shared ref-counted body scroll lock used by both `Modal` and `SlideOverDrawer`.
 * Prevents competing modules from snapshotting `overflow: hidden` during overlapping exit/enter
 * transitions and leaving page scroll permanently locked.
 */
let activeLocks = 0
let savedOverflow = ''

export function lockBodyScroll(): void {
  if (typeof document === 'undefined') return
  if (activeLocks === 0) {
    savedOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  activeLocks += 1
}

export function unlockBodyScroll(): void {
  if (typeof document === 'undefined') return
  activeLocks = Math.max(0, activeLocks - 1)
  if (activeLocks === 0) {
    document.body.style.overflow = savedOverflow
  }
}
