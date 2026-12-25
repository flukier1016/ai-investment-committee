import { useEffect, useState } from 'react'

interface Loaded<T> {
  data: T | null
  error: Error | null
  loading: boolean
  /** 参数不变，再取一次。 */
  reload: () => void
}

/** 取数三态：参数变了就重取，先发后到的旧响应不会盖掉新的。
 *  load 必须是模块级函数，写成行内函数会每次渲染都重取。 */
export function useLoad<T, A extends string[]>(load: (...args: A) => Promise<T>, ...args: A): Loaded<T> {
  const key = JSON.stringify(args)
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<Omit<Loaded<T>, 'reload'>>({ data: null, error: null, loading: true })

  useEffect(() => {
    let current = true
    setState({ data: null, error: null, loading: true })
    load(...(JSON.parse(key) as A)).then(
      (data) => { if (current) setState({ data, error: null, loading: false }) },
      (error: Error) => { if (current) setState({ data: null, error, loading: false }) },
    )
    return () => { current = false }
  }, [load, key, attempt])

  return { ...state, reload: () => setAttempt((n) => n + 1) }
}
