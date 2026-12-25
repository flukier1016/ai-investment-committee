import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { tf } from '../prefs'

/** 决策编号的链接。默认配置的编号（12 位摘要）随时可按编号重放；
 *  自定义配置的编号更长，没有落库就打不开，只显示文字。 */
export default function DecisionLink({ id, children }: { id?: string | null; children?: ReactNode }) {
  const content = children ?? id
  if (!id || !/_[0-9a-f]{12}$/.test(id)) return <>{content}</>
  return (
    <Link className="decision-link" to={`/trace?decision=${id}`} title={tf(`打开 ${id} 的溯源`, `Open the trace of ${id}`)}>
      {content}
    </Link>
  )
}
