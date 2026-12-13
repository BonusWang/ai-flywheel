import React, { useEffect, useState } from 'react'
import { Moon, Sun } from 'lucide-react'

export type ThemeChoice = 'dark' | 'light'

const STORAGE_KEY = 'flywheel-theme'
export const THEME_CHANGE_EVENT = 'flywheel-theme-change'

/** The theme in force: the saved choice, else the OLED dark theme. */
export function readSavedTheme(): ThemeChoice {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'light' ? 'light' : 'dark'
  } catch {
    return 'dark'
  }
}

export function applyTheme(choice: ThemeChoice): void {
  document.documentElement.setAttribute('data-theme', choice)
  try {
    localStorage.setItem(STORAGE_KEY, choice)
  } catch {
    // Storage is unavailable: the choice lasts for as long as the page is open.
  }
  window.dispatchEvent(new CustomEvent(THEME_CHANGE_EVENT, { detail: choice }))
}

/**
 * The one theme control: OLED dark (the default) or the high-contrast light theme.
 * There is no "follow the system" position — a console that changes with the clock
 * reads as two different products.
 */
export const ThemeSwitch: React.FC<{ className?: string }> = ({ className = '' }) => {
  const [choice, setChoice] = useState<ThemeChoice>(readSavedTheme)

  useEffect(() => {
    const onExternal = (event: Event) => setChoice((event as CustomEvent<ThemeChoice>).detail)
    window.addEventListener(THEME_CHANGE_EVENT, onExternal)
    return () => window.removeEventListener(THEME_CHANGE_EVENT, onExternal)
  }, [])

  const dark = choice === 'dark'
  return (
    <button
      type="button"
      role="switch"
      aria-checked={dark}
      aria-label="OLED 深色主题"
      title={dark ? '当前：OLED 深色，点击切换到浅色' : '当前：浅色，点击切换到 OLED 深色'}
      onClick={() => {
        const next: ThemeChoice = dark ? 'light' : 'dark'
        applyTheme(next)
        setChoice(next)
      }}
      className={`pressable flex h-8 w-full items-center gap-2.5 rounded-[var(--radius-control)] px-2.5 text-[12.5px] font-medium text-ink-3 hover:bg-bg-sunk hover:text-ink ${className}`}
    >
      <span
        className={`flex w-5 shrink-0 justify-center ${dark ? 'text-accent' : 'text-amber'}`}
      >
        {dark ? <Moon className="size-4" /> : <Sun className="size-4" />}
      </span>
      <span className="num w-7 text-[11px] font-semibold text-ink-2">{dark ? 'DK' : 'LT'}</span>
      <span>{dark ? 'OLED 深色' : '高对比浅色'}</span>
    </button>
  )
}
