import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'

type GetToken = () => Promise<string | null>
type ApiRequest = <T>(getToken: GetToken, path: string, init?: RequestInit) => Promise<T>
type Choices = { enabled: boolean; completed: boolean; partial: boolean; failed: boolean }
type Preferences = Choices & {
  revision: number
  updated_at: string | null
  delivery: 'available' | 'unavailable' | 'mock'
}

const path = '/api/notification-preferences'
const categories = [
  ['completed', 'Review completed'],
  ['partial', 'Review partially completed'],
  ['failed', 'Review failed'],
] as const

export function NotificationSettings({ api, getToken, verifiedEmail }: {
  api: ApiRequest; getToken: GetToken; verifiedEmail?: string
}) {
  const [form, setForm] = useState<{ saved: Preferences; draft: Choices }>()
  const { saved, draft } = form ?? {}
  function edit(key: keyof Choices, checked: boolean) {
    setForm(previous => previous && { ...previous, draft: { ...previous.draft, [key]: checked } })
    setNotice('')
  }
  const [reload, setReload] = useState(0)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [conflict, setConflict] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const savingRef = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError('')
    setNotice('')
    api<Preferences>(getToken, path, { signal: controller.signal }).then(result => {
      if (controller.signal.aborted) return
      setForm(previous => {
        if (!previous) return { saved: result, draft: result }
        const { saved, draft } = previous
        return { saved: result, draft: {
          enabled: draft.enabled === saved.enabled ? result.enabled : draft.enabled,
          completed: draft.completed === saved.completed ? result.completed : draft.completed,
          partial: draft.partial === saved.partial ? result.partial : draft.partial,
          failed: draft.failed === saved.failed ? result.failed : draft.failed,
        } }
      })
      setConflict(false)
    }).catch(cause => {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'Could not load email preferences.')
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    return () => controller.abort()
  }, [api, getToken, reload])

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!draft || !saved || loading || conflict || savingRef.current) return
    savingRef.current = true
    setSaving(true)
    setError('')
    setNotice('')
    try {
      const { enabled, completed, partial, failed } = draft
      const result = await api<Preferences>(getToken, path, {
        method: 'PUT', body: JSON.stringify({ enabled, completed, partial, failed, revision: saved.revision }),
      })
      setForm({ saved: result, draft: result })
      setNotice('Email preferences saved.')
    } catch (cause) {
      if ((cause as { status?: number } | null)?.status === 409) setConflict(true)
      setError(cause instanceof Error ? cause.message : 'Could not save email preferences.')
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }

  const changed = draft && saved && (draft.enabled !== saved.enabled ||
    categories.some(([key]) => draft[key] !== saved[key]))

  return <section className="panel account-panel" aria-labelledby="notification-settings-title">
    <h2 id="notification-settings-title">Email notifications</h2>
    {verifiedEmail && <p>Emails go to your verified account address, {verifiedEmail}.</p>}
    {saved?.delivery === 'unavailable' && <p role="status">Email delivery is currently unavailable. You can still save your preferences.</p>}
    {saved?.delivery === 'mock' && <p role="status">Email delivery is in test mode. No messages are sent.</p>}
    {loading && <p role="status">Loading email preferences…</p>}
    {error && <p className="api-message" role="alert">{error}</p>}
    {!loading && (conflict || !saved) && <button type="button" className="secondary-btn"
      onClick={() => setReload(value => value + 1)}>{conflict ? 'Load saved settings' : 'Retry loading preferences'}</button>}
    {draft && saved && <form onSubmit={event => void save(event)} aria-busy={saving || loading}>
      <fieldset className="notification-options" disabled={saving || loading}>
        <legend>Review outcomes</legend>
        <label><input type="checkbox" checked={draft.enabled}
          onChange={event => edit('enabled', event.target.checked)} /> Enable email notifications</label>
        {categories.map(([key, label]) => <label key={key}>
          <input type="checkbox" checked={draft[key]}
            onChange={event => edit(key, event.target.checked)} /> {label}
        </label>)}
      </fieldset>
      <button type="submit" className="primary-btn" disabled={!changed || saving || loading || conflict}>
        {saving ? 'Saving…' : 'Save email preferences'}
      </button>
      {notice && <p role="status">{notice}</p>}
    </form>}
  </section>
}
