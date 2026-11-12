import { useEffect, useId, useState, type FormEvent } from 'react'

const languages = ['Python', 'JavaScript', 'TypeScript', 'Java', 'Go'] as const
type Language = typeof languages[number]
type Policy = { enabled: boolean; branches: string[] | null; languages: Language[] | null; version: string }
type Api = <T>(getToken: () => Promise<string | null>, path: string, init?: RequestInit) => Promise<T>

export function branchRules(text: string): string[] {
  const rules = text.split(/\r?\n/).filter(line => line !== '')
  const valid = (rule: string) => {
    const ref = rule.endsWith('/*') ? rule.slice(0, -2) : rule
    return [...rule].length <= 255 && ref && !ref.startsWith('-') && !ref.endsWith('.')
      && ref !== '@' && ref !== 'HEAD' && !ref.includes('..') && !ref.includes('@{')
      && ![...ref].some(ch => ch.charCodeAt(0) <= 32 || ch.charCodeAt(0) === 127 || '~^:?*[\\'.includes(ch))
      && ref.split('/').every(part => part && !part.startsWith('.') && !part.endsWith('.lock'))
  }
  if (!rules.length || rules.length > 32 || new Set(rules).size !== rules.length || !rules.every(valid)) {
    throw new Error('Enter 1–32 unique Git branch names or prefix rules such as release/*, one per line.')
  }
  return rules
}

export function MonitoringSettings({ repositories, getToken, api }: {
  repositories: { id: number; full_name: string }[]; getToken: () => Promise<string | null>; api: Api
}) {
  const [id, setId] = useState('')
  const selected = repositories.find(repo => String(repo.id) === id)
  return <section className="panel monitoring-settings">
    <h2>Your monitoring policy</h2>
    <label>Monitored repository
      <select value={selected ? id : ''} onChange={event => setId(event.target.value)}>
        <option value="">Choose a repository</option>
        {repositories.map(repo => <option key={repo.id} value={repo.id}>{repo.full_name}</option>)}
      </select>
    </label>
    {selected && <PolicyEditor key={selected.id} id={selected.id} getToken={getToken} api={api} />}
  </section>
}

function PolicyEditor({ id, getToken, api }: { id: number; getToken: () => Promise<string | null>; api: Api }) {
  const path = `/api/repositories/${id}/monitoring-policy`
  const descriptionId = useId()
  const [policy, setPolicy] = useState<Policy | null>(null)
  const [branchText, setBranchText] = useState('')
  const [reload, setReload] = useState(0)
  const [saving, setSaving] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError('')
    setNotice('')
    api<Policy>(getToken, path, { signal: controller.signal }).then(saved => {
      if (controller.signal.aborted) return
      setPolicy(saved)
      setBranchText(saved.branches?.join('\n') ?? '')
      setConflict(false)
    }).catch((reason: Error) => {
      if (!controller.signal.aborted) {
        setPolicy(null)
        setError(reason.message)
      }
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    return () => controller.abort()
  }, [getToken, api, path, reload])

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!policy || conflict || saving || loading) return
    setNotice('')
    setError('')
    try {
      const branches = policy.branches === null ? null : branchRules(branchText)
      if (policy.languages?.length === 0) throw new Error('Select at least one language, or choose no language restriction.')
      setSaving(true)
      const saved = await api<Policy>(getToken, path, {
        method: 'PUT', body: JSON.stringify({ ...policy, branches }),
      })
      setPolicy(saved)
      setBranchText(saved.branches?.join('\n') ?? '')
      setNotice('Monitoring settings saved.')
    } catch (reason) {
      const failure = reason as Error & { status?: number }
      if ([401, 403, 404].includes(failure.status ?? 0)) setPolicy(null)
      if (failure.status === 409) setConflict(true)
      setError(failure.status === 422 ? 'Check your branch rules and language selections.' : failure.message)
    } finally {
      setSaving(false)
    }
  }

  return <>
    {loading && <p role="status">Loading monitoring settings…</p>}
    {error && <p className="api-message" role="alert">{error}</p>}
    {!loading && (!policy || conflict) && <button type="button" className="secondary-btn"
      onClick={() => setReload(value => value + 1)}>{conflict ? 'Reload saved settings' : 'Retry loading settings'}</button>}
    {policy && <form onSubmit={save} aria-describedby={descriptionId}>
      <p id={descriptionId}>Your subscription matches when the PR’s target branch is allowed and at least one changed source file matches an allowed language. The review can still include files in other languages. Other subscribers manage their own policies.</p>
      <fieldset disabled={loading || saving || conflict}>
        <legend>Review eligibility</legend>
        <label><input type="checkbox" checked={policy.enabled}
          onChange={event => setPolicy({ ...policy, enabled: event.target.checked })} /> Enable new reviews for my subscription</label>
        <label>Target branches
          <select value={policy.branches === null ? 'all' : 'selected'} onChange={event =>
            setPolicy({ ...policy, branches: event.target.value === 'all' ? null : [] })}>
            <option value="all">All eligible branches</option><option value="selected">Selected target branches</option>
          </select>
        </label>
        {policy.branches !== null && <label>Branch rules, one per line (for example main or release/*)
          <textarea rows={4} value={branchText} maxLength={16352} onChange={event => setBranchText(event.target.value)} />
        </label>}
        <label>Changed file languages
          <select value={policy.languages === null ? 'all' : 'selected'} onChange={event =>
            setPolicy({ ...policy, languages: event.target.value === 'all' ? null : [] })}>
            <option value="all">No language restriction</option><option value="selected">Selected programming languages</option>
          </select>
        </label>
        {policy.languages !== null && <fieldset><legend>Allowed languages</legend>
          {languages.map(language => <label key={language}><input type="checkbox" checked={policy.languages!.includes(language)}
            onChange={event => setPolicy({ ...policy, languages: event.target.checked
              ? [...policy.languages!, language] : policy.languages!.filter(value => value !== language) })} /> {language}</label>)}
        </fieldset>}
        <button type="submit" className="primary-btn">{saving ? 'Saving settings…' : 'Save monitoring policy'}</button>
      </fieldset>
    </form>}
    {notice && <p role="status">{notice}</p>}
  </>
}
