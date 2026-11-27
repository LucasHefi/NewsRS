import { useEffect, useRef, useState } from 'react'
import { apiRequest } from './api'

export function useStreamAudioStatus<T>(endpoint: string, interval: number, refreshKey = 0) {
  const [data, setData] = useState<T | null>(null)
  const [readFailed, setReadFailed] = useState(false)
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState('')
  const [refresh, requestRefresh] = useState(0)
  const revision = useRef(0)
  const changing = useRef(false)

  useEffect(() => {
    const lifecycle = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function read() {
      const ticket = revision.current
      try {
        if (changing.current) return
        const response = await apiRequest(endpoint, {
          cache: 'no-store', signal: AbortSignal.any([lifecycle.signal, AbortSignal.timeout(5000)]),
        })
        const value: T = await response.json()
        if (!lifecycle.signal.aborted && ticket === revision.current) {
          setData(current => JSON.stringify(current) === JSON.stringify(value) ? current : value)
          setReadFailed(false)
        }
      } catch {
        if (!lifecycle.signal.aborted && ticket === revision.current) setReadFailed(true)
      } finally {
        if (!lifecycle.signal.aborted) timer = setTimeout(read, interval)
      }
    }

    void read()
    return () => { lifecycle.abort(); clearTimeout(timer) }
  }, [endpoint, interval, refresh, refreshKey])

  async function change(path: string, method: 'POST' | 'PUT', body?: object, readBack = true) {
    if (changing.current) return false
    changing.current = true
    revision.current++
    setPending(true)
    setProblem('')
    try {
      const response = await apiRequest(`${endpoint}${path}`, {
        method, signal: AbortSignal.timeout(12000),
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      })
      if (readBack) setData(await response.json())
      return true
    } catch (error) {
      setProblem(error instanceof Error ? error.message : 'Požadavek se nepodařilo dokončit.')
      return false
    } finally {
      changing.current = false
      setPending(false)
      requestRefresh(value => value + 1)
    }
  }

  return { data, pending, problem, readFailed, change }
}
