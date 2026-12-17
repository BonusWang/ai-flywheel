import React, { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { MoreHorizontal } from 'lucide-react'
import { useEscapeLayer } from '../../lib/overlayEscape'

export interface ActionMenuItem {
  key: string
  label: string
  icon?: React.ReactNode
  danger?: boolean
  disabled?: boolean
  title?: string
  onSelect: () => void
}

/**
 * Portaled overflow menu (`···`) for low-frequency row actions.
 * Renders via `document.body` portal with viewport clamping so it never clips
 * inside `overflow-hidden` lists or scroll containers.
 */
export const ActionMenu: React.FC<{
  items: ActionMenuItem[]
  ariaLabel?: string
  triggerClassName?: string
  disabled?: boolean
}> = ({ items, ariaLabel = '更多操作', triggerClassName = '', disabled = false }) => {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 })
  const btnRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)

  const visibleItems = items.filter(Boolean)

  useEscapeLayer(open, () => {
    setOpen(false)
    btnRef.current?.focus()
  })

  useEffect(() => {
    if (!open) return

    const updatePosition = () => {
      const rect = btnRef.current?.getBoundingClientRect()
      if (!rect) return
      const menuWidth = 176
      const estHeight = visibleItems.length * 34 + 12
      const spaceBelow = window.innerHeight - rect.bottom
      const openUp = spaceBelow < estHeight + 12 && rect.top > estHeight + 12
      const top = openUp ? Math.max(8, rect.top - estHeight - 4) : Math.min(window.innerHeight - estHeight - 8, rect.bottom + 4)
      const left = Math.max(8, Math.min(window.innerWidth - menuWidth - 8, rect.right - menuWidth))
      setPos({ top, left })
    }

    updatePosition()

    const onMouseDown = (e: MouseEvent) => {
      const target = e.target as Node | null
      if (btnRef.current?.contains(target) || menuRef.current?.contains(target)) return
      setOpen(false)
    }
    const onScrollOrResize = () => setOpen(false)

    window.addEventListener('mousedown', onMouseDown)
    window.addEventListener('scroll', onScrollOrResize, true)
    window.addEventListener('resize', onScrollOrResize)
    return () => {
      window.removeEventListener('mousedown', onMouseDown)
      window.removeEventListener('scroll', onScrollOrResize, true)
      window.removeEventListener('resize', onScrollOrResize)
    }
  }, [open, visibleItems.length])

  if (visibleItems.length === 0) return null

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={ariaLabel}
        title={ariaLabel}
        onClick={(e) => {
          e.stopPropagation()
          setOpen((v) => !v)
        }}
        className={`icon-button ${open ? 'bg-bg-sunk text-ink' : ''} ${triggerClassName}`}
      >
        <MoreHorizontal className="w-4 h-4" />
      </button>

      {open &&
        typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={menuRef}
            role="menu"
            style={{ top: `${pos.top}px`, left: `${pos.left}px` }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[60] w-[176px] rounded-[var(--radius-tile)] border border-line bg-surface p-1 shadow-[var(--shadow-soft)] animate-tab-enter"
          >
            {visibleItems.map((item) => (
              <button
                key={item.key}
                type="button"
                role="menuitem"
                disabled={item.disabled}
                title={item.title}
                onClick={() => {
                  setOpen(false)
                  item.onSelect()
                }}
                className={`flex w-full items-center gap-2 rounded-[var(--radius-mark)] px-2.5 py-1.5 text-left text-[12.5px] transition-colors duration-100 disabled:opacity-45 ${
                  item.danger
                    ? 'text-hot hover:bg-hot-soft'
                    : 'text-ink-2 hover:bg-bg-sunk hover:text-ink'
                }`}
              >
                {item.icon && <span className="shrink-0 opacity-80">{item.icon}</span>}
                <span className="truncate">{item.label}</span>
              </button>
            ))}
          </div>,
          document.body
        )}
    </>
  )
}
