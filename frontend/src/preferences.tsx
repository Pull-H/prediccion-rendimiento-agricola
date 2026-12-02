import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { request } from './api'

export type Language = 'es' | 'en'
export type Action = 'theme.dark' | 'theme.light' | 'language.en' | 'language.es'

function usePreferenceState() {
  const [language, setLanguage] = useState<Language>(() => localStorage.getItem('agrovision.language') === 'en' ? 'en' : 'es')
  const [theme, setTheme] = useState(() => localStorage.getItem('agrovision.theme') === 'dark' ? 'dark' : 'light')
  useEffect(() => {
    document.documentElement.lang = language
    document.documentElement.dataset.theme = theme
    localStorage.setItem('agrovision.language', language)
    localStorage.setItem('agrovision.theme', theme)
  }, [language, theme])
  function apply(action: Action, audit = false) {
    switch (action) {
      case 'theme.dark': setTheme('dark'); break
      case 'theme.light': setTheme('light'); break
      case 'language.en': setLanguage('en'); break
      case 'language.es': setLanguage('es'); break
      default: return
    }
    if (audit) void request('/audit/preferences', { method: 'POST', body: JSON.stringify({ action }) }).catch(() => {})
  }
  return { language, theme, apply, t: (es: string, en: string) => language === 'en' ? en : es }
}

const Preferences = createContext<ReturnType<typeof usePreferenceState> | null>(null)
export const usePreferences = () => useContext(Preferences)!

export function PreferencesProvider({ children }: { children: ReactNode }) {
  return <Preferences.Provider value={usePreferenceState()}>{children}</Preferences.Provider>
}

export function PreferenceControls({ audit = false }: { audit?: boolean }) {
  const { t, apply, theme, language } = usePreferences()
  return <div className="preference-controls">
    <select aria-label={t('Idioma', 'Language')} value={language} onChange={event => apply(event.target.value === 'en' ? 'language.en' : 'language.es', audit)}>
      <option value="es" lang="es">Español</option><option value="en" lang="en">English</option>
    </select>
    <button type="button" className="button button-outline" onClick={() => apply(theme === 'dark' ? 'theme.light' : 'theme.dark', audit)}>
      {theme === 'dark' ? t('Modo claro', 'Light mode') : t('Modo oscuro', 'Dark mode')}
    </button>
  </div>
}
